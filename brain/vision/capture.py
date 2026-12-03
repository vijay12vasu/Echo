"""
brain/vision/capture.py

Handles taking screenshots and resizing them for AI processing.
"""
import ctypes
from ctypes.wintypes import RECT
from PIL import ImageGrab, Image

_MAX_WIDTH = 1280

def get_window_rect(hwnd: int) -> tuple[int, int, int, int]:
    """Returns (left, top, right, bottom) for a window handle."""
    rect = RECT()
    ctypes.windll.user32.GetWindowRect(hwnd, ctypes.byref(rect))
    return (rect.left, rect.top, rect.right, rect.bottom)

def capture_screen() -> Image.Image:
    """Takes a screenshot of the primary display."""
    return ImageGrab.grab(all_screens=True)

def capture_active_window() -> Image.Image:
    """Takes a screenshot of the currently active window."""
    hwnd = ctypes.windll.user32.GetForegroundWindow()
    if hwnd:
        try:
            bbox = get_window_rect(hwnd)
            return ImageGrab.grab(bbox=bbox, all_screens=True)
        except Exception:
            pass
    return capture_screen()

def capture_window(hwnd: int) -> Image.Image:
    """Takes a screenshot of a specific window by its handle."""
    if hwnd:
        try:
            bbox = get_window_rect(hwnd)
            return ImageGrab.grab(bbox=bbox, all_screens=True)
        except Exception:
            pass
    return capture_screen()

def resize_for_vision(image: Image.Image) -> Image.Image:
    """Resizes the image to fit within the max width while preserving aspect ratio."""
    if image.width <= _MAX_WIDTH:
        return image

    scale = _MAX_WIDTH / image.width
    new_height = int(image.height * scale)
    return image.resize((_MAX_WIDTH, new_height), resample=Image.LANCZOS)
