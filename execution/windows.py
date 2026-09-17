# execution/windows.py
"""
execution/windows.py

Real window management - finding, listing, and forcing focus onto
actual OS windows. First genuinely "real" (not just visual) piece of
Computer Control - interfaces/virtual_cursor.py draws an orb, but
nothing before this touched a real window from code.

force_foreground() lives here (not interfaces/) because execution/
must never import from interfaces/ (see docs/AUTONOMOUS_WORKSPACE.md)
- window-focusing is a general OS primitive, not chat-window-specific.
interfaces/chat.py now imports it from here instead.
"""

import ctypes
from ctypes import wintypes

import pygetwindow as gw

from brain.perception.all_windows import get_all_windows


user32 = ctypes.windll.user32
kernel32 = ctypes.windll.kernel32

user32.GetForegroundWindow.restype = wintypes.HWND
user32.GetWindowTextLengthW.argtypes = [wintypes.HWND]
user32.GetWindowTextLengthW.restype = ctypes.c_int
user32.GetWindowTextW.argtypes = [wintypes.HWND, wintypes.LPWSTR, ctypes.c_int]
user32.GetWindowTextW.restype = ctypes.c_int
user32.GetWindowThreadProcessId.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.DWORD)]
user32.GetWindowThreadProcessId.restype = wintypes.DWORD
kernel32.GetCurrentThreadId.restype = wintypes.DWORD
user32.AttachThreadInput.argtypes = [wintypes.DWORD, wintypes.DWORD, wintypes.BOOL]
user32.AttachThreadInput.restype = wintypes.BOOL
user32.ShowWindow.argtypes = [wintypes.HWND, ctypes.c_int]
user32.ShowWindow.restype = wintypes.BOOL
user32.BringWindowToTop.argtypes = [wintypes.HWND]
user32.BringWindowToTop.restype = wintypes.BOOL
user32.SetForegroundWindow.argtypes = [wintypes.HWND]
user32.SetForegroundWindow.restype = wintypes.BOOL

SW_RESTORE = 9


def _as_int(hwnd) -> int:
    """pygetwindow stores its window handle as a ctypes pointer object,
    not a plain int (its own source has a 'TODO fix this' comment
    admitting this). Normalizing here means truthiness checks and
    ctypes calls elsewhere in this file behave predictably no matter
    which caller handed us the handle.
    """

    if hwnd is None:
        return 0
    if isinstance(hwnd, int):
        return hwnd
    return int(ctypes.cast(hwnd, ctypes.c_void_p).value or 0)


def force_foreground(hwnd: int) -> None:
    """Brings hwnd to the real OS foreground, bypassing Windows' normal
    focus-stealing restriction (background processes can't normally
    steal focus - see the AttachThreadInput dance below, the same
    documented trick Copilot/Spotlight-style launchers use). Safe to
    call from any thread - unlike SetWindowLong/SetLayeredWindow-
    Attributes elsewhere in this project, these Win32 calls are
    designed to operate across threads/processes.
    """

    hwnd = _as_int(hwnd)

    if not hwnd:
        return

    try:

        current_thread_id = kernel32.GetCurrentThreadId()
        foreground_hwnd = user32.GetForegroundWindow()
        foreground_thread_id = user32.GetWindowThreadProcessId(foreground_hwnd, None)

        attached = False

        if foreground_thread_id and foreground_thread_id != current_thread_id:
            attached = bool(
                user32.AttachThreadInput(current_thread_id, foreground_thread_id, True)
            )

        try:
            user32.ShowWindow(hwnd, SW_RESTORE)
            user32.BringWindowToTop(hwnd)
            user32.SetForegroundWindow(hwnd)
        finally:
            if attached:
                user32.AttachThreadInput(current_thread_id, foreground_thread_id, False)

    except Exception:
        pass


def _find_window(title_substring: str):
    """First pygetwindow Window whose title contains title_substring
    (case-insensitive), or None. Partial match on purpose - 'chrome'
    should find 'New Tab - Google Chrome' without the AI needing the
    exact window title.
    """

    needle = title_substring.strip().lower()

    if not needle:
        return None

    try:
        windows = gw.getAllWindows()
    except Exception:
        return None

    for window in windows:
        if window.title and needle in window.title.lower():
            return window

    return None


def focus_window(app_name: str) -> str:
    """Tool function exposed to the AI. Brings an already-open window
    to the real foreground by partial title match.
    """

    window = _find_window(app_name)

    if window is None:
        return f"I couldn't find a window matching '{app_name}'. It may not be open right now."

    force_foreground(window._hWnd)
    
    # Verify focus changed
    import time
    from brain.perception.active_window import get_active_window_info
    
    for _ in range(5):
        time.sleep(0.5)
        active = get_active_window_info()
        if window.title.lower() in active["title"].lower():
            return f"Brought '{window.title}' to the front successfully."
            
    return f"Attempted to bring '{window.title}' to the front, but could not verify focus changed. Current focus: {active['title']}"


def list_open_windows() -> str:
    """Tool function exposed to the AI - reuses
    brain/perception/all_windows.py rather than re-implementing
    enumeration a second time here.
    """

    titles = get_all_windows()

    if not titles:
        return "No open windows detected."

    return "Open windows:\n" + "\n".join(f"- {t}" for t in titles)


def minimize_window(app_name: str) -> str:
    window = _find_window(app_name)
    if window is None:
        return f"I couldn't find a window matching '{app_name}'."
    window.minimize()
    return f"Minimized '{window.title}'."


def maximize_window(app_name: str) -> str:
    window = _find_window(app_name)
    if window is None:
        return f"I couldn't find a window matching '{app_name}'."
    window.maximize()
    return f"Maximized '{window.title}'."


def restore_window(app_name: str) -> str:
    window = _find_window(app_name)
    if window is None:
        return f"I couldn't find a window matching '{app_name}'."
    window.restore()
    return f"Restored '{window.title}'."


def close_window(app_name: str) -> str:
    window = _find_window(app_name)
    if window is None:
        return f"I couldn't find a window matching '{app_name}'."
    window.close()
    return f"Closed window '{window.title}'."


def move_resize_window(app_name: str, x: int = None, y: int = None, width: int = None, height: int = None) -> str:
    window = _find_window(app_name)
    if window is None:
        return f"I couldn't find a window matching '{app_name}'."
    
    if x is not None and y is not None:
        window.moveTo(x, y)
    
    if width is not None and height is not None:
        window.resizeTo(width, height)
        
    return f"Moved/Resized '{window.title}'."


def get_active_window() -> str:
    hwnd = user32.GetForegroundWindow()
    if hwnd:
        length = user32.GetWindowTextLengthW(hwnd)
        if length > 0:
            buf = ctypes.create_unicode_buffer(length + 1)
            user32.GetWindowTextW(hwnd, buf, length + 1)
            return buf.value
    return "No active window detected."