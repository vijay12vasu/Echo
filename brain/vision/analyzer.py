"""
brain/vision/analyzer.py

Visual understanding and routing logic.
"""
import re
import pyautogui
from brain.ai.groq import GroqModel
from brain.ai.gemini import GeminiModel
from brain.vision.capture import capture_screen, capture_active_window, capture_window, resize_for_vision
from brain.vision.ocr import extract_screen_text

_fast_router = GroqModel()
_vision_model = GeminiModel(model="gemini-2.5-flash") # or 3.1-flash-lite if preferred, 2.5-flash is good for vision

def analyze_screen(query: str, hwnd: int = None) -> str:
    """
    Implements the vision routing flow.
    1. Screenshot
    2. Local OCR
    3. Check if OCR is sufficient using a fast LLM
    4. Fallback to Gemini if visual reasoning is needed
    """
    if hwnd:
        image = capture_window(hwnd)
    else:
        image = capture_active_window()
    
    # 1. Local OCR
    ocr_text = extract_screen_text(image)
    
    # 2. Is OCR sufficient?
    if ocr_text:
        # Ask fast model if text is enough
        prompt = f"""
Here is the text extracted from the user's screen using OCR:
---
{ocr_text}
---

The user is asking: "{query}"

Can you answer this query accurately using ONLY the text above? 
If the query requires understanding layout, colors, finding specific UI elements (like buttons), or spatial reasoning, you MUST reply EXACTLY with the string "REQUIRE_VISION".
Otherwise, just answer the query naturally.
"""
        try:
            fast_answer = _fast_router.generate(prompt)
            if "REQUIRE_VISION" not in fast_answer:
                return fast_answer
        except Exception:
            pass # Fallback to vision if fast router fails
            
    # 3. Vision Fallback
    print("Falling back to Gemini for visual understanding...")
    resized_img = resize_for_vision(image)
    vision_prompt = f"The user is asking about this screen: {query}\nAnswer accurately based on what you see."
    try:
        return _vision_model.describe_image(resized_img, vision_prompt)
    except Exception as e:
        return f"Failed to analyze screen visually: {e}"


def find_on_screen(target_description: str, hwnd: int = None) -> tuple[int, int]:
    """
    Uses Gemini to locate an element on screen and returns its (x, y) center coordinates.
    Raises ValueError if the element is not found or cannot be parsed.
    """
    if hwnd:
        image = capture_window(hwnd)
        # Note: bounding box coordinates will be relative to the window!
        # Need to offset them.
        from brain.vision.capture import get_window_rect
        try:
            win_left, win_top, _, _ = get_window_rect(hwnd)
        except Exception:
            win_left, win_top = 0, 0
    else:
        image = capture_screen() # For find_on_screen, we might want full screen if we don't know the window
        win_left, win_top = 0, 0
        
    resized_img = resize_for_vision(image)
    
    prompt = f"""
Locate the '{target_description}' on this screen.
Return ONLY its 2D bounding box in the format: [ymin, xmin, ymax, xmax] where values are integers between 0 and 1000.
Do not include any other text, explanation, or markdown formatting. Just the brackets and 4 numbers.
"""
    
    try:
        box_text = _vision_model.describe_image(resized_img, prompt).strip()
        
        # Parse [ymin, xmin, ymax, xmax]
        match = re.search(r'\[(\d+),\s*(\d+),\s*(\d+),\s*(\d+)\]', box_text)
        if not match:
            raise ValueError(f"Could not parse bounding box from model output: {box_text}")
            
        ymin, xmin, ymax, xmax = map(int, match.groups())
        
        # Calculate center in normalized coordinates (0-1000)
        center_x_norm = (xmin + xmax) / 2
        center_y_norm = (ymin + ymax) / 2
        
        # Map to actual image dimensions
        abs_x = int((center_x_norm / 1000.0) * image.width) + win_left
        abs_y = int((center_y_norm / 1000.0) * image.height) + win_top
        
        return f"Found '{target_description}' at coordinates ({abs_x}, {abs_y}). Use these coordinates with click_at or move_to."
        
    except Exception as e:
        return f"Vision model failed to locate element '{target_description}': {e}"
