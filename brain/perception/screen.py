"""
Captures a screenshot of the user's screen - what's actually being
looked at, not just the active window's title (which is all Observer
normally tracks). Deliberately kept separate from Observer's regular
observe() cycle rather than folded into context: screenshots should
only be taken when actually needed (on-demand for now; later, rarely,
on a window-change cooldown) - not on every observe() call, which runs
on every message and every 15-second proactive check. Capturing and
analyzing a screenshot that often would be slow, wasteful of API
quota, and a real privacy concern (see execution/screen.py for where
the image actually gets sent).

Uses PIL's ImageGrab - Windows and macOS only, which is fine since
echoAI targets Windows. No new dependency: Pillow is already installed
for the tray icon (interfaces/tray.py).
"""

from PIL import ImageGrab


def capture_screenshot():
    """Takes a screenshot of the primary display right now and returns
    it as a PIL Image, ready to send to a vision model.
    """

    return ImageGrab.grab()