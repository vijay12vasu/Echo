"""Child process harness for the isolated restart integration test."""

import argparse
import builtins
import json
import os
from pathlib import Path
import sys
import threading
import time
from types import ModuleType

from PySide6.QtCore import QCoreApplication, QTimer


def _record(path, event, **values):
    item = {"event": event, "pid": os.getpid(), "ppid": os.getppid(), **values}
    with open(path, "a", encoding="utf-8") as stream:
        stream.write(json.dumps(item) + "\n")


class _LegacyStatusManager:
    """Models an already-running process with the older status API."""

    def __init__(self, events_path):
        self.events_path = events_path

    def update_status(self, **kwargs):
        _record(self.events_path, "legacy_status_update", values=kwargs)
        return True

    def set_error(self, *_args):
        return True


def _parent(args):
    root = Path(__file__).resolve().parents[2]
    sys.path.insert(0, str(root))
    main = _load_main_without_project_log(args.handoff_dir)
    from execution.lifecycle import LifecycleManager
    main.MUTEX_NAME = args.mutex_name
    import config.constants
    config.constants.DATABASE_DIR = args.handoff_dir
    app = QCoreApplication([])

    class OldControllerStub:
        def __init__(self):
            _record(args.events, "old_ready", mutex_acquired=True)

        def run(self):
            def command_factory(_executable, _main_script, parent_pid, secret, recovery=False):
                command_factory.launch_count += 1
                mode = args.first_mode if command_factory.launch_count == 1 else "normal"
                command = [
                    sys.executable, str(Path(__file__).resolve()), "--role", "replacement",
                    "--mutex-name", args.mutex_name,
                    "--handoff-dir", args.handoff_dir,
                    "--events", args.events,
                    "--mode", mode,
                    "--replacement-for", str(parent_pid), "--secret", secret,
                ]
                if recovery:
                    command.append("--restart-recovery")
                return command
            command_factory.launch_count = 0

            lifecycle = LifecycleManager(
                status_manager_instance=_LegacyStatusManager(args.events),
                handoff_dir=args.handoff_dir,
                replacement_command_factory=command_factory,
                handoff_timeout_seconds=args.handoff_timeout,
                ui_ready_timeout_seconds=args.ui_ready_timeout,
            )

            def restart():
                result = lifecycle.restart_echo()
                if result:
                    _record(args.events, "restart_error", detail=str(result))
                    # QTimer.singleShot from this worker may bind to a thread
                    # without an event loop. QApplication.quit is thread-safe.
                    app.quit()

            threading.Thread(target=restart, name="isolated-restart", daemon=False).start()
            exit_code = app.exec()
            _record(args.events, "old_stopped", exit_code=exit_code)
            return exit_code

    _install_controller_stub(OldControllerStub)
    sys.argv = ["main.py"]
    try:
        main.main()
    except SystemExit as exc:
        _record(args.events, "old_main_exit", exit_code=exc.code or 0)
        return exc.code or 0
    return 0


def _load_main_without_project_log(handoff_dir):
    """Import real main.py while redirecting its pre-existing test log side effect."""
    original_open = builtins.open
    project_test_log = r"D:\PROJECTS###\echo_structure\echo\logs\test_startup.log"

    def redirected_open(file, *args, **kwargs):
        absolute_file = os.path.normcase(os.path.abspath(os.fspath(file)))
        if absolute_file == os.path.normcase(project_test_log):
            file = os.path.join(handoff_dir, "main_import.log")
        elif os.path.basename(absolute_file).lower() in {"startup_crash.log", "runtime_crash.log"}:
            file = os.path.join(handoff_dir, os.path.basename(absolute_file))
        return original_open(file, *args, **kwargs)

    builtins.open = redirected_open
    try:
        import main
        return main
    finally:
        builtins.open = original_open


def _install_controller_stub(controller):
    # main.py imports the controller only after publishing the authenticated
    # handoff marker and acquiring its mutex. Avoid importing the heavyweight
    # production UI before that protocol can progress.
    module = ModuleType("interfaces.qt_app")
    module.EchoUIController = controller
    sys.modules["interfaces.qt_app"] = module


def _replacement(args):
    if not args.replacement_for or not args.secret:
        raise ValueError("replacement handoff requires parent PID and secret")
    if args.mode == "reject":
        _record(args.events, "replacement_rejected_before_handoff", parent_pid=args.replacement_for)
        return 4
    root = Path(__file__).resolve().parents[2]
    sys.path.insert(0, str(root))
    main = _load_main_without_project_log(args.handoff_dir)
    main.MUTEX_NAME = args.mutex_name
    import config.constants
    config.constants.DATABASE_DIR = args.handoff_dir

    class ReplacementControllerStub:
        def __init__(self):
            if args.mode == "startup_failure":
                raise RuntimeError("isolated replacement initialization failure")
            self.app = QCoreApplication([])
            self.controller_initialized = True
            _record(args.events, "replacement_mutex_acquired", parent_pid=args.replacement_for,
                    mutex_acquired=main._mutex_handle is not None)

        def run(self):
            if args.mode == "stall":
                QTimer.singleShot(10000, self.app.quit)
                return self.app.exec()

            def after_event_loop_starts():
                from execution.restart_handoff import publish_handoff_signal
                _record(
                    args.events, "replacement_ui_ready",
                    parent_pid=args.replacement_for,
                    mutex_acquired=main._mutex_handle is not None,
                    controller_initialized=self.controller_initialized,
                    qt_event_loop_running=QCoreApplication.instance() is self.app,
                )
                publish_handoff_signal(
                    args.handoff_dir, args.secret, "ui_ready",
                    process_id=os.getpid(), parent_pid=args.replacement_for,
                )
                def report_after_parent_exit():
                    if _process_has_exited(args.replacement_for):
                        _record(args.events, "replacement_notification_delivered",
                                parent_pid=args.replacement_for,
                                notification_type=("restart_recovered" if args.restart_recovery else "restart_complete"))
                        QTimer.singleShot(250, self.app.quit)
                    else:
                        QTimer.singleShot(25, report_after_parent_exit)
                QTimer.singleShot(25, report_after_parent_exit)

            QTimer.singleShot(0, after_event_loop_starts)
            return self.app.exec()

    _install_controller_stub(ReplacementControllerStub)
    sys.argv = ["main.py", "--replacement-for", str(args.replacement_for), "--secret", args.secret]
    if args.restart_recovery:
        sys.argv.append("--restart-recovery")
    try:
        main.main()
    except SystemExit as exc:
        _record(args.events, "replacement_exit", exit_code=exc.code or 0)
        return exc.code or 0
    return 0


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--role", choices=("parent", "replacement"), required=True)
    parser.add_argument("--mutex-name", required=True)
    parser.add_argument("--handoff-dir", required=True)
    parser.add_argument("--events", required=True)
    parser.add_argument("--replacement-for", type=int)
    parser.add_argument("--secret")
    parser.add_argument("--mode", default="normal")
    parser.add_argument("--first-mode", default="normal")
    parser.add_argument("--handoff-timeout", type=float, default=15.0)
    parser.add_argument("--ui-ready-timeout", type=float, default=45.0)
    parser.add_argument("--restart-recovery", action="store_true")
    args = parser.parse_args()
    os.makedirs(args.handoff_dir, exist_ok=True)
    return _parent(args) if args.role == "parent" else _replacement(args)


def _process_has_exited(pid):
    import ctypes
    from ctypes import wintypes
    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel32.OpenProcess.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
    kernel32.OpenProcess.restype = wintypes.HANDLE
    kernel32.WaitForSingleObject.argtypes = [wintypes.HANDLE, wintypes.DWORD]
    kernel32.WaitForSingleObject.restype = wintypes.DWORD
    kernel32.CloseHandle.argtypes = [wintypes.HANDLE]
    kernel32.CloseHandle.restype = wintypes.BOOL
    handle = kernel32.OpenProcess(0x00100000, False, int(pid))
    if not handle:
        return ctypes.get_last_error() == 87
    try:
        return kernel32.WaitForSingleObject(handle, 0) == 0
    finally:
        kernel32.CloseHandle(handle)


if __name__ == "__main__":
    raise SystemExit(main())
