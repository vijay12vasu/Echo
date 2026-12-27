"""Bounded, authenticated lifecycle management for Echo restart handoff."""

import logging
import os
import subprocess
import sys
import threading
import time
import uuid

from config.constants import DATABASE_DIR
from execution.restart_handoff import (
    handoff_signal_path,
    read_handoff_signal,
    remove_handoff_signal,
)
from interfaces.status_manager import status_manager


_RESTART_GUARD = threading.Lock()
_HANDOFF_TIMEOUT_SECONDS = 15.0
_UI_READY_TIMEOUT_SECONDS = 45.0
_PARENT_EXIT_TIMEOUT_SECONDS = 10.0
_CHILD_TERMINATE_TIMEOUT_SECONDS = 3.0


class LifecycleManager:
    def __init__(self, orchestrator=None, *, status_manager_instance=None,
                 handoff_dir=None, replacement_command_factory=None,
                 handoff_timeout_seconds=None, ui_ready_timeout_seconds=None):
        self.orchestrator = orchestrator
        # Injection seams isolate process-level tests from Echo's production
        # mutex, database, and replacement command.
        self.status_manager = status_manager_instance or status_manager
        self.handoff_dir = handoff_dir or DATABASE_DIR
        self.replacement_command_factory = replacement_command_factory
        self.handoff_timeout_seconds = (
            _HANDOFF_TIMEOUT_SECONDS if handoff_timeout_seconds is None
            else max(0.0, float(handoff_timeout_seconds))
        )
        self.ui_ready_timeout_seconds = (
            _UI_READY_TIMEOUT_SECONDS if ui_ready_timeout_seconds is None
            else max(0.0, float(ui_ready_timeout_seconds))
        )

    def _logger(self):
        os.makedirs(self.handoff_dir, exist_ok=True)
        logger = logging.getLogger("lifecycle")
        logger.setLevel(logging.INFO)
        if not logger.handlers:
            handler = logging.FileHandler(os.path.join(self.handoff_dir, "lifecycle.log"))
            handler.setFormatter(logging.Formatter(
                "%(asctime)s - %(name)s - %(levelname)s - %(message)s"
            ))
            logger.addHandler(handler)
        return logger

    def _set_lifecycle_status(self, method_name, *args):
        """A stale imported status API must never abort a process handoff."""
        method = getattr(self.status_manager, method_name, None)
        if callable(method):
            try:
                return bool(method(*args))
            except Exception:
                pass
        update_status = getattr(self.status_manager, "update_status", None)
        if callable(update_status):
            try:
                if method_name == "set_restarting":
                    return bool(update_status(presence_state="working", message="Restarting..."))
                if method_name == "set_error":
                    return bool(update_status(
                        presence_state="error",
                        message=args[0] if args else "Restart failed",
                    ))
            except Exception:
                pass
        return False

    def _replacement_command(self, executable, main_script, parent_pid, secret, recovery=False):
        if self.replacement_command_factory:
            return self.replacement_command_factory(
                executable, main_script, parent_pid, secret, recovery
            )
        command = [
            executable, main_script,
            "--replacement-for", str(parent_pid),
            "--secret", secret,
        ]
        if recovery:
            command.append("--restart-recovery")
        return command

    def _launch_replacement(self, logger, parent_pid, *, recovery=False):
        secret = str(uuid.uuid4())
        executable = sys.executable
        main_script = os.path.join(
            os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "main.py"
        )
        command = self._replacement_command(
            executable, main_script, parent_pid, secret, recovery=recovery
        )
        # The secret is deliberately omitted from this log line.
        logger.info(
            "replacement command=%s %s --replacement-for %s --secret [redacted]",
            executable, main_script, parent_pid,
        )
        if recovery:
            logger.info("launching authenticated recovery replacement; parent_pid=%s", parent_pid)
        try:
            process = subprocess.Popen(command, creationflags=0x00000200)
        except Exception as exc:
            logger.exception("replacement launch failed; parent_pid=%s", parent_pid)
            return None, secret, f"Could not launch replacement process: {type(exc).__name__}"
        logger.info("replacement launched; parent_pid=%s replacement_pid=%s",
                    parent_pid, process.pid)
        return process, secret, None

    @staticmethod
    def _matches_spawned_pid(payload_pid, process):
        """Accept either the direct spawned PID or its immediate Windows venv Python child."""
        if payload_pid == process.pid:
            return True
        if getattr(process, "_resolved_child_pid", None) == payload_pid:
            return True
        try:
            import psutil
            proc = psutil.Process(int(payload_pid))
            if proc.ppid() == process.pid and "python" in proc.name().lower():
                process._resolved_child_pid = int(payload_pid)
                return True
        except Exception:
            pass
        return False

    def _wait_for_marker(self, logger, process, secret, parent_pid, stage, timeout):
        expected_path = handoff_signal_path(self.handoff_dir, secret, stage)
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            payload = read_handoff_signal(self.handoff_dir, secret, stage)
            if payload is not None:
                if (self._matches_spawned_pid(payload["process_id"], process)
                        and payload["parent_pid"] == parent_pid):
                    logger.info("replacement handoff stage=%s verified; parent_pid=%s replacement_pid=%s",
                                stage, parent_pid, payload["process_id"])
                    return payload
                logger.warning("rejected mismatched handoff stage=%s expected_pid=%s",
                               stage, process.pid)
                return None
            exit_code = process.poll()
            if exit_code is not None:
                logger.error("replacement exited before stage=%s; parent_pid=%s replacement_pid=%s exit_code=%s",
                             stage, parent_pid, process.pid, exit_code)
                return None
            time.sleep(0.1)
        logger.error("replacement timed out at stage=%s; parent_pid=%s replacement_pid=%s",
                     stage, parent_pid, process.pid)
        # Keep the expected path referenced so the caller can clean only this
        # attempt's marker, never a stale marker from another restart.
        if os.path.exists(expected_path):
            logger.warning("handoff marker was present but invalid at stage=%s", stage)
        return None

    @staticmethod
    def _terminate_spawned_process(logger, process):
        """Stop only the exact child (and any venv Python child) created by this restart attempt."""
        resolved_child = getattr(process, "_resolved_child_pid", None)
        if resolved_child and resolved_child != process.pid:
            try:
                import psutil
                child = psutil.Process(int(resolved_child))
                child.terminate()
                child.wait(timeout=_CHILD_TERMINATE_TIMEOUT_SECONDS)
            except Exception:
                try:
                    import psutil
                    psutil.Process(int(resolved_child)).kill()
                except Exception:
                    pass
        if process.poll() is not None:
            return process.returncode
        logger.error("terminating unready replacement child; replacement_pid=%s", process.pid)
        try:
            try:
                import psutil
                parent = psutil.Process(process.pid)
                for grandchild in parent.children(recursive=True):
                    if "python" in grandchild.name().lower():
                        grandchild.terminate()
            except Exception:
                pass
            process.terminate()
            return process.wait(timeout=_CHILD_TERMINATE_TIMEOUT_SECONDS)
        except subprocess.TimeoutExpired:
            logger.error("replacement did not stop after terminate; replacement_pid=%s", process.pid)
            process.kill()
            return process.wait(timeout=_CHILD_TERMINATE_TIMEOUT_SECONDS)
        except Exception:
            logger.exception("failed to stop unready replacement child; replacement_pid=%s", process.pid)
            return process.poll()

    def _wait_for_ui_ready(self, logger, process, secret, parent_pid):
        payload = self._wait_for_marker(
            logger, process, secret, parent_pid, "ui_ready", self.ui_ready_timeout_seconds
        )
        if payload is not None:
            remove_handoff_signal(self.handoff_dir, secret, "ui_ready")
            logger.info("replacement READY; parent_pid=%s replacement_pid=%s",
                        parent_pid, process.pid)
            return True
        return False

    def _cancel_active_task(self, logger):
        if not self.orchestrator or not self.orchestrator.has_active_run():
            return
        logger.info("restart cancelling active task")
        self.orchestrator.cancel()
        deadline = time.monotonic() + 10.0
        while self.orchestrator.has_active_run() and time.monotonic() < deadline:
            time.sleep(0.5)
        if self.orchestrator.has_active_run():
            logger.warning("active task cancellation timed out; continuing restart")
        else:
            logger.info("active task cancellation completed")

    def restart_echo(self) -> str:
        logger = self._logger()
        if not _RESTART_GUARD.acquire(blocking=False):
            logger.warning("duplicate restart request rejected; pid=%s", os.getpid())
            return None
        try:
            return self._restart_echo_locked(logger)
        finally:
            _RESTART_GUARD.release()

    def _restart_echo_locked(self, logger):
        parent_pid = os.getpid()
        logger.info("restart accepted; parent_pid=%s", parent_pid)
        status_published = self._set_lifecycle_status("set_restarting")
        logger.info("RESTARTING status published=%s; parent_pid=%s", status_published, parent_pid)

        self._cancel_active_task(logger)
        replacement, secret, launch_error = self._launch_replacement(logger, parent_pid)
        if launch_error:
            self._set_lifecycle_status("set_error", "Restart could not be started", "RESTART_LAUNCH_FAILED")
            return f"Restart failed: {launch_error}"

        accepted = self._wait_for_marker(
            logger, replacement, secret, parent_pid, "accepted", self.handoff_timeout_seconds
        )
        if accepted is None:
            remove_handoff_signal(self.handoff_dir, secret, "accepted")
            exit_code = replacement.poll()
            if exit_code is None:
                self._terminate_spawned_process(logger, replacement)
            self._set_lifecycle_status("set_error", "Replacement did not accept restart handoff", "RESTART_HANDOFF_FAILED")
            return "Restart failed: The replacement did not accept the handoff. Echo is still running."
        remove_handoff_signal(self.handoff_dir, secret, "accepted")

        # Do not queue shutdown unless this exact child authenticated itself.
        from PySide6.QtCore import QCoreApplication, QMetaObject, Qt
        app = QCoreApplication.instance()
        if app is None:
            logger.error("old application instance unavailable; keeping parent alive; parent_pid=%s", parent_pid)
            self._terminate_spawned_process(logger, replacement)
            self._set_lifecycle_status("set_error", "Could not stop the current app", "RESTART_SHUTDOWN_FAILED")
            return "Restart failed: The current app could not be shut down safely."

        queued = QMetaObject.invokeMethod(app, "quit", Qt.QueuedConnection)
        if not queued:
            logger.error("old Qt shutdown could not be queued; keeping parent alive; parent_pid=%s", parent_pid)
            self._terminate_spawned_process(logger, replacement)
            self._set_lifecycle_status("set_error", "Could not stop the current app", "RESTART_SHUTDOWN_FAILED")
            return "Restart failed: The current app could not be shut down safely."
        logger.info("old Qt shutdown requested; parent_pid=%s replacement_pid=%s",
                    parent_pid, replacement.pid)

        # Break the cyclic deadlock: The child cannot initialize its UI until it
        # acquires the single-instance mutex. We must release it here manually so
        # the child can proceed while this thread waits for the ui_ready marker.
        try:
            from main import release_single_instance_lock
            release_single_instance_lock()
            logger.info("single-instance mutex released manually for handoff")
        except Exception as e:
            logger.warning("failed to manually release mutex: %s", type(e).__name__)

        if self._wait_for_ui_ready(logger, replacement, secret, parent_pid):
            return None

        exit_code = replacement.poll()
        if exit_code is None:
            self._terminate_spawned_process(logger, replacement)
            exit_code = replacement.poll()
        logger.error("replacement failed readiness; parent_pid=%s replacement_pid=%s exit_code=%s",
                     parent_pid, replacement.pid, exit_code)

        # The old Qt loop has stopped and released its mutex handle by the time
        # this non-daemon restart worker reaches here. Launch one authenticated
        # recovery replacement only after the failed child has exited.
        recovery, recovery_secret, recovery_error = self._launch_replacement(
            logger, parent_pid, recovery=True
        )
        if recovery_error:
            self._set_lifecycle_status("set_error", "Echo recovery could not be started", "RESTART_RECOVERY_FAILED")
            return f"Restart failed: recovery launch failed ({recovery_error})."
        recovery_accepted = self._wait_for_marker(
            logger, recovery, recovery_secret, parent_pid, "accepted", self.handoff_timeout_seconds
        )
        if recovery_accepted is not None and self._wait_for_ui_ready(logger, recovery, recovery_secret, parent_pid):
            remove_handoff_signal(self.handoff_dir, recovery_secret, "accepted")
            logger.warning("recovery replacement reached READY; parent_pid=%s replacement_pid=%s",
                           parent_pid, recovery.pid)
            return None
        remove_handoff_signal(self.handoff_dir, recovery_secret, "accepted")
        remove_handoff_signal(self.handoff_dir, recovery_secret, "ui_ready")
        if recovery.poll() is None:
            self._terminate_spawned_process(logger, recovery)
        self._set_lifecycle_status("set_error", "Echo replacement did not become ready", "RESTART_RECOVERY_FAILED")
        return "Restart failed: The replacement did not become ready; see lifecycle logs."
