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

_ROOT_DIR = os.path.dirname(os.path.abspath(__file__))
_STARTUP_TRACE_LOG = os.path.join(_ROOT_DIR, "logs", "test_startup.log")
try:
    os.makedirs(os.path.dirname(_STARTUP_TRACE_LOG), exist_ok=True)
    with open(_STARTUP_TRACE_LOG, "a", encoding="utf-8") as f:
        f.write(f"[{datetime.now().isoformat()}] main.py loaded. Executable: {sys.executable}\n")
except OSError:
    pass

# --- pythonw.exe safety ---
# When launched via pythonw.exe (hidden, no console), sys.stdout and sys.stderr
# are often None or invalid handles (if the parent exited). This breaks faulthandler.enable(),
# print(), and exception logging. Redirect both to a persistent log file.
if sys.executable.lower().endswith("pythonw.exe"):
    os.makedirs(os.path.join(os.path.dirname(os.path.abspath(__file__)), "logs"), exist_ok=True)
    _log_path = os.path.join(os.path.dirname(os.path.abspath(__file__)), "logs", "echo_pythonw.log")
    _log_file = open(_log_path, "a", encoding="utf-8")
    sys.stdin = open(os.devnull, "r")
    sys.stdout = _log_file
    sys.stderr = _log_file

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
    ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID("Echo.Desktop.1")
except Exception:
    pass  # Non-critical: taskbar grouping may not work but app still functions

import win32event
import win32api
import winerror

MUTEX_NAME = "Global\\Echo_SingleInstance_Mutex"
_mutex_handle = None

def _startup_log(message):
    timestamp = datetime.now().isoformat(timespec="milliseconds")
    print(f"[Echo startup] at={timestamp} pid={os.getpid()} {message}", flush=True)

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

def release_single_instance_lock():
    global _mutex_handle
    if _mutex_handle:
        try:
            win32api.CloseHandle(_mutex_handle)
        except Exception:
            pass
        _mutex_handle = None

def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--restart", action="store_true")
    parser.add_argument("--replacement-for", type=int, help="PID of the process being replaced")
    parser.add_argument("--secret", type=str, help="Handoff secret token")
    parser.add_argument("--restart-recovery", action="store_true", help="Replacement launched after an initial startup failure")
    args, unknown = parser.parse_known_args()

    if args.restart or args.replacement_for:
        if not args.replacement_for or args.replacement_for <= 0 or not args.secret:
            print("Restart replacement arguments are incomplete.", file=sys.stderr, flush=True)
            sys.exit(2)
        try:
            from config.constants import DATABASE_DIR
            from execution.restart_handoff import publish_handoff_signal
            publish_handoff_signal(
                DATABASE_DIR, args.secret, "accepted",
                process_id=os.getpid(), parent_pid=args.replacement_for,
            )
            _startup_log(f"replacement accepted handoff parent_pid={args.replacement_for}")
        except Exception as e:
            print(f"Restart handoff could not be authenticated: {type(e).__name__}", file=sys.stderr, flush=True)
            sys.exit(2)

        # Wait up to 10 seconds for previous instance to exit
        _startup_log(f"replacement waiting for single-instance mutex parent_pid={args.replacement_for} timeout=10s")
        if not acquire_single_instance_lock(timeout=10.0):
            _startup_log(f"replacement mutex acquisition failed parent_pid={args.replacement_for}")
            sys.exit(1)
        _startup_log(f"replacement acquired single-instance mutex parent_pid={args.replacement_for}")

    else:
        # Standard launch mode
        if not acquire_single_instance_lock(timeout=0):
            print("Another instance of Echo is already running. Exiting.")
            sys.exit(0)
        try:
            from config.constants import DATABASE_DIR
            from execution.restart_handoff import cleanup_stale_handoff_signals
            cleanup_stale_handoff_signals(DATABASE_DIR, max_age_seconds=0.0)
        except Exception:
            pass

    # Enable fault handler for low-level C crashes
    try:
        # Use the explicit log file if we redirected stderr
        fh_file = sys.stderr if hasattr(sys.stderr, 'fileno') else None
        if 'echo_pythonw.log' in str(getattr(sys.stderr, 'name', '')):
            faulthandler.enable(file=sys.stderr)
        elif fh_file is not None:
            faulthandler.enable(file=fh_file)
    except Exception:
        pass  # Non-critical: C-level crash traces won't be available

    # Add global exception hook to catch UI/Thread crashes that Qt might swallow
    def global_excepthook(exc_type, exc_value, exc_traceback):
        print(f"UNHANDLED EXCEPTION: {exc_value}", file=sys.stderr)
        traceback.print_exception(exc_type, exc_value, exc_traceback)
        os.makedirs("logs", exist_ok=True)
        with open("logs/runtime_crash.log", "a", encoding="utf-8") as f:
            f.write(f"\n=== Crash at {datetime.now().isoformat()} ===\n")
            traceback.print_exception(exc_type, exc_value, exc_traceback, file=f)
    sys.excepthook = global_excepthook

    _startup_log("mutex acquired; controller initialization starting")
    try:
        from interfaces.qt_app import EchoUIController
        app = EchoUIController()
        if args.replacement_for and args.secret:
            app._restart_handoff_secret = args.secret
            app._restart_handoff_parent_pid = args.replacement_for
            app._restart_recovery = bool(args.restart_recovery)
            if hasattr(app, "chat") and hasattr(app.chat, "set_self_restart"):
                app.chat.set_self_restart(True)
        _startup_log("EchoUIController initialization complete")
        exit_code = app.run()
        _startup_log(f"controller event loop returned exit_code={exit_code}")
        sys.exit(exit_code)
    except Exception as e:
        try:
            from interfaces.status_manager import status_manager
            status_manager.set_error("Startup failed", "STARTUP_FAILED")
        except Exception:
            pass
        crash_log_path = os.path.join(os.path.dirname(os.path.abspath(__file__)), "logs", "startup_crash.log")
        with open(crash_log_path, "a", encoding="utf-8") as f:
            f.write(f"\n=== Startup failure at {datetime.now().isoformat()} ===\n")
            f.write(traceback.format_exc())
            f.flush()

        print(f"[Echo startup] Startup failed: {type(e).__name__}: {e}", file=sys.stderr, flush=True)
        traceback.print_exception(type(e), e, e.__traceback__, file=sys.stderr)

        # Flush standard streams if we redirected them
        if hasattr(sys.stdout, 'flush'): sys.stdout.flush()
        if hasattr(sys.stderr, 'flush'): sys.stderr.flush()

        # Do NOT raise here, as unhandled exceptions in pythonw can cause silent crashes or dialogs
        # just exit
        sys.exit(1)
    finally:
        release_single_instance_lock()
        _startup_log("single-instance lock released")

if __name__ == "__main__":
    try:
        main()
    except Exception:
        os.makedirs("logs", exist_ok=True)
        with open("logs/startup_crash.log", "a", encoding="utf-8") as f:
            f.write(f"\n=== Crash at {datetime.now().isoformat()} ===\n")
            f.write(traceback.format_exc())
        raise
