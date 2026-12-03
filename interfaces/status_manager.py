"""Authoritative, thread-safe lifecycle and status state for Echo."""

import json
import os
import re
import threading
import time


class StatusManager:
    """Own lifecycle transitions and reject stale activity updates."""

    _instance = None
    _instance_lock = threading.Lock()
    DISPLAY_MAX_LENGTH = 80
    HEARTBEAT_STALE_SECONDS = 3.0

    _DISPLAY = {
        "STARTING": "Starting...",
        "INITIALIZING": "Initializing...",
        "LOADING_AI": "Loading AI...",
        "READY": "Ready",
        "THINKING": "Thinking...",
        "WORKING": "Working...",
        "WAITING_CONFIRMATION": "Needs your input",
        "RECOVERING": "Recovering...",
        "RESTARTING": "Restarting...",
        "STOPPING": "Stopping...",
        "STOPPED": "Stopped",
        "STATUS_UNAVAILABLE": "Status unavailable",
    }

    _PRESENCE = {
        "STARTING": "startup",
        "INITIALIZING": "startup",
        "LOADING_AI": "startup",
        "READY": "idle",
        "THINKING": "thinking",
        "WORKING": "working",
        "WAITING_CONFIRMATION": "waiting",
        "RECOVERING": "recovering",
        # The existing Windhawk progress parser maps attention to its error bar.
        "ERROR": "attention",
        "RESTARTING": "working",
        "STOPPING": "working",
        "STOPPED": "error",
        "STATUS_UNAVAILABLE": "error",
    }

    _TERMINAL = {"ERROR", "RESTARTING", "STOPPING", "STOPPED"}
    _OPERATIONAL = {
        "READY", "THINKING", "WORKING", "WAITING_CONFIRMATION", "RECOVERING"
    }
    _REQUESTABLE = {"READY", "THINKING", "WORKING", "WAITING_CONFIRMATION"}

    def __new__(cls):
        with cls._instance_lock:
            if cls._instance is None:
                cls._instance = super().__new__(cls)
                cls._instance._init_state()
        return cls._instance

    def _init_state(self):
        self._lock = threading.RLock()
        now = time.time()
        self._heartbeat_monotonic = time.monotonic()
        self._legacy_request = None
        self._requests = {}
        self._tasks = {}
        self._sequence = 0
        self._state = {
            "protocol": "1.0",
            "app_name": "Echo",
            "lifecycle_state": "STARTING",
            "presence_state": "startup",
            "task_active": False,
            "requires_confirmation": False,
            "can_cancel": False,
            "error": None,
            "error_code": None,
            "task_id": None,
            "safe_detail": None,
            "updated_at": now,
            "message": "Starting...",
            "process_id": os.getpid(),
            "status_version": 1,
            "heartbeat_at": now,
            "status_server_available": None,
        }

    def _commit_locked(self, lifecycle_state=None, *, message=None, error=None,
                       error_code=None, task_id=None, detail=None):
        if lifecycle_state:
            self._state["lifecycle_state"] = lifecycle_state
            self._state["presence_state"] = self._PRESENCE.get(lifecycle_state, "error")
        self._state["message"] = message or self._DISPLAY.get(
            self._state["lifecycle_state"], "Status unavailable"
        )
        self._state["error"] = error
        self._state["error_code"] = error_code
        self._state["task_id"] = task_id
        self._state["safe_detail"] = self._safe_display_text(detail, "") if detail else None
        self._state["requires_confirmation"] = self._state["lifecycle_state"] == "WAITING_CONFIRMATION"
        self._state["task_active"] = bool(self._tasks) or bool(self._requests)
        self._state["can_cancel"] = bool(self._tasks)
        self._state["updated_at"] = time.time()
        self._state["status_version"] += 1

    def _set_lifecycle(self, state, message=None, error=None, error_code=None):
        with self._lock:
            if self._state["lifecycle_state"] == "STOPPED":
                return False
            if self._state["lifecycle_state"] in self._TERMINAL and state not in ("STOPPING", "STOPPED"):
                return False
            self._commit_locked(state, message=message, error=error, error_code=error_code)
            return True

    def mark_initializing(self):
        current = self.snapshot()["lifecycle_state"]
        if current != "STARTING":
            return False
        return self._set_lifecycle("INITIALIZING")

    def mark_loading_ai(self):
        current = self.snapshot()["lifecycle_state"]
        if current not in ("STARTING", "INITIALIZING"):
            return False
        return self._set_lifecycle("LOADING_AI")

    def mark_ready(self, *, qt_event_loop_running, controller_initialized,
                   core_components_ready, action_gateway_available,
                   router_available, offline_supported=True,
                   internet_available=None):
        """Publish READY only when the actual local request path can accept work.

        Internet availability is intentionally optional: offline operation is a
        supported ready state. ``qt_event_loop_running`` is set only by a Qt
        timer callback dispatched after QApplication.exec() begins.
        """
        prerequisites = (
            qt_event_loop_running,
            controller_initialized,
            core_components_ready,
            action_gateway_available,
            router_available,
            offline_supported,
        )
        if not all(prerequisites):
            return False
        with self._lock:
            if self._state["lifecycle_state"] in self._TERMINAL:
                return False
            self._requests.clear()
            self._tasks.clear()
            self._commit_locked("READY")
            self._heartbeat_monotonic = time.monotonic()
            self._state["heartbeat_at"] = time.time()
            return True

    def set_error(self, safe_message="Startup failed", error_code="STARTUP_FAILED"):
        safe_message = self._safe_display_text(safe_message, "Status unavailable")
        if not safe_message:
            safe_message = "Status unavailable"
        with self._lock:
            if self._state["lifecycle_state"] in ("STOPPING", "STOPPED"):
                return False
            self._commit_locked(
                "ERROR", message=f"Error: {safe_message}", error=safe_message,
                error_code=error_code,
            )
            return True

    def set_recovering(self, detail=None):
        with self._lock:
            if self._state["lifecycle_state"] in ("RESTARTING", "STOPPING", "STOPPED"):
                return False
            self._commit_locked("RECOVERING", detail=detail)
            return True

    def set_restarting(self):
        with self._lock:
            if self._state["lifecycle_state"] in ("STOPPING", "STOPPED"):
                return False
            self._commit_locked("RESTARTING")
            return True

    def set_stopping(self):
        with self._lock:
            if self._state["lifecycle_state"] == "STOPPED":
                return False
            if self._state["lifecycle_state"] == "RESTARTING":
                return True
            self._commit_locked("STOPPING")
            return True

    def set_stopped(self):
        return self._set_lifecycle("STOPPED")

    def set_status_server_available(self, available):
        with self._lock:
            self._state["status_server_available"] = bool(available)
            self._state["updated_at"] = time.time()
            self._state["status_version"] += 1

    def heartbeat(self):
        with self._lock:
            self._heartbeat_monotonic = time.monotonic()
            self._state["heartbeat_at"] = time.time()

    def begin_request(self, request_id):
        key = str(request_id)
        with self._lock:
            if self._state["lifecycle_state"] not in self._REQUESTABLE:
                return False
            for task_key in tuple(self._tasks):
                if task_key.startswith("confirmation:"):
                    self._tasks.pop(task_key, None)
            self._sequence += 1
            self._requests[key] = {"sequence": self._sequence, "message": None}
            self._derive_activity_locked()
            return True

    def set_confirmation_pending(self, owner_id, detail=None):
        """Represent a foreground tool confirmation without inventing a task."""
        key = f"confirmation:{owner_id}"
        with self._lock:
            if self._state["lifecycle_state"] not in self._OPERATIONAL:
                return False
            self._sequence += 1
            self._tasks[key] = {
                "sequence": self._sequence,
                "waiting": True,
                "detail": detail,
            }
            self._derive_activity_locked()
            return True

    def publish_request_status(self, request_id, message, phase="WORKING"):
        key = str(request_id)
        phase = phase if phase in ("THINKING", "WORKING") else "WORKING"
        with self._lock:
            if key not in self._requests or self._state["lifecycle_state"] in self._TERMINAL | {"RECOVERING"}:
                return False
            self._requests[key]["message"] = self._safe_route_detail(message)
            self._requests[key]["phase"] = phase
            self._derive_activity_locked()
            return True

    def finish_request(self, request_id):
        with self._lock:
            if self._requests.pop(str(request_id), None) is None:
                return False
            if self._state["lifecycle_state"] not in self._TERMINAL:
                self._derive_activity_locked()
            return True

    def publish_task_event(self, task_id, event, detail=None, error=None):
        task_id = str(task_id or "")
        if not task_id:
            return False
        terminal = event in ("task_completed", "task_failed", "task_cancelled")
        with self._lock:
            if self._state["lifecycle_state"] not in self._OPERATIONAL:
                return False
            if event == "task_started":
                self._sequence += 1
                self._tasks[task_id] = {
                    "sequence": self._sequence, "waiting": False,
                    "recovering": False, "detail": None,
                }
            elif task_id not in self._tasks:
                # Late progress/terminal callbacks from a task that is no
                # longer owned by this manager cannot affect current status.
                return False
            elif terminal:
                self._tasks.pop(task_id, None)
            elif event == "task_waiting_confirmation":
                self._tasks[task_id]["waiting"] = True
                self._tasks[task_id]["detail"] = None
            elif event == "task_recovery":
                self._tasks[task_id]["waiting"] = False
                self._tasks[task_id]["recovering"] = True
                self._tasks[task_id]["detail"] = None
            elif event in ("task_confirmation_received", "action_started", "task_resumed"):
                self._tasks[task_id]["waiting"] = False
                self._tasks[task_id]["recovering"] = False
                self._tasks[task_id]["detail"] = None
            else:
                return False
            self._derive_activity_locked(task_error=error if event == "task_failed" else None)
            return True

    def _derive_activity_locked(self, task_error=None):
        if self._state["lifecycle_state"] in self._TERMINAL:
            return
        waiting = [(key, value) for key, value in self._tasks.items() if value.get("waiting")]
        if waiting:
            task_id, task = max(waiting, key=lambda item: item[1]["sequence"])
            state = "WAITING_CONFIRMATION"
            detail = task.get("detail")
        elif any(task.get("recovering") for task in self._tasks.values()):
            task_id, task = max(
                ((key, value) for key, value in self._tasks.items() if value.get("recovering")),
                key=lambda item: item[1]["sequence"],
            )
            state = "RECOVERING"
            detail = task.get("detail")
        elif self._tasks:
            task_id, task = max(self._tasks.items(), key=lambda item: item[1]["sequence"])
            state = "WORKING"
            detail = task.get("detail")
        elif self._requests:
            request_id, request = max(self._requests.items(), key=lambda item: item[1]["sequence"])
            task_id = None
            state = request.get("phase", "THINKING")
            detail = request.get("message")
        else:
            task_id, state, detail = None, "READY", None
        self._commit_locked(state, task_id=task_id, detail=detail)
        if task_error and state == "READY":
            # A task failure is task-level attention, never application ERROR.
            self._state["safe_detail"] = self._safe_display_text(task_error, "Task failed")

    def update_status(self, **kwargs):
        """Compatibility adapter; it cannot publish READY before readiness."""
        presence = str(kwargs.get("presence_state", "")).lower()
        message = kwargs.get("message")
        if presence in ("error", "attention"):
            return self.set_error(kwargs.get("error") or message or "Status unavailable", "COMPONENT_ERROR")
        if presence == "recovering":
            return self.set_recovering(message)
        with self._lock:
            lifecycle = self._state["lifecycle_state"]
            if lifecycle not in self._OPERATIONAL:
                return False
            if presence in ("idle", "listening"):
                if self._requests or self._tasks or lifecycle == "WAITING_CONFIRMATION":
                    return False
                self._commit_locked("READY", message=self._safe_display_text(message, "Ready"))
                return True
            if presence == "waiting" or kwargs.get("requires_confirmation"):
                self._commit_locked("WAITING_CONFIRMATION", task_id=kwargs.get("task_id"), detail=message)
                return True
            if presence in ("thinking", "working", "completed", "paused"):
                if lifecycle == "WAITING_CONFIRMATION" and not kwargs.get("requires_confirmation", False):
                    return False
                state = "THINKING" if presence == "thinking" else "WORKING"
                self._commit_locked(state, message=message, detail=message,
                                    task_id=kwargs.get("task_id"))
                return True
            return False

    def _snapshot_locked(self):
        snapshot = self._state.copy()
        lifecycle = snapshot["lifecycle_state"]
        if lifecycle in self._OPERATIONAL and (
            time.monotonic() - self._heartbeat_monotonic > self.HEARTBEAT_STALE_SECONDS
        ):
            snapshot["lifecycle_state"] = "STATUS_UNAVAILABLE"
            snapshot["presence_state"] = "error"
            snapshot["message"] = "Status unavailable"
            snapshot["error"] = None
            snapshot["error_code"] = "GUI_HEARTBEAT_STALE"
        return snapshot

    def snapshot(self):
        with self._lock:
            return self._snapshot_locked()

    def get_status_json(self) -> str:
        try:
            return json.dumps(self.snapshot())
        except Exception:
            return json.dumps({
                "protocol": "1.0", "app_name": "Echo",
                "lifecycle_state": "STATUS_UNAVAILABLE",
                "presence_state": "error", "task_active": False,
                "requires_confirmation": False, "can_cancel": False,
                "error": None, "error_code": "STATUS_SERIALIZATION_FAILED",
                "updated_at": time.time(), "message": "Status unavailable",
                "process_id": os.getpid(), "status_version": 0,
            })

    def get_display_message(self) -> str:
        state = self.snapshot()
        lifecycle = state.get("lifecycle_state", "STATUS_UNAVAILABLE")
        if lifecycle == "ERROR":
            safe_error = self._safe_display_text(state.get("error"), "Status unavailable")
            message = f"Error: {safe_error}"
        elif lifecycle in ("THINKING", "WORKING") and state.get("safe_detail"):
            message = state["safe_detail"]
        else:
            message = self._DISPLAY.get(lifecycle, "Status unavailable")
        display = f"Echo • {message}"
        if len(display) > self.DISPLAY_MAX_LENGTH:
            display = display[:self.DISPLAY_MAX_LENGTH - 1].rstrip() + "…"
        return display

    @staticmethod
    def _safe_route_detail(value):
        """Allow only known short provider labels from the router status channel."""
        if not isinstance(value, str):
            return None
        message = " ".join(value.split())
        if len(message) > 56:
            return None
        if not re.fullmatch(r"(?i)(?:Offline • )?(?:Local • [A-Za-z0-9._ -]+|Online • [A-Za-z0-9._ -]+|Internet required|Local model unavailable)", message):
            return None
        return message

    @staticmethod
    def _safe_display_text(value, fallback: str) -> str:
        if isinstance(value, dict):
            value = value.get("display_message") or value.get("message") or value.get("status_text")
        if not isinstance(value, str):
            return fallback
        message = " ".join(value.split())
        if not message or re.search(r"(?i)traceback \(most recent call last\)|\bFile \"[^\"]+\", line \d+", message):
            return fallback
        if message.startswith(("{", "[")):
            try:
                value = json.loads(message)
            except (TypeError, ValueError):
                return fallback
            if isinstance(value, dict):
                message = value.get("display_message") or value.get("message") or value.get("status_text") or ""
            elif isinstance(value, str):
                message = value
            else:
                return fallback
            message = " ".join(str(message).split())
        if re.search(r"(?i)traceback \(most recent call last\)|\bFile \"[^\"]+\", line \d+", message):
            return fallback
        message = re.sub(r"(?i)\b(api[_-]?key|token|secret|password)\b\s*[:=]\s*\S+", r"\1=[redacted]", message)
        if any(marker in message.casefold() for marker in ('"protocol"', "<html", "<!doctype")):
            return fallback
        return message.encode("utf-8", errors="replace").decode("utf-8")


status_manager = StatusManager()
