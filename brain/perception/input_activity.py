"""
Real user-input idle time, read straight from Windows - not a proxy
like "has the active window changed", but the actual last moment the
OS saw a keypress, mouse move, click, or scroll, system-wide.

Why ctypes and not a library like `pynput`:

- Windows already tracks this. GetLastInputInfo() is the same signal
  Windows itself uses to decide when to dim the screen or lock it -
  it's correct by construction, and it covers keyboard + mouse with
  no extra setup.
- It's one synchronous call. No background thread, no global hook, no
  permissions prompt - unlike a hook-based approach, which needs a
  listener running continuously and its own "last seen" state.
- No new dependency. ctypes is part of the Python standard library;
  pynput would be one more third-party package to install and trust.

This only works on Windows, which is fine - Echo ships as a Windows
tray app (see launcher/autostart).
"""

import ctypes


class _LASTINPUTINFO(ctypes.Structure):
    """Mirrors the Windows LASTINPUTINFO struct so ctypes knows how to
    lay out the memory GetLastInputInfo() writes into. Field names and
    order must match the Windows API exactly - this isn't our naming
    choice, it's dictated by the OS.
    """

    _fields_ = [
        ("cbSize", ctypes.c_uint),
        ("dwTime", ctypes.c_uint),
    ]


def get_idle_seconds() -> float:
    """Seconds since the last keyboard or mouse input, system-wide.

    Returns 0.0 if the underlying Windows call fails for any reason -
    fails safe by assuming "active" rather than crashing Brain's think
    loop or falsely reporting a long idle streak.
    """

    info = _LASTINPUTINFO()
    info.cbSize = ctypes.sizeof(_LASTINPUTINFO)

    if not ctypes.windll.user32.GetLastInputInfo(ctypes.byref(info)):
        return 0.0

    millis_since_boot = ctypes.windll.kernel32.GetTickCount()
    idle_millis = millis_since_boot - info.dwTime

    return idle_millis / 1000.0


def is_foreground_fullscreen() -> bool:
    """Return whether the foreground window covers its monitor, without capture/hooks."""
    if not hasattr(ctypes, "windll"):
        return False

    class _RECT(ctypes.Structure):
        _fields_ = [("left", ctypes.c_long), ("top", ctypes.c_long),
                    ("right", ctypes.c_long), ("bottom", ctypes.c_long)]

    class _MONITORINFO(ctypes.Structure):
        _fields_ = [("cbSize", ctypes.c_ulong), ("rcMonitor", _RECT),
                    ("rcWork", _RECT), ("dwFlags", ctypes.c_ulong)]

    try:
        user32 = ctypes.windll.user32
        hwnd = user32.GetForegroundWindow()
        if not hwnd:
            return False
        rect = _RECT()
        monitor = user32.MonitorFromWindow(hwnd, 2)  # MONITOR_DEFAULTTONEAREST
        info = _MONITORINFO()
        info.cbSize = ctypes.sizeof(_MONITORINFO)
        if not monitor or not user32.GetWindowRect(hwnd, ctypes.byref(rect)):
            return False
        if not user32.GetMonitorInfoW(monitor, ctypes.byref(info)):
            return False
        screen = info.rcMonitor
        tolerance = 2
        return (abs(rect.left - screen.left) <= tolerance
                and abs(rect.top - screen.top) <= tolerance
                and abs(rect.right - screen.right) <= tolerance
                and abs(rect.bottom - screen.bottom) <= tolerance)
    except Exception:
        return False
