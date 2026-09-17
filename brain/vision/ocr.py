"""
brain/vision/ocr.py

Local OCR text extraction.
"""
import pytesseract
from PIL import Image

def extract_screen_text(image: Image.Image) -> str:
    """
    Extracts text from an image using pytesseract (Tesseract OCR).
    Returns the extracted text, or None if Tesseract is not installed or fails.
    """
    try:
        # We assume the user has Tesseract installed on their PATH.
        # If not, pytesseract.TesseractNotFoundError is raised.
        text = pytesseract.image_to_string(image)
        return text.strip() if text else None
    except pytesseract.TesseractNotFoundError:
        print("Tesseract OCR is not installed or not in PATH.")
        return None
    except Exception as e:
        print(f"OCR Failed: {e}")
        return None

def find_text_on_screen(image: Image.Image) -> list:
    """
    Extracts text bounding boxes and confidence scores using Tesseract OCR.
    Returns a list of dicts:
    [
        {
            "text": "Save",
            "confidence": 95,
            "bounds": {"left": x, "top": y, "right": x+w, "bottom": y+h, "center_x": cx, "center_y": cy}
        }
    ]
    """
    try:
        data = pytesseract.image_to_data(image, output_type=pytesseract.Output.DICT)
        results = []
        for i in range(len(data['text'])):
            text = data['text'][i].strip()
            conf = int(data['conf'][i])
            if text and conf > -1:
                x = data['left'][i]
                y = data['top'][i]
                w = data['width'][i]
                h = data['height'][i]
                results.append({
                    "text": text,
                    "confidence": conf,
                    "bounds": {
                        "left": x, "top": y, "right": x + w, "bottom": y + h,
                        "center_x": x + (w // 2),
                        "center_y": y + (h // 2)
                    }
                })
        return results
    except pytesseract.TesseractNotFoundError:
        return []
    except Exception as e:
        print(f"OCR Find Failed: {e}")
        return []
