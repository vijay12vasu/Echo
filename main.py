"""
main.py

Real entry point for Echo (tray icon + hotkey + chat window + island window).
"""

import os
import sys
import time
import argparse
import traceback
from datetime import datetime
import faulthandler

# MUST be set before webview initializes to prevent the WebView2 EdgeChromium
# background from rendering as a solid dark block, ensuring true alpha transparency
os.environ['WEBVIEW2_DEFAULT_BACKGROUND_COLOR'] = '00FFFFFF'

# Must run before anything that touches a relative path at import/
# construction time.
os.chdir(os.path.dirname(os.path.abspath(__file__)))

# Set AppUserModelID before QApplication is created.
# This ensures Windows groups the taskbar button correctly and that
# ITaskbarList3 targets the right button for progress indicators.
import ctypes
try:
    ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID("EchoAI.Desktop.1")
except Exception:
    pass  # Non-critical: taskbar grouping may not work but app still functions

import win32event
import win32api
import winerror

MUTEX_NAME = "Global\\EchoAI_SingleInstance_Mutex"
_mutex_handle = None

def acquire_single_instance_lock(timeout=0):
    global _mutex_handle
    start_time = time.time()
    
    while True:
        _mutex_handle = win32event.CreateMutex(None, False, MUTEX_NAME)
        last_error = win32api.GetLastError()
        
        if last_error != winerror.ERROR_ALREADY_EXISTS:
            return True
            
        if _mutex_handle:
            win32api.CloseHandle(_mutex_handle)
            _mutex_handle = None
            
        if time.time() - start_time >= timeout:
            return False
            
        time.sleep(0.5)

def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--restart", action="store_true")
    args = parser.parse_args()

    if args.restart:
        # Wait up to 5 seconds for previous instance to exit
        if not acquire_single_instance_lock(timeout=5.0):
            print("Failed to acquire lock after restart. Another instance is still running.")
            sys.exit(1)
            
        def _notify_success():
            import time
            time.sleep(1.0)
            try:
                from interfaces.notifications import notification_manager
                notification_manager.notify_response_completed(
                    message="Restart Complete",
                    result="✓ Echo restarted successfully",
                    is_focused=False
                )
            except Exception:
                pass
        import threading
        threading.Thread(target=_notify_success, daemon=True).start()
    else:
        # Standard launch mode
        if not acquire_single_instance_lock(timeout=0):
            print("Another instance of Echo is already running. Exiting.")
            sys.exit(0)

    # Enable fault handler for low-level C crashes
    faulthandler.enable()

    # Add global exception hook to catch UI/Thread crashes that Qt might swallow
    def global_excepthook(exc_type, exc_value, exc_traceback):
        print(f"UNHANDLED EXCEPTION: {exc_value}", file=sys.stderr)
        traceback.print_exception(exc_type, exc_value, exc_traceback)
        os.makedirs("logs", exist_ok=True)
        with open("logs/runtime_crash.log", "a", encoding="utf-8") as f:
            f.write(f"\n=== Crash at {datetime.now().isoformat()} ===\n")
            traceback.print_exception(exc_type, exc_value, exc_traceback, file=f)
    sys.excepthook = global_excepthook

    print(f"[Echo main.py] Mutex acquired. PID={os.getpid()}. Initializing EchoUIController...", flush=True)
    from interfaces.qt_app import EchoUIController
    app = EchoUIController()
    print("[Echo main.py] EchoUIController initialized. Starting event loops...", flush=True)
    app.run()
    print("[Echo main.py] Event loops exited. Echo is shutting down.", flush=True)

if __name__ == "__main__":
    try:
        main()
    except Exception:
        os.makedirs("logs", exist_ok=True)
        with open("logs/startup_crash.log", "a", encoding="utf-8") as f:
            f.write(f"\n=== Crash at {datetime.now().isoformat()} ===\n")
            f.write(traceback.format_exc())
        raise