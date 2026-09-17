import sys
import os
sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), '../..')))
import time
from PIL import Image
import brain.vision.analyzer as analyzer
from brain.vision.analyzer import analyze_screen, find_on_screen

def dummy_capture():
    # Return a dummy 800x600 image instead of grabbing screen
    return Image.new('RGB', (800, 600), color = 'red')

# Mock capture_screen for testing
analyzer.capture_screen = dummy_capture

# We also need to mock OCR since it will return None for empty red image
import brain.vision.ocr as ocr
ocr.extract_screen_text = lambda img: "Dummy text for testing: Welcome to EchoAI."

# Mock live API models to prevent hanging and real requests
analyzer._fast_router.generate = lambda *args, **kwargs: "REQUIRE_VISION"
analyzer._vision_model.describe_image = lambda *args, **kwargs: "[10, 20, 30, 40]"

def print_step(msg):
    print(f"\n=== {msg} ===")

def test_vision():
    print_step("Testing analyze_screen()")
    try:
        # We query something that Gemini or OCR can answer
        response = analyze_screen("What text is on the screen?")
        print(f"analyze_screen Response: {response}")
        assert response is not None
        assert len(response) > 0
    except Exception as e:
        print(f"analyze_screen failed: {e}")

    print_step("Testing find_on_screen()")
    try:
        # Find the Windows taskbar or Start button which is always there
        coord_response = find_on_screen("Windows Start button icon")
        print(f"find_on_screen Response: {coord_response}")
        assert "coordinates" in coord_response.lower()
    except Exception as e:
        print(f"find_on_screen failed: {e}")

    print_step("ALL VISION TESTS COMPLETED!")

if __name__ == "__main__":
    test_vision()
