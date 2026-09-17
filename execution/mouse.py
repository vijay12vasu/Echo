# execution/mouse.py
"""
execution/mouse.py

Real mouse control - moves the actual OS cursor and clicks, distinct
from interfaces/virtual_cursor.py which only draws a visual orb.
Built on pyautogui: handles DPI-scaling/multi-monitor coordinate
quirks for us, and gives a physical failsafe (drag the real mouse to
a screen corner = abort) for free.

Not yet registered as an AI tool - see brain/ai/tools.py. These are
the primitives; exposing raw click/type to the model directly is a
separate, still-open decision (confirmation-gating + how the model
gets real screen coordinates to click).
"""

import pyautogui
from config.settings import COMPUTER_CONTROL_DEBUG

def _log(msg: str):
    if COMPUTER_CONTROL_DEBUG:
        print(f"[Echo Control] Action: {msg}")

# Physical panic button: slam the real mouse into any screen corner
# and pyautogui raises FailSafeException, aborting whatever's running.
pyautogui.FAILSAFE = True
pyautogui.PAUSE = 0.05


def move_to(x: int, y: int, duration: float = 0.3) -> str:
    _log(f"MOVE to ({x}, {y})")
    pyautogui.moveTo(x, y, duration=duration)
    return f"Moved mouse to ({x}, {y})."


def click_at(x: int, y: int, button: str = "left", clicks: int = 1) -> str:
    """button: 'left', 'right', or 'middle'. clicks=2 double-clicks."""
    _log(f"CLICK ({button}) at ({x}, {y})")
    pyautogui.click(x=x, y=y, clicks=clicks, button=button)
    return f"Clicked ({button}) at ({x}, {y})."


def drag_to(x: int, y: int, duration: float = 0.4, button: str = "left") -> str:
    """Drags from the mouse's CURRENT position - call move_to() first
    if the drag needs to start from a specific spot."""
    pyautogui.dragTo(x, y, duration=duration, button=button)
    return f"Dragged to ({x}, {y})."


def scroll(amount: int) -> str:
    """Positive scrolls up, negative scrolls down."""
    pyautogui.scroll(amount)
    return f"Scrolled {amount}."


def get_position() -> tuple[int, int]:
    pos = pyautogui.position()
    return (pos.x, pos.y)