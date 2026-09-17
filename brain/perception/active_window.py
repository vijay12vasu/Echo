import ctypes
from ctypes import wintypes
import psutil
import pygetwindow as gw

def get_active_window() -> str:
    info = get_active_window_info()
    return info.get("title", "Unknown")

def get_active_window_info() -> dict:
    """Returns structured state about the active window and process."""
    try:
        user32 = ctypes.windll.user32
        hwnd = user32.GetForegroundWindow()
        if not hwnd: 
            return {"title": "Unknown", "app": "Unknown", "pid": 0}
        
        length = user32.GetWindowTextLengthW(hwnd)
        buf = ctypes.create_unicode_buffer(length + 1)
        user32.GetWindowTextW(hwnd, buf, length + 1)
        title = buf.value
        
        pid = wintypes.DWORD()
        user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
        
        app_name = "Unknown"
        if pid.value > 0:
            try:
                p = psutil.Process(pid.value)
                app_name = p.name()
                # Remove .exe for cleaner output
                if app_name.lower().endswith(".exe"):
                    app_name = app_name[:-4]
            except Exception:
                pass
                
        return {
            "title": title or "Unknown", 
            "app": app_name, 
            "pid": pid.value
        }
    except Exception:
        pass
        
    return {"title": "Unknown", "app": "Unknown", "pid": 0}