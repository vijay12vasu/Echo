"""
interfaces/qt_app.py

Main entry point for the PySide6 UI layer.
Orchestrates the QSystemTrayIcon, Hotkeys, Dock, and Chat.
Wires up the Python Brain.
"""
import sys
import threading
import os
import re
import time
import faulthandler
from datetime import datetime
from enum import Enum
from PySide6.QtWidgets import QApplication, QSystemTrayIcon, QMenu
from PySide6.QtGui import QIcon, QAction, QPixmap, QPainter, QColor, QFont
from PySide6.QtCore import QObject, Signal, Slot, Qt, QTimer, QRect, QThread

from interfaces.qt_chat import ChatWindow, TempChatWindow, CHAT_WIDTH
from interfaces.hotkeys import GlobalHotkey, HOTKEY_LABEL, configure_hotkey_logger
from brain.brain import Brain
from brain.ai.router import (
    parse_popout_box_request,
    parse_casual_box_request,
    parse_temp_box_leader_command,
    parse_memory_viewer_command,
)
from brain.presence.engine import PresenceEngine
from brain.presence.event_bus import PresenceEvent
from brain.presence.proactive_policy import EventType
from brain.presence.system_monitor import ProactiveSystemMonitor
from execution.scheduler import scheduler, Priority
from interfaces.status_manager import status_manager
from interfaces.status_server import StatusServer
from interfaces.taskbar_bridge import get_taskbar_bridge
from interfaces.qt_self_state import SelfStateWindow
from config.constants import LOGS_DIR


def _startup_log(message):
    timestamp = datetime.now().isoformat(timespec="milliseconds")
    print(f"[Echo startup] at={timestamp} pid={os.getpid()} {message}", flush=True)

class HotkeyBridge(QObject):
    """Bridges global hotkeys (background thread) to Qt Main Thread."""
    toggle_chat = Signal()

def get_tray_icon():
    import os
    if os.path.exists("assets/icon.png"):
        return QIcon.fromTheme("system-run", QIcon("assets/icon.png"))
    
    # Fallback generated icon if missing
    pixmap = QPixmap(64, 64)
    pixmap.fill(Qt.transparent)
    painter = QPainter(pixmap)
    painter.setRenderHint(QPainter.Antialiasing)

    # Draw background circle
    painter.setBrush(QColor("#7b5cff"))
    painter.setPen(Qt.NoPen)
    painter.drawEllipse(4, 4, 56, 56)

    # Draw 'E' in the center
    painter.setPen(QColor(255, 255, 255))
    font = QFont("Segoe UI", 32, QFont.Bold)
    painter.setFont(font)
    painter.drawText(QRect(4, 4, 56, 56), Qt.AlignCenter, "E")

    painter.end()
    return QIcon(pixmap)

class BrainBridge(QObject):
    """Bridges background thread events from Brain to the Qt Main Thread."""
    status_signal = Signal(object)
    progress_signal = Signal(dict)
    presence_signal = Signal(str, dict)
    response_signal = Signal(str, int)
    chunk_signal = Signal(str, int)
    reset_stream_signal = Signal(int)
    self_state_signal = Signal(dict)
    proactive_signal = Signal(object, str)
    proactive_chat_signal = Signal(object, str)
    toast_activation_signal = Signal(dict)
    popout_signal = Signal(dict)
    temp_chunk_signal = Signal(str, str, int)
    temp_reset_stream_signal = Signal(str, int)
    temp_response_signal = Signal(str, str, int)
    temp_status_signal = Signal(str, str, int)
    pilot_status_signal = Signal(str)
    pilot_cursor_signal = Signal(int, int)
    pilot_hide_signal = Signal()
    pilot_finished_signal = Signal(str)
    pilot_checkpoint_signal = Signal(str)
    capture_hide_signal = Signal(object)
    capture_restore_signal = Signal(object)

    def __init__(self, chat):
        super().__init__()
        self.chat = chat
        self._status_context = threading.local()
        self._retained_status_lock = threading.Lock()
        self._retained_status_generation = None
        self._terminal_task_ids = set()
        self._terminal_task_lock = threading.Lock()
        
        # These signals are emitted by scheduler/provider workers. Keep UI
        # work on the Qt thread instead of running slots in an emitter thread.
        self.status_signal.connect(self._on_status, Qt.QueuedConnection)
        self.progress_signal.connect(self._on_progress, Qt.QueuedConnection)
        self.proactive_signal.connect(self._on_proactive_message, Qt.QueuedConnection)
        self.proactive_chat_signal.connect(self._on_proactive_chat_message, Qt.QueuedConnection)
        self.toast_activation_signal.connect(self._on_toast_activation, Qt.QueuedConnection)
        self.popout_signal.connect(self._on_popout_requested, Qt.QueuedConnection)
        self.temp_chunk_signal.connect(self._on_temp_chunk, Qt.QueuedConnection)
        self.temp_reset_stream_signal.connect(self._on_temp_reset_stream, Qt.QueuedConnection)
        self.temp_response_signal.connect(self._on_temp_response, Qt.QueuedConnection)
        self.temp_status_signal.connect(self._on_temp_status, Qt.QueuedConnection)
        self.pilot_status_signal.connect(self._on_pilot_status, Qt.QueuedConnection)
        self.pilot_cursor_signal.connect(self._on_pilot_cursor, Qt.QueuedConnection)
        self.pilot_hide_signal.connect(self._on_pilot_hide, Qt.QueuedConnection)
        self.pilot_finished_signal.connect(self._on_pilot_finished, Qt.QueuedConnection)
        self.pilot_checkpoint_signal.connect(self._on_pilot_checkpoint, Qt.QueuedConnection)
        self.capture_hide_signal.connect(self._on_capture_hide, Qt.QueuedConnection)
        self.capture_restore_signal.connect(self._on_capture_restore, Qt.QueuedConnection)
        # Explicit QueuedConnection: emitters are background threads
        self.response_signal.connect(self.chat.receive_response, Qt.QueuedConnection)
        if callable(getattr(self.chat, "receive_chunk", None)):
            self.chunk_signal.connect(self.chat.receive_chunk, Qt.QueuedConnection)
        if callable(getattr(self.chat, "reset_stream", None)):
            self.reset_stream_signal.connect(self.chat.reset_stream, Qt.QueuedConnection)

        # Self-State UI hook
        if hasattr(self, 'self_state_window'):
            self.self_state_signal.connect(self.self_state_window.update_state, Qt.QueuedConnection)

    @Slot(object)
    def _on_status(self, data):
        generation = data.get("generation") if isinstance(data, dict) else None
        if generation is not None and generation != self.chat._conversation_gen:
            return

        # Extract human readable string if it's a dictionary
        if isinstance(data, dict):
            text = data.get("text") or data.get("message") or data.get("summary") or "Working..."
        elif hasattr(data, "to_dict"):
            text = data.to_dict().get("message", "Working...")
        else:
            text = str(data)

        if isinstance(data, dict) and data.get("retain") and generation is not None:
            with self._retained_status_lock:
                self._retained_status_generation = generation

        self.chat.set_status(text)
        if generation is not None:
            status_manager.publish_request_status(generation, text, phase="WORKING")

    def set_request_generation(self, generation):
        """Bind provider status emitted by this worker to its submitted request."""
        self._status_context.generation = generation

    def clear_request_generation(self):
        self._status_context.generation = None

    def publish_status(self, text):
        """Queue foreground worker status to Qt; ignore detached background threads."""
        generation = getattr(self._status_context, "generation", None)
        if generation is None:
            return
        with self._retained_status_lock:
            self._retained_status_generation = generation
        self.status_signal.emit({"text": str(text), "generation": generation, "retain": True})

    def publish_progress(self, event_data):
        """Record task ownership thread-safely, then queue all widget work."""
        if isinstance(event_data, dict):
            event = event_data.get("event", "")
            task_id = event_data.get("task_id") or event_data.get("run_id")
            steps = event_data.get("steps") or []
            active = next((step for step in steps if step.get("status") == "active"), None)
            detail = (
                active.get("text") or active.get("description")
                if active else event_data.get("task") or event_data.get("status")
            )
            status_manager.publish_task_event(
                task_id,
                event,
                detail=detail,
                error=event_data.get("error"),
            )
        self.progress_signal.emit(event_data)

    def clear_retained_status(self):
        with self._retained_status_lock:
            self._retained_status_generation = None

    def has_retained_status(self, generation):
        with self._retained_status_lock:
            return self._retained_status_generation == generation

    @Slot(dict)
    def _on_progress(self, event_data):
        """Update in-app task status; PresenceEngine owns proactive announcements."""
        if not isinstance(event_data, dict):
            return

        event = event_data.get("event", "")
        task_id = str(event_data.get("task_id") or event_data.get("run_id") or "")
        terminal = event in ("task_completed", "task_failed", "task_cancelled")
        if terminal:
            with self._terminal_task_lock:
                if task_id and task_id in self._terminal_task_ids:
                    return
                if task_id:
                    self._terminal_task_ids.add(task_id)

        task = str(event_data.get("task") or "your task")
        status_text = "Working..."
        presence_state = "working"

        if event == "task_started":
            status_text = f"Working on: {task}"
        elif event == "task_confirmation_received":
            status_text = "Confirmation received"
        elif event == "action_started":
            steps = event_data.get("steps") or []
            active = next((step for step in steps if step.get("status") == "active"), None)
            if active:
                index = steps.index(active) + 1
                status_text = f"Step {index}/{len(steps)} — {active.get('text') or active.get('description') or 'Working'}"
        elif event == "task_waiting_confirmation":
            status_text = "Waiting for confirmation"
            presence_state = "waiting"
        elif event == "task_completed":
            status_text = "Ready"
            presence_state = "idle"
            summary_text = str(event_data.get("result_summary") or "").strip() or f"Completed: {task}"
            replaced = False
            if callable(getattr(self.chat, "replace_latest_working_bubble", None)):
                replaced = bool(self.chat.replace_latest_working_bubble(summary_text, append_if_missing=False))
            is_hidden = not bool(callable(getattr(self.chat, "isVisible", None)) and self.chat.isVisible())
            if is_hidden:
                notif_handler = getattr(self, "proactive_notify_handler", None)
                if callable(notif_handler):
                    notif_handler("Echo", summary_text, task_id=task_id or None, notification_type="task_completed")
        elif event == "task_failed":
            status_text = "Task failed"
            presence_state = "attention"
            raw_err = str(event_data.get("error") or event_data.get("result_summary") or "").strip()
            if not raw_err:
                for step in event_data.get("steps") or []:
                    st_text = str(step.get("text") or "")
                    if "(Failed:" in st_text:
                        raw_err = st_text.split("(Failed:", 1)[1].rstrip(") .").strip()
                        break
            clean_err = raw_err or "The background task did not complete."
            display_err = clean_err if clean_err.lower().startswith("task failed") else f"Task failed: {clean_err}"
            replaced = False
            if callable(getattr(self.chat, "replace_latest_working_bubble", None)):
                replaced = bool(self.chat.replace_latest_working_bubble(display_err, append_if_missing=False))
            is_hidden = not bool(callable(getattr(self.chat, "isVisible", None)) and self.chat.isVisible())
            if is_hidden or not replaced:
                notif_handler = getattr(self, "proactive_notify_handler", None)
                if callable(notif_handler):
                    notif_handler("Echo", display_err, task_id=task_id or None, notification_type="task_failed")
            failure_handler = getattr(self, "task_failure_handler", None)
            if callable(failure_handler):
                try:
                    failure_handler(task, clean_err, task_id)
                except Exception as exc:
                    print(f"[EchoUI] Task failure recording failed: {exc}")
        elif event == "task_cancelled":
            status_text = "Ready"
            presence_state = "idle"
            cancel_text = str(event_data.get("result_summary") or "").strip() or "Task cancelled."
            if callable(getattr(self.chat, "replace_latest_working_bubble", None)):
                self.chat.replace_latest_working_bubble(cancel_text, append_if_missing=False)
            is_hidden = not bool(callable(getattr(self.chat, "isVisible", None)) and self.chat.isVisible())
            if is_hidden:
                notif_handler = getattr(self, "proactive_notify_handler", None)
                if callable(notif_handler):
                    notif_handler("Echo", cancel_text, task_id=task_id or None, notification_type="task_cancelled")
        else:
            return

        self.chat.set_status(status_text)
    @Slot(object, str)
    def _on_proactive_message(self, event, message):
        """Route Echo-initiated SYSTEM EVENT strictly to Windows notifications (never ChatWindow)."""
        clean_msg = str(message or "").strip()
        if not clean_msg:
            return
        event_id = getattr(event, "event_id", None) if event is not None else None
        data = getattr(event, "data", None)
        task_id = data.get("task_id") or data.get("run_id") if isinstance(data, dict) else None
        notif_handler = getattr(self, "proactive_notify_handler", None)
        if callable(notif_handler):
            notif_handler("Echo", clean_msg, event_id=event_id, task_id=task_id)
            return
        from interfaces.notifications import notification_manager
        kwargs = {"is_focused": False}
        if event_id is not None:
            kwargs["event_id"] = event_id
        if task_id is not None:
            kwargs["task_id"] = task_id
        notification_manager.notify_task_update(clean_msg, **kwargs)

    @Slot(object, str)
    def _on_proactive_chat_message(self, event, message):
        """Display proactive speech as a normal Echo reply on the GUI thread."""
        controller = getattr(self, "proactive_chat_handler", None)
        if controller:
            controller(event, message)

    @Slot(dict)
    def _on_toast_activation(self, payload):
        """Pass toast activation to the controller through the queued Qt bridge."""
        controller = getattr(self, "toast_activation_handler", None)
        if controller:
            controller(payload)

    @Slot(dict)
    def _on_popout_requested(self, spec):
        handler = getattr(self, "popout_handler", None)
        if handler:
            handler(spec)

    @Slot(str, str, int)
    def _on_temp_chunk(self, window_id, chunk, generation):
        handler = getattr(self, "temp_chunk_handler", None)
        if handler:
            handler(window_id, chunk, generation)

    @Slot(str, int)
    def _on_temp_reset_stream(self, window_id, generation):
        handler = getattr(self, "temp_reset_stream_handler", None)
        if handler:
            handler(window_id, generation)

    @Slot(str, str, int)
    def _on_temp_response(self, window_id, response, generation):
        handler = getattr(self, "temp_response_handler", None)
        if handler:
            handler(window_id, response, generation)

    @Slot(str, str, int)
    def _on_temp_status(self, window_id, text, generation):
        handler = getattr(self, "temp_status_handler", None)
        if handler:
            handler(window_id, text, generation)

    @Slot(str)
    def _on_pilot_status(self, text):
        handler = getattr(self, "pilot_status_handler", None)
        if handler:
            handler(text)

    @Slot(int, int)
    def _on_pilot_cursor(self, x, y):
        handler = getattr(self, "pilot_cursor_handler", None)
        if handler:
            handler(x, y)

    @Slot()
    def _on_pilot_hide(self):
        handler = getattr(self, "pilot_hide_handler", None)
        if handler:
            handler()

    @Slot(str)
    def _on_pilot_finished(self, summary):
        handler = getattr(self, "pilot_finished_handler", None)
        if handler:
            handler(summary)

    @Slot(str)
    def _on_pilot_checkpoint(self, reason):
        handler = getattr(self, "pilot_checkpoint_handler", None)
        if handler:
            handler(reason)

    @Slot(object)
    def _on_capture_hide(self, payload):
        handler = getattr(self, "capture_hide_handler", None)
        evt = payload.get("event") if isinstance(payload, dict) else payload
        try:
            if handler:
                hidden = bool(handler())
                if isinstance(payload, dict):
                    payload["hidden"] = hidden
        finally:
            if isinstance(evt, threading.Event):
                evt.set()

    @Slot(object)
    def _on_capture_restore(self, payload):
        handler = getattr(self, "capture_restore_handler", None)
        try:
            if handler:
                handler()
        finally:
            if isinstance(payload, threading.Event):
                payload.set()


def _queue_chat_status_clear_if_current(bridge, chat, generation: int):
    """Clear the current request status through Qt instead of calling a QWidget from a worker."""
    retained = getattr(bridge, "has_retained_status", lambda _generation: False)(generation)
    if chat._conversation_gen == generation and not retained:
        bridge.status_signal.emit("")


def _request_windows_foreground(hwnd, win32gui_module=None, win32con_module=None):
    """Ask Windows to restore and foreground the existing Echo HWND."""
    try:
        if win32gui_module is None or win32con_module is None:
            import win32con as win32con_module
            import win32gui as win32gui_module
        win32gui_module.ShowWindow(hwnd, win32con_module.SW_RESTORE)
        win32gui_module.SetForegroundWindow(hwnd)
    except Exception as exc:
        # Qt's show/raise/activate request has already been issued. Windows
        # can deny native foreground changes under its focus-stealing policy.
        print(f"[EchoUI] Native foreground request failed: {type(exc).__name__}")


def _restore_and_activate_window(window, foreground_request=None):
    """Restore and activate an existing Qt window without constructing another."""
    if window.isMinimized():
        window.showNormal()
    elif not window.isVisible():
        window.show()
    window.raise_()
    window.activateWindow()
    try:
        hwnd = int(window.winId())
    except Exception:
        hwnd = None
    if hwnd is not None and foreground_request:
        foreground_request(hwnd)
    return hwnd


def _restart_parent_has_exited(parent_pid):
    """Check the authenticated parent PID without opening it for modification."""
    try:
        parent_pid = int(parent_pid)
        if parent_pid <= 0:
            return False
        if sys.platform == "win32":
            import ctypes
            from ctypes import wintypes

            kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
            kernel32.OpenProcess.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
            kernel32.OpenProcess.restype = wintypes.HANDLE
            kernel32.WaitForSingleObject.argtypes = [wintypes.HANDLE, wintypes.DWORD]
            kernel32.WaitForSingleObject.restype = wintypes.DWORD
            kernel32.CloseHandle.argtypes = [wintypes.HANDLE]
            kernel32.CloseHandle.restype = wintypes.BOOL

            handle = kernel32.OpenProcess(0x00100000, False, parent_pid)  # SYNCHRONIZE only
            if not handle:
                return ctypes.get_last_error() == 87  # ERROR_INVALID_PARAMETER: PID no longer exists
            try:
                return kernel32.WaitForSingleObject(handle, 0) == 0  # WAIT_OBJECT_0
            finally:
                kernel32.CloseHandle(handle)

        try:
            os.kill(parent_pid, 0)
        except ProcessLookupError:
            return True
        except PermissionError:
            return False
        return False
    except Exception:
        return False

class ChatState(Enum):
    HIDDEN = "hidden"
    SHOWING = "showing"
    VISIBLE = "visible"
    HIDING = "hiding"

class EchoUIController(QObject):
    """The central command gate for all UI operations. Single instance."""
    PROACTIVE_AVAILABLE_IDLE_SECONDS = 120.0

    def __init__(self):
        app = QApplication.instance()
        if not app:
            app = QApplication(sys.argv)
            print("[Echo startup] QApplication created", flush=True)
        super().__init__(app)
        self.app = app
        self.app.setQuitOnLastWindowClosed(False) # Keep running in tray
        
        # Watchdog — heartbeat timer starts immediately but
        # background watchdog thread is deferred to run() to avoid
        # false-positive stall detection during Brain initialization.
        self.last_gui_heartbeat = time.time()
        self.heartbeat_timer = QTimer()
        self.heartbeat_timer.timeout.connect(self._heartbeat)
        self.heartbeat_timer.start(200)
        self._watchdog_started = False
        
        self.chat_state = ChatState.HIDDEN
        # Presence synchronization runs during construction, before the chat
        # signals are connected below. Initialize its state before that callback.
        self._typing = False

        # Taskbar Status Server
        self.status_server = StatusServer()
        self.status_server.start()
        status_manager.set_status_server_available(self.status_server.started)
        status_manager.mark_initializing()
        
        # Native Windows Taskbar progress bridge (ITaskbarList3 COM)
        self.taskbar_bridge = get_taskbar_bridge()
        
        # Initialize Brain
        status_manager.mark_loading_ai()
        self.presence = PresenceEngine()
        self.brain = Brain(presence_engine=self.presence)
        self.presence.set_event_memory(self.brain.memory.events)
        self.presence.intention_memory = getattr(self.brain.memory, "intentions", None)
        self.proactive_system_monitor = ProactiveSystemMonitor(self.presence.bus)
        self._ready_event_emitted = False
        self._restart_completion_notified = False
        self._restart_exit_timer = None
        
        # UI Windows
        self.chat = ChatWindow(self.brain)
        self.temp_windows = []
        self._next_box_number = 1
        self.memory_viewer = None
        self.self_state_window = SelfStateWindow()
        
        # Setup Bridge
        self.bridge = BrainBridge(self.chat)
        self.bridge.self_state_window = self.self_state_window
        self.bridge.self_state_signal.connect(self.self_state_window.update_state, Qt.QueuedConnection)
        self.bridge.toast_activation_handler = self._on_toast_activation
        self.bridge.proactive_chat_handler = self._on_proactive_chat_message
        self.bridge.proactive_notify_handler = self.notify_proactive
        self.bridge.task_failure_handler = self._on_task_failure
        self.bridge.popout_handler = self.open_temp_chatbox
        self.bridge.temp_chunk_handler = self._deliver_temp_chunk
        self.bridge.temp_reset_stream_handler = self._deliver_temp_reset_stream
        self.bridge.temp_response_handler = self._deliver_temp_response
        self.bridge.temp_status_handler = self._deliver_temp_status
        self.pilot_pill = None
        self.pilot_cursor_marker = None
        self.bridge.pilot_status_handler = self._show_pilot_status_overlay
        self.bridge.pilot_cursor_handler = self._show_pilot_cursor_overlay
        self.bridge.pilot_hide_handler = self._hide_pilot_overlays
        self.bridge.pilot_finished_handler = self._on_pilot_finished_notice
        self.bridge.pilot_checkpoint_handler = self._on_pilot_checkpoint_notice
        self._capture_hidden_windows = []
        self.bridge.capture_hide_handler = self._hide_echo_for_capture_gui
        self.bridge.capture_restore_handler = self._restore_echo_after_capture_gui
        try:
            from execution.screen_vision import set_screen_capture_visibility_hooks
            set_screen_capture_visibility_hooks(
                on_hide=self._request_capture_hide_from_worker,
                on_restore=self._request_capture_restore_from_worker,
            )
        except Exception as exc:
            print(f"[EchoUI] Screen capture visibility hooks unavailable: {type(exc).__name__}")
        try:
            from execution.pilot_mode import set_pilot_ai_router, set_pilot_ui_callbacks
            set_pilot_ai_router(self.brain.ai)
            set_pilot_ui_callbacks(
                on_status=self.bridge.pilot_status_signal.emit,
                on_cursor=self.bridge.pilot_cursor_signal.emit,
                on_hide=self.bridge.pilot_hide_signal.emit,
                on_finished=self.bridge.pilot_finished_signal.emit,
                on_abort=self.bridge.pilot_hide_signal.emit,
                on_checkpoint=self.bridge.pilot_checkpoint_signal.emit,
            )
        except Exception as exc:
            print(f"[EchoUI] Pilot overlay integration unavailable: {type(exc).__name__}")
        
        # Connect Brain callbacks to Qt Signals
        self.brain.ai.on_status = self.bridge.publish_status
        self.brain.ai.on_progress = self.bridge.publish_progress
        self.presence.on_surface_update = self.bridge.presence_signal.emit
        self.presence.on_chat_message = self.bridge.proactive_chat_signal.emit
        from interfaces.notifications import notification_manager
        notification_manager.set_activation_handler(self.bridge.toast_activation_signal.emit)
        self.presence.on_toast = self._show_presence_toast

        try:
            from execution.reminders import reminder_manager
            reminder_manager.notify = self._publish_reminder_event
        except Exception as exc:
            print(f"[EchoUI] Reminder event integration unavailable: {type(exc).__name__}")
        
        if hasattr(self.brain, 'self_model'):
            self.brain.self_model.on_state_changed = self.bridge.self_state_signal.emit
            # Seed initial state
            self.self_state_window.update_state(self.brain.self_model.get_snapshot())

        # Connect to sync taskbar status
        self.bridge.presence_signal.connect(self._sync_taskbar_status, Qt.QueuedConnection)
        self.app.applicationStateChanged.connect(self._sync_presence_focus)
        self._sync_presence_focus()
        
        # Connect UI Signals to Brain
        self.chat.message_sent.connect(self.handle_user_message)
        self.chat.close_requested.connect(self.request_chat_hide)
        self.chat.user_typing.connect(self._on_user_typing)
        self.activity_timer = QTimer(self)
        self.activity_timer.timeout.connect(self._refresh_user_interaction_state)
        self.activity_timer.start(15000)
        self._refresh_user_interaction_state()

        
        # Setup Tray
        self.setup_tray()
        
        # The native listener emits only this Qt signal. The explicit queued
        # connection keeps chat window work on the GUI thread.
        self.hotkey_bridge = HotkeyBridge()
        self.hotkey_logger = configure_hotkey_logger(LOGS_DIR)
        self.hotkey_bridge.toggle_chat.connect(self._on_global_hotkey, Qt.QueuedConnection)
        self.hotkey_manager = GlobalHotkey(
            self.hotkey_bridge.toggle_chat.emit,
            logger=self.hotkey_logger,
        )
        self.hotkey_manager.start()
        self._shutdown_started = False
        # Restart shutdown calls QApplication.quit from a worker-thread
        # request. Run the same bounded cleanup path as the tray Quit action
        # so ports, hotkey registration, and background services are released.
        self.app.aboutToQuit.connect(self.quit)
        self._controller_initialized = True

    @Slot(str, dict)
    def _sync_taskbar_status(self, state: str, data: dict):
        """Update native progress only; lifecycle status has one authority."""
        progress = data.get("progress") if data else None
        self.taskbar_bridge.set_state(state, progress=progress)


            
    def _heartbeat(self):
        self.last_gui_heartbeat = time.time()
        status_manager.heartbeat()
        
    def _watchdog_loop(self):
        while True:
            time.sleep(1.0)
            if time.time() - self.last_gui_heartbeat > 2.0:
                print("GUI_THREAD_STALL DETECTED! Dumping tracebacks...", file=sys.stderr)
                faulthandler.dump_traceback(file=sys.stderr)
                print(f"Current Chat State: {self.chat_state}", file=sys.stderr)
                
    def request_chat_show(self):
        if self.chat_state in [ChatState.SHOWING, ChatState.VISIBLE]:
            return
        self.chat_state = ChatState.SHOWING
        self.chat.show()
        self.chat_state = ChatState.VISIBLE
        self._sync_presence_focus()
        
        # Acquire HWND for taskbar progress bridge after window is shown
        if not self.taskbar_bridge.is_available:
            try:
                hwnd = self.chat.winId()
                self.taskbar_bridge.set_hwnd(hwnd)
            except Exception as e:
                print(f"[EchoUI] Failed to acquire HWND for taskbar bridge: {e}")

    @staticmethod
    def _notification_event_type(event):
        from brain.presence.proactive_policy import effective_event_type
        return effective_event_type(event)

    def notify_proactive(
        self,
        title: str,
        message: str,
        *,
        event_id=None,
        task_id=None,
        notification_type=None,
    ) -> bool:
        """Send all Echo-initiated / unsolicited messages strictly via Windows notifications.

        NEVER appends a bubble to ChatWindow, NEVER saves to ui_state.json,
        and NEVER force-shows or steals focus with ChatWindow.
        """
        clean_title = str(title or "Echo").strip()[:80] or "Echo"
        clean_msg = str(message or "").strip()
        if not clean_msg:
            return False

        # Briefly deduplicate identical task notifications emitted by both bridge & presence bus.
        if task_id and notification_type:
            now_mono = time.monotonic()
            recent = getattr(self, "_recent_task_notifs", None)
            if not isinstance(recent, dict):
                recent = {}
                self._recent_task_notifs = recent
            dedup_key = (str(task_id), str(notification_type))
            prev_ts = recent.get(dedup_key)
            if prev_ts is not None and (now_mono - prev_ts) < 5.0:
                return False
            recent[dedup_key] = now_mono

        notified = False
        try:
            from interfaces.notifications import notification_manager
            kwargs = {"is_focused": False}
            if event_id is not None:
                kwargs["event_id"] = event_id
            if task_id is not None:
                kwargs["task_id"] = task_id
            if notification_type is not None:
                kwargs["notification_type"] = notification_type
            if clean_title != "Echo":
                kwargs["title"] = clean_title
            res = notification_manager.notify_task_update(clean_msg, **kwargs)
            notified = True if res is None else bool(res)
        except Exception as exc:
            _startup_log(f"proactive toast failed error={type(exc).__name__}")

        if not notified:
            tray = getattr(self, "tray", None)
            show_msg = getattr(tray, "showMessage", None) if tray is not None else None
            if callable(show_msg):
                try:
                    show_msg(clean_title, clean_msg, QSystemTrayIcon.MessageIcon.Information, 5000)
                    notified = True
                except Exception:
                    pass
        return notified

    def _show_presence_toast(self, event):
        data = event.data if isinstance(event.data, dict) else {}
        self.notify_proactive(
            "Echo",
            event.message or "Echo has an update.",
            event_id=event.event_id,
            task_id=data.get("task_id") or data.get("run_id"),
            notification_type=self._notification_event_type(event),
        )

    def _ensure_pilot_overlays(self):
        if self.pilot_pill is None or self.pilot_cursor_marker is None:
            from interfaces.qt_pilot_overlay import PilotCursorMarker, PilotStatusPill
            if self.pilot_pill is None:
                self.pilot_pill = PilotStatusPill(
                    stop_callback=self._stop_pilot_from_pill,
                    pause_callback=self._toggle_pilot_pause,
                )
            if self.pilot_cursor_marker is None:
                self.pilot_cursor_marker = PilotCursorMarker()

    def _toggle_pilot_pause(self):
        try:
            from execution.pilot_mode import toggle_pause_active_pilot
            return toggle_pause_active_pilot()
        except Exception:
            return False

    def _stop_pilot_from_pill(self):
        self._hide_pilot_overlays()
        try:
            from execution.pilot_mode import stop_active_pilot
            stop_active_pilot("Stopped via Pilot End button.")
        except Exception:
            pass

    def _request_capture_hide_from_worker(self) -> bool:
        if threading.current_thread() is threading.main_thread():
            return self._hide_echo_for_capture_gui()
        evt = threading.Event()
        box = {"event": evt, "hidden": False}
        self.bridge.capture_hide_signal.emit(box)
        evt.wait(timeout=0.5)
        return bool(box["hidden"])

    def _request_capture_restore_from_worker(self) -> None:
        if threading.current_thread() is threading.main_thread():
            self._restore_echo_after_capture_gui()
            return
        evt = threading.Event()
        self.bridge.capture_restore_signal.emit(evt)
        evt.wait(timeout=0.5)

    def _hide_echo_for_capture_gui(self) -> bool:
        hidden = []
        candidates = [getattr(self, "chat", None)] + list(getattr(self, "temp_windows", []) or []) + [getattr(self, "pilot_pill", None)]
        for win in candidates:
            if win is not None and win.isVisible():
                win.setWindowOpacity(0.0)
                win.hide()
                hidden.append(win)
        self._capture_hidden_windows = hidden
        if hidden:
            QApplication.processEvents()
        return bool(hidden)

    def _restore_echo_after_capture_gui(self) -> None:
        for win in list(getattr(self, "_capture_hidden_windows", []) or []):
            try:
                win.setWindowOpacity(1.0)
                win.show()
            except Exception:
                pass
        self._capture_hidden_windows = []
        QApplication.processEvents()

    def _show_pilot_status_overlay(self, text: str):
        if not text:
            self._hide_pilot_overlays()
            return
        self._ensure_pilot_overlays()
        self.pilot_pill.show_status(text)
        if str(text).lower().startswith(("checkpoint", "paused")):
            chat = getattr(self, "chat", None)
            if chat is not None:
                chat.set_status("")

    def _show_pilot_cursor_overlay(self, x: int, y: int):
        self._ensure_pilot_overlays()
        self.pilot_cursor_marker.show_at(x, y)

    def _hide_pilot_overlays(self):
        if self.pilot_pill is not None:
            self.pilot_pill.hide()
        if self.pilot_cursor_marker is not None:
            self.pilot_cursor_marker.hide()

    def _on_pilot_finished_notice(self, summary: str):
        clean_msg = str(summary or "").strip()
        if not clean_msg:
            return
        chat = getattr(self, "chat", None)
        if chat is not None:
            chat.set_status("")
        if chat is None or not chat.isVisible():
            self.notify_proactive("Echo", clean_msg, notification_type="pilot_completed")

    def _on_pilot_checkpoint_notice(self, reason: str):
        clean_reason = str(reason or "Verification needed.").strip()
        chat = getattr(self, "chat", None)
        if chat is not None:
            chat.set_status("")
        if chat is None or not chat.isVisible():
            self.notify_proactive(
                "Echo Co-Pilot Checkpoint",
                f"{clean_reason} Complete verification, then click Resume.",
                notification_type="pilot_checkpoint",
            )

    def _on_toast_activation(self, payload):
        """Restore this chat and display its stored task/event result."""
        if not isinstance(payload, dict):
            payload = {}
        _restore_and_activate_window(
            self.chat,
            foreground_request=_request_windows_foreground if sys.platform == "win32" else None,
        )
        self.chat_state = ChatState.VISIBLE
        message = self._notification_result(payload)
        if message:
            if str(payload.get("notification_type", "")).startswith("restart_"):
                self.chat.append_restart_notice(message)
            else:
                self.chat.append_message(message)
        self._sync_presence_focus()

    def _notification_result(self, payload):
        notification_type = str(payload.get("notification_type", "")).lower()
        restart_messages = {
            "restart_complete": "I'm back! Restart complete.",
            "restart_recovered": "I'm back! I recovered from a startup issue and Echo is ready.",
            "restart_parent_exit_timeout": (
                "Echo is ready, but the previous process did not close cleanly. "
                "Please close it before trying another restart."
            ),
            "restart_failed": "Echo could not complete the restart. Please launch Echo again and check the lifecycle log.",
        }
        if notification_type in restart_messages:
            return restart_messages[notification_type]

        event = None
        task = None
        try:
            getter = getattr(self.brain.memory.events, "get_proactive_event_by_id", None)
            if payload.get("event_id") and callable(getter):
                event = getter(payload["event_id"])
        except Exception as exc:
            print(f"[EchoUI] Toast event lookup failed: {type(exc).__name__}")
        try:
            getter = getattr(self.brain.memory.tasks, "get_task_by_id", None)
            if payload.get("task_id") and callable(getter):
                task = getter(payload["task_id"])
        except Exception as exc:
            print(f"[EchoUI] Toast task lookup failed: {type(exc).__name__}")

        stored_message = str((event or {}).get("message", "")).strip()
        if not task:
            return stored_message or "This notification's event is no longer available in Echo's history."

        task_name = str(task.get("original_task", "your task")).strip() or "your task"
        task_status = str(task.get("status", "")).lower()
        final_result = str(task.get("final_result", "")).strip()
        notification_type = str(payload.get("notification_type", "")).lower()

        if notification_type == EventType.TASK_CONFIRMATION_REQUIRED.value:
            return stored_message or f"Confirmation is required to continue: {task_name}."
        if task_status in {"completed", "failed", "cancelled", "timed_out"}:
            task_line = stored_message or f"Task {task_status}: {task_name}."
            return f"{task_line}\n{final_result}" if final_result else task_line
        return stored_message or f"Echo has an update about: {task_name}."
        
    def request_chat_hide(self):
        if self.chat_state in [ChatState.HIDING, ChatState.HIDDEN]:
            return
        self.chat_state = ChatState.HIDING
        self.chat.hide()
        self.chat_state = ChatState.HIDDEN
        self._sync_presence_focus()

    def _sync_presence_focus(self, *_args):
        """Cache focus on the UI thread; worker event handlers read only this bool."""
        chat = getattr(self, "chat", None)
        focused = bool(chat and chat.isActiveWindow() and not chat.isMinimized())
        self.presence.set_window_visible(focused)
        self._refresh_user_interaction_state()

    @Slot(bool)
    def _on_user_typing(self, typing):
        self._typing = bool(typing)
        self._refresh_user_interaction_state()

    def _refresh_user_interaction_state(self):
        """Use cached Qt focus, explicit chat typing, and a cheap OS idle sample."""
        from brain.presence.interaction_policy import UserInteractionState
        if self._typing:
            state = UserInteractionState.TYPING
        elif self.presence._window_visible:
            state = UserInteractionState.CHAT_ACTIVE
        else:
            try:
                from brain.perception.input_activity import get_idle_seconds, is_foreground_fullscreen
                idle = get_idle_seconds()
                fullscreen = is_foreground_fullscreen()
            except Exception:
                idle = 0.0
                fullscreen = False
            if fullscreen:
                state = UserInteractionState.FULLSCREEN
            else:
                state = (UserInteractionState.AVAILABLE
                         if idle >= self.PROACTIVE_AVAILABLE_IDLE_SECONDS
                         else UserInteractionState.BUSY)
        self.presence.set_user_interaction_state(state)
        # Asynchronously evaluate proactive conversation opportunities on background worker
        proactive_engine = getattr(getattr(self, "brain", None), "proactive_engine", None)
        if proactive_engine:
            scheduler.submit(Priority.LOW, proactive_engine.check_and_trigger, state)

    def _on_proactive_chat_message(self, event, message):
        """Route Echo-initiated proactive messages strictly to Windows notifications."""
        clean_msg = str(message or "").strip()
        if not clean_msg:
            return
        event_id = getattr(event, "event_id", None) if event is not None else None
        data = getattr(event, "data", None)
        task_id = data.get("task_id") or data.get("run_id") if isinstance(data, dict) else None
        notification_type = self._notification_event_type(event) if event is not None else "proactive_conversation"
        self.notify_proactive(
            "Echo",
            clean_msg,
            event_id=event_id,
            task_id=task_id,
            notification_type=notification_type,
        )

    @staticmethod
    def _publish_reminder_event(message):
        from brain.presence.event_bus import PresenceEventBus, PresenceEvent
        import time
        safe_message = str(message)[:220]
        PresenceEventBus().emit(PresenceEvent(
            type=EventType.REMINDER_DUE.value,
            source="reminder_manager",
            data={"message": safe_message},
            deduplication_key=f"reminder:{safe_message}:{int(time.time() // 60)}",
            deduplication_seconds=60,
            expires_at=time.time() + 24 * 60 * 60,
        ))

    def _emit_ready_event(self):
        if self._ready_event_emitted:
            return False
        self._ready_event_emitted = True
        import time
        self.presence.emit(PresenceEvent(
            type=EventType.ECHO_READY.value,
            source="lifecycle",
            data={"pid": os.getpid()},
            deduplication_key=f"echo_ready:{os.getpid()}",
            deduplication_seconds=24 * 60 * 60,
            expires_at=time.time() + 24 * 60 * 60,
        ))
        return True
        
    @Slot()
    def request_chat_toggle(self):
        """Toggle Main Echo AND all active TempChatWindows together as one workspace."""
        any_temp_visible = any(w.isVisible() for w in list(getattr(self, "temp_windows", [])))
        main_visible = self.chat_state not in [ChatState.HIDDEN, ChatState.HIDING] or self.chat.isVisible()
        if main_visible or any_temp_visible:
            self.request_chat_hide()
            for w in list(getattr(self, "temp_windows", [])):
                try:
                    w.hide()
                except Exception:
                    pass
        else:
            self.request_chat_show()
            for w in list(getattr(self, "temp_windows", [])):
                try:
                    w.show()
                    w.raise_()
                except Exception:
                    pass
            try:
                _restore_and_activate_window(
                    self.chat,
                    foreground_request=_request_windows_foreground if sys.platform == "win32" else None,
                )
            except Exception:
                pass

    @Slot()
    def _on_global_hotkey(self):
        self.hotkey_logger.info("HOTKEY_HANDLER_RECEIVED hotkey=%s", HOTKEY_LABEL)
        try:
            self.request_chat_toggle()
        except Exception as exc:
            self.hotkey_logger.exception(
                "HOTKEY_EXCEPTION stage=controller_handler exception_type=%s",
                type(exc).__name__,
            )

    def setup_tray(self):
        self.tray = QSystemTrayIcon(self.app)

        # Ensure icon is loaded properly
        icon = get_tray_icon()
        if not icon.isNull():
            self.tray.setIcon(icon)

        self.tray.setToolTip("Echo — AI Assistant")
        self.tray.setVisible(True)
        
        # Keep a reference to the menu to prevent garbage collection issues
        self.tray_menu = QMenu()
        
        # QAction needs a parent (the menu) to function correctly in native environments
        open_action = QAction("Open Echo", self.tray_menu)
        open_action.triggered.connect(self.request_chat_show)
        self.tray_menu.addAction(open_action)

        show_status_action = QAction("Echo Status", self.tray_menu)
        show_status_action.triggered.connect(self.self_state_window.show)
        self.tray_menu.addAction(show_status_action)

        memory_action = QAction("Memory", self.tray_menu)
        memory_action.triggered.connect(self.open_memory_viewer)
        self.tray_menu.addAction(memory_action)

        self.tray_menu.addSeparator()
        quit_action = QAction("Quit", self.tray_menu)
        quit_action.triggered.connect(self.quit)
        self.tray_menu.addAction(quit_action)
        
        self.tray.setContextMenu(self.tray_menu)

        # Connect left-click activation
        self.tray.activated.connect(self._on_tray_activated)

    def _on_tray_activated(self, reason):
        if reason == QSystemTrayIcon.ActivationReason.Trigger:
            self.request_chat_toggle()

    def _normalize_response_text(self, res):
        """Converts internal UI specs, dictionaries, or strings into user-facing text safely."""
        if isinstance(res, str):
            return res
        if hasattr(res, 'to_dict'):
            res = res.to_dict()
        if isinstance(res, dict):
            if "result" in res and res["result"]:
                return str(res["result"])
            if "body" in res and res["body"]:
                return str(res["body"])
            if "summary" in res and res["summary"]:
                return str(res["summary"])
            if "error" in res and res["error"]:
                return f"Error: {res['error']}"
            if "message" in res and res["message"]:
                return str(res["message"])
        return "Task completed." if isinstance(res, dict) else str(res)

    def handle_user_message(self, message):
        """Dispatches message to EchoUIController shortcuts or Brain scheduler."""
        gen = self.chat._conversation_gen

        # 0. Instant synchronous Memory Viewer UI toggle — zero Brain/Orchestrator/LLM call
        mem_cmd = parse_memory_viewer_command(message)
        if mem_cmd == "open":
            self.open_memory_viewer()
            self.bridge.response_signal.emit("Opened Memory Viewer.", gen)
            return
        if mem_cmd == "close":
            self.close_memory_viewer()
            self.bridge.response_signal.emit("Closed Memory Viewer.", gen)
            return

        # 1. Instant synchronous Temp box leader commands (close / list) — NEVER touch Chrome/Brain
        leader_cmd = parse_temp_box_leader_command(message)
        if leader_cmd is not None:
            if not leader_cmd.get("requires_open_boxes") or len(getattr(self, "temp_windows", [])) > 0:
                reply = self.execute_temp_leader_command(leader_cmd)
                self.bridge.response_signal.emit(reply, gen)
                return

        # 2. Instant synchronous casual box creation (<50 ms, zero BrainWorker/LLM/Orchestrator)
        casual_count = parse_casual_box_request(message)
        if casual_count > 0:
            spawned = self.create_blank_temp_boxes(casual_count)
            reply = "Opened a new box." if len(spawned) == 1 else f"Opened {len(spawned)} boxes."
            self.bridge.response_signal.emit(reply, gen)
            return

        proactive_engine = getattr(getattr(self, "brain", None), "proactive_engine", None)
        if proactive_engine:
            try:
                proactive_engine.record_user_reply(message)
            except Exception as exc:
                print(f"[EchoUI] Proactive reply recording failed: {exc}")

        text_lower = message.lower().strip()
        has_pending = bool(
            getattr(self.brain, "_pending_action", None)
            or getattr(getattr(self.brain, "tool_executor", None), "pending_action", None)
        )
        if text_lower in ["stop", "cancel", "ok stop", "stop that", "cancel it"] and not has_pending:
            if getattr(self.brain, "orchestrator", None) and self.brain.orchestrator.has_active_run():
                scheduler.submit(Priority.CRITICAL, self.brain.orchestrator.cancel)
                self.bridge.response_signal.emit("⏹ Cancellation requested...", self.chat._conversation_gen)
                return
            else:
                self.bridge.response_signal.emit("Nothing is currently running.", self.chat._conversation_gen)
                return

        # Immediately reflect thinking status in taskbar and UI
        status_manager.begin_request(gen)
        self.bridge.clear_retained_status()
        self.chat.set_status("Thinking...")
        
        # Capture the conversation generation at submission time.
        # If the user submits another question before this one completes,
        # the generation will have advanced and the stale response will
        # be silently dropped by ChatWindow.receive_response().
        request_started_at = self.chat._request_started_at.get(gen, time.perf_counter())
        is_popout, inner_query = parse_popout_box_request(message)

        def task():
            self.bridge.set_request_generation(gen)
            worker_started_at = time.perf_counter()
            print(
                f"[Echo UI Profiling] scheduler_queue_ms="
                f"{(worker_started_at - request_started_at) * 1000:.1f}"
            )
            def on_chunk(chunk: str):
                if not chunk:
                    return
                if gen != self.chat._conversation_gen:
                    return
                self.bridge.chunk_signal.emit(chunk, gen)

            def on_reset():
                if gen != self.chat._conversation_gen:
                    return
                self.bridge.reset_stream_signal.emit(gen)

            try:
                if is_popout:
                    spec = self._prepare_popout_spec(inner_query, message)
                    if gen != self.chat._conversation_gen:
                        return
                    self.bridge.popout_signal.emit(spec)
                    self.chat._response_emitted_at[gen] = time.perf_counter()
                    self.bridge.response_signal.emit(
                        f"Opened in a new temporary chatbox: **{spec['title']}**",
                        gen,
                    )
                    return

                res = self.brain.think(message, on_chunk=on_chunk, on_reset=on_reset)
                if gen != self.chat._conversation_gen:
                    return
                text = self._normalize_response_text(res)
                self.chat._response_emitted_at[gen] = time.perf_counter()
                if not text.startswith(("✅ Confirmation received.", "Task failed at Step ")):
                    self.bridge.response_signal.emit(text, gen)
            except Exception as e:
                if gen == self.chat._conversation_gen:
                    self.chat._response_emitted_at[gen] = time.perf_counter()
                    self.bridge.response_signal.emit(f"Error: {str(e)}", gen)
            finally:
                # Return to active after response only if this generation is still current
                _queue_chat_status_clear_if_current(self.bridge, self.chat, gen)
                if gen == self.chat._conversation_gen:
                    pending_action = getattr(self.brain, "_pending_action", None)
                    if pending_action:
                        status_manager.set_confirmation_pending(
                            gen, "Confirmation required"
                        )
                    self.bridge.clear_request_generation()
                status_manager.finish_request(gen)
                
        scheduler.submit(Priority.HIGH, task)

    @staticmethod
    def _derive_temp_box_title(inner_query: str, body: str, tool_result=None) -> str:
        import re
        if isinstance(tool_result, dict):
            op = str(tool_result.get("operation") or "")
            structured = tool_result.get("structured_data")
            if op == "inspect_storage_category" and isinstance(structured, dict) and structured.get("category"):
                return str(structured["category"])
            if op == "analyze_drive_storage" and isinstance(structured, dict) and structured.get("drive"):
                return f"Drive {structured['drive']} Scan"
        low = str(inner_query or "").lower()
        if "user temp" in low:
            return "User Temp"
        if "windows temp" in low:
            return "Windows Temp"
        if "list" in low and ("again" in low or "that" in low or "the" in low):
            return "Saved List"
        m = re.search(r"\b([a-z])\s*(?::|drive)\b", low)
        if m and ("drive" in low or "scan" in low or "analy" in low):
            return f"Drive {m.group(1).upper()}: Scan"
        cleaned = re.sub(r"^(?:show|open|explain|tell me about|display|repeat)\s+(?:me\s+)?", "", str(inner_query or "").strip(), flags=re.I)
        words = [w for w in cleaned.split() if w.lower() not in {"this", "that", "it", "details", "about"}]
        if words:
            return " ".join(words[:4]).strip().title()
        first_line = next((ln.strip("*# -") for ln in str(body or "").splitlines() if ln.strip()), "Echo Note")
        return " ".join(first_line.split()[:4]) or "Echo Note"

    def _prepare_popout_spec(self, inner_query: str, raw_message: str) -> dict:
        import re
        mem = getattr(self.brain, "memory", None)
        conv = getattr(mem, "conversation", None) if mem else None
        low_inner = " ".join(str(inner_query or "").lower().split())
        generic_refs = {"", "this", "that", "it", "show this", "show that", "show it", "open", "open this", "open that", "show", "put this", "keep this"}

        body = ""
        tool_snapshot = None
        if low_inner in generic_refs:
            if conv:
                latest = conv.latest_tool_result(list_result=None)
                if isinstance(latest, dict):
                    snap = latest.get("result") or {}
                    structured = snap.get("structured_data")
                    if isinstance(structured, dict) and structured.get("summary"):
                        body = str(structured["summary"])
                    elif snap.get("result"):
                        body = str(snap["result"])
                    tool_snapshot = snap
                if not body:
                    try:
                        recent = conv.load() or []
                        for item in reversed(recent):
                            if isinstance(item, dict) and str(item.get("assistant") or "").strip():
                                body = str(item["assistant"])
                                break
                    except Exception:
                        pass
            if not body:
                body = "No previous output is available yet."
        else:
            res = self.brain.think(inner_query)
            body = self._normalize_response_text(res)
            if conv:
                try:
                    latest = conv.latest_tool_result(list_result=None)
                    if isinstance(latest, dict):
                        tool_snapshot = latest.get("result")
                except Exception:
                    pass

        title = self._derive_temp_box_title(inner_query, body, tool_snapshot)
        return {
            "title": title,
            "body": body,
            "tool_result": tool_snapshot,
            "prompt": inner_query or raw_message,
        }

    def open_memory_viewer(self):
        """Open (or raise & refresh) the single reusable native MemoryViewerWindow."""
        from interfaces.qt_memory_viewer import MemoryViewerWindow
        viewer = getattr(self, "memory_viewer", None)
        if viewer is None:
            viewer = MemoryViewerWindow(brain=getattr(self, "brain", None))
            self.memory_viewer = viewer
        else:
            viewer.brain = getattr(self, "brain", None)
            viewer.refresh_all()
        viewer.show()
        viewer.raise_()
        viewer.activateWindow()
        return viewer

    def close_memory_viewer(self):
        """Close/hide only the MemoryViewerWindow without hiding Main Echo."""
        viewer = getattr(self, "memory_viewer", None)
        if viewer is not None:
            viewer.hide()

    def _on_task_failure(self, task: str, error: str, task_id: str = ""):
        """Persist background task failures cleanly so follow-ups ('why failed?') recall the exact cause."""
        conv = getattr(getattr(self.brain, "memory", None), "conversation", None)
        rec = getattr(conv, "record_task_failure", None) if conv else None
        if callable(rec):
            rec(task, error, task_id=task_id)

    def create_blank_temp_boxes(self, count: int = 1) -> list:
        """Spawn 1..6 clean blank TempChatWindows cascaded neatly."""
        n = max(1, min(6, int(count or 1)))
        created = []
        for _ in range(n):
            created.append(self.open_temp_chatbox({"title": "", "body": "", "tool_result": None}))
        return created

    def execute_temp_leader_command(self, cmd: dict) -> str:
        """Execute Main Echo leader commands (list / close_one / close_many / close_all) over TempChatWindows."""
        action = str((cmd or {}).get("action") or "")
        active = list(getattr(self, "temp_windows", []))

        if action == "list":
            if not active:
                return "No extra boxes are open."
            lines = [f"Open extra boxes ({len(active)}):"]
            for idx, w in enumerate(active, 1):
                title = str(getattr(w, "temp_context_title", "") or "").strip()
                label = f"{idx}. {title}" if title else f"{idx}. Blank box (Box {getattr(w, 'box_number', idx)})"
                lines.append(label)
            return "\n".join(lines)

        if action == "close_unused":
            if not active:
                return "No unused boxes are open."
            unused = [w for w in active if callable(getattr(w, "is_unused", None)) and w.is_unused()]
            if not unused:
                return "No unused boxes are open."
            for w in unused:
                w.close_temp_window()
            return "Closed 1 unused box." if len(unused) == 1 else f"Closed {len(unused)} unused boxes."

        if action == "close_all":
            if not active:
                return "No extra boxes are open."
            for w in active:
                w.close_temp_window()
            return "Closed 1 box." if len(active) == 1 else f"Closed {len(active)} boxes."

        if action == "close_many":
            if not active:
                return "No extra boxes are open."
            cnt = max(1, min(len(active), int(cmd.get("count") or 1)))
            for w in active[-cnt:]:
                w.close_temp_window()
            return "Closed 1 box." if cnt == 1 else f"Closed {cnt} boxes."

        if action == "close_one":
            if not active:
                return "No extra boxes are open."
            target = None
            if "box_number" in cmd:
                num = int(cmd["box_number"])
                target = next((w for w in active if getattr(w, "box_number", None) == num), None)
                if target is None and 1 <= num <= len(active):
                    target = active[num - 1]
            elif cmd.get("selector") == "last":
                target = active[-1]
            elif cmd.get("query"):
                q = str(cmd["query"]).strip().lower()
                q_norm = re.sub(r"\s+", " ", q)
                for w in active:
                    title_low = str(getattr(w, "temp_context_title", "") or "").lower()
                    body_low = str(getattr(w, "temp_context_body", "") or "").lower()
                    label_low = f"box {getattr(w, 'box_number', '')} {title_low}".strip()
                    if q_norm in title_low or q_norm in label_low or (len(q_norm) >= 4 and q_norm in body_low[:200]):
                        target = w
                        break
            if target is None:
                return "No matching extra box is open."
            title = str(getattr(target, "temp_context_title", "") or "").strip()
            target.close_temp_window()
            return f"Closed '{title}' box." if title else "Closed extra box."

        return "No extra boxes are open."

    def open_temp_chatbox(self, spec: dict) -> TempChatWindow:
        """Create and show an interactive TempChatWindow cascaded neatly on screen."""
        if not isinstance(spec, dict):
            spec = {}
        box_num = int(getattr(self, "_next_box_number", len(self.temp_windows) + 1))
        self._next_box_number = box_num + 1
        temp_win = TempChatWindow(
            brain=self.brain,
            title=str(spec.get("title") or ""),
            initial_body=str(spec.get("body") or ""),
            tool_result=spec.get("tool_result"),
            box_number=box_num,
        )
        temp_win.temp_message_sent.connect(self.handle_temp_user_message)
        temp_win.temp_closed.connect(self._on_temp_window_closed)

        # Position cleanly without overlapping existing TempChatWindows or Main ChatWindow identically
        idx = len(self.temp_windows)
        screen_widget = self.chat if (self.chat and self.chat.screen()) else temp_win
        screen = screen_widget.screen().availableGeometry()
        temp_win.recalculate_geometry()
        base_x = self.chat.x() + CHAT_WIDTH + 18 if self.chat else screen.x() + 40
        if base_x + CHAT_WIDTH > screen.x() + screen.width():
            base_x = screen.x() + 40
        offset_step = (idx % 6) * 32
        x = base_x + offset_step
        y = (self.chat.y() if self.chat else screen.y() + 80) + offset_step
        max_x = max(screen.x(), screen.x() + screen.width() - CHAT_WIDTH)
        max_y = max(screen.y(), screen.y() + screen.height() - max(temp_win.height(), 240))
        x = max(screen.x(), min(x, max_x))
        y = max(screen.y(), min(y, max_y))
        temp_win.move(x, y)

        self.temp_windows.append(temp_win)
        temp_win.show()
        temp_win.raise_()
        temp_win.activateWindow()
        temp_win.input_field.setFocus()
        return temp_win

    def _find_temp_window(self, window_id: str):
        for w in list(self.temp_windows):
            if getattr(w, "window_id", None) == window_id:
                return w
        return None

    @Slot(object)
    def _on_temp_window_closed(self, temp_win):
        try:
            self.temp_windows.remove(temp_win)
        except ValueError:
            pass

    def _deliver_temp_chunk(self, window_id: str, chunk: str, gen: int):
        w = self._find_temp_window(window_id)
        if w is not None and w._conversation_gen == gen:
            w.receive_chunk(chunk, gen)

    def _deliver_temp_reset_stream(self, window_id: str, gen: int):
        w = self._find_temp_window(window_id)
        if w is not None and w._conversation_gen == gen:
            w.reset_stream(gen)

    def _deliver_temp_response(self, window_id: str, response: str, gen: int):
        w = self._find_temp_window(window_id)
        if w is not None and w._conversation_gen == gen:
            pending_prompt = getattr(w, "_pending_temp_prompt", "")
            w.record_temp_turn(pending_prompt, response)
            w.receive_response(response, gen)

    def _deliver_temp_status(self, window_id: str, text: str, gen: int):
        w = self._find_temp_window(window_id)
        if w is not None and w._conversation_gen == gen:
            w.set_status(text)

    def handle_temp_user_message(self, temp_win, message: str):
        """Route Q&A inside a TempChatWindow with pinned box context, leaving Main ChatWindow untouched."""
        window_id = temp_win.window_id
        gen = temp_win._conversation_gen
        temp_win._pending_temp_prompt = message
        title = temp_win.temp_context_title
        body = temp_win.temp_context_body
        turns_snapshot = list(getattr(temp_win, "_temp_turns", [])[-3:])

        self.bridge.temp_status_signal.emit(window_id, "Thinking...", gen)

        extra_parts = [f"=== TEMPORARY CHATBOX CONTEXT ({title}) ===\n{body[:2400]}"]
        if turns_snapshot:
            turn_lines = [f"User: {u[:180]}\nEcho: {a[:260]}" for u, a in turns_snapshot]
            extra_parts.append("=== TEMPORARY BOX RECENT Q&A ===\n" + "\n".join(turn_lines))
        extra_context = "\n\n".join(extra_parts)

        def temp_task():
            def on_chunk(chunk: str):
                if chunk and temp_win._conversation_gen == gen:
                    self.bridge.temp_chunk_signal.emit(window_id, chunk, gen)

            def on_reset():
                if temp_win._conversation_gen == gen:
                    self.bridge.temp_reset_stream_signal.emit(window_id, gen)

            try:
                res = self.brain.think(
                    message,
                    on_chunk=on_chunk,
                    on_reset=on_reset,
                    extra_context=extra_context,
                    ephemeral=True,
                )
                text = self._normalize_response_text(res)
                self.bridge.temp_response_signal.emit(window_id, text, gen)
            except Exception as exc:
                self.bridge.temp_response_signal.emit(window_id, f"Error: {str(exc)}", gen)
            finally:
                self.bridge.temp_status_signal.emit(window_id, "", gen)

        scheduler.submit(Priority.HIGH, temp_task)



    def run(self):
        # Start watchdog now that initialization is complete and event loop is about to start
        if not self._watchdog_started:
            self._watchdog_started = True
            self.last_gui_heartbeat = time.time()  # Reset baseline
            watchdog_thread = threading.Thread(target=self._watchdog_loop, daemon=True)
            watchdog_thread.start()
        
        _startup_log("entering Qt event loop")
        try:
            self.app.aboutToQuit.connect(self.quit)
        except Exception:
            pass
        QTimer.singleShot(0, self._mark_ready_after_event_loop)
        exit_code = self.app.exec()
        _startup_log(f"Qt event loop returned exit_code={exit_code}")
        return exit_code

    @Slot()
    def _mark_ready_after_event_loop(self):
        """Run inside QApplication.exec() and verify the request path first."""
        router = getattr(getattr(self, "brain", None), "ai", None)
        tool_executor = getattr(getattr(self, "brain", None), "tool_executor", None)
        core_ready = bool(
            getattr(self, "brain", None)
            and getattr(self.brain, "memory", None)
            and getattr(self.brain, "planner", None)
            and getattr(self.brain, "executor", None)
            and any(worker.is_alive() for worker in getattr(scheduler, "workers", ()))
        )
        ready = status_manager.mark_ready(
            qt_event_loop_running=(
                QApplication.instance() is self.app
                and QThread.currentThread() == self.app.thread()
            ),
            controller_initialized=getattr(self, "_controller_initialized", False),
            core_components_ready=core_ready,
            action_gateway_available=callable(getattr(tool_executor, "execute", None)),
            router_available=callable(getattr(router, "generate_with_tools", None)),
            offline_supported=True,
            # Online access is optional and intentionally not part of readiness.
            internet_available=None,
        )
        _startup_log(f"readiness contract evaluated ready={bool(ready)}")
        if ready:
            self._emit_ready_event()
            self.proactive_system_monitor.start()
            secret = getattr(self, "_restart_handoff_secret", None)
            parent_pid = getattr(self, "_restart_handoff_parent_pid", None)
            if secret and parent_pid:
                try:
                    from config.constants import DATABASE_DIR
                    from execution.restart_handoff import publish_handoff_signal
                    publish_handoff_signal(
                        DATABASE_DIR, secret, "ui_ready",
                        process_id=os.getpid(), parent_pid=parent_pid,
                    )
                    _startup_log(f"replacement READY parent_pid={parent_pid}")
                    self._start_restart_exit_watch()
                except Exception as exc:
                    _startup_log(f"replacement ready signal failed error={type(exc).__name__}")
        else:
            status_manager.set_error("Startup prerequisites unavailable", "STARTUP_PREREQUISITES_UNAVAILABLE")

    def _start_restart_exit_watch(self):
        """Wait on the Qt thread until the old process exits, then report once."""
        if self._restart_exit_timer is not None:
            return
        from execution.lifecycle import _PARENT_EXIT_TIMEOUT_SECONDS
        self._restart_exit_deadline = time.monotonic() + _PARENT_EXIT_TIMEOUT_SECONDS
        self._restart_exit_timer = QTimer(self)
        self._restart_exit_timer.setInterval(100)
        self._restart_exit_timer.timeout.connect(self._check_restart_parent_exit)
        self._restart_exit_timer.start()
        self._check_restart_parent_exit()

    @Slot()
    def _check_restart_parent_exit(self):
        secret = getattr(self, "_restart_handoff_secret", None)
        parent_pid = getattr(self, "_restart_handoff_parent_pid", None)
        if not secret or not parent_pid or self._restart_completion_notified:
            if self._restart_exit_timer is not None:
                self._restart_exit_timer.stop()
            return

        if _restart_parent_has_exited(parent_pid):
            if self._restart_exit_timer is not None:
                self._restart_exit_timer.stop()
            if getattr(self, "_restart_recovery", False):
                message = "I'm back! I recovered from a startup issue and Echo is ready."
                notification_type = "restart_recovered"
            else:
                message = "I'm back! Restart complete."
                notification_type = "restart_complete"
            self._announce_restart_result(message, notification_type)
            return

        if time.monotonic() >= getattr(self, "_restart_exit_deadline", float("inf")):
            if self._restart_exit_timer is not None:
                self._restart_exit_timer.stop()
            self._announce_restart_result(
                "Echo is ready, but the previous process did not close cleanly. Please close it before trying another restart.",
                "restart_parent_exit_timeout",
                lifecycle_error_code="RESTART_PARENT_EXIT_TIMEOUT",
            )

    def _announce_restart_result(self, message, notification_type, *, lifecycle_error_code=None):
        """Publish a restart result strictly as a Windows notification once (never into ChatWindow)."""
        if self._restart_completion_notified:
            return False
        self._restart_completion_notified = True
        try:
            notifier = getattr(self, "notify_proactive", None)
            if callable(notifier):
                notifier("Echo", message, notification_type=notification_type)
            else:
                from interfaces.notifications import notification_manager
                notification_manager.notify_task_update(
                    message, is_focused=False, notification_type=notification_type,
                )
        except Exception as exc:
            _startup_log(f"restart toast failed error={type(exc).__name__}")
        if lifecycle_error_code:
            status_manager.set_error(
                "The previous Echo process did not exit cleanly", lifecycle_error_code
            )
        _startup_log(f"restart result delivered type={notification_type}")
        return True

    def quit(self):
        if getattr(self, "_shutdown_started", False):
            return
        self._shutdown_started = True
        print("[Echo startup] Shutdown started", flush=True)
        status_manager.set_stopping()
        try:
            for w in list(getattr(self, "temp_windows", [])):
                w.close_temp_window()
        except Exception:
            pass
        try:
            if getattr(self, "memory_viewer", None) is not None:
                self.memory_viewer.close()
        except Exception:
            pass
        try:
            if hasattr(self, "brain") and self.brain:
                self.brain.shutdown()
        except Exception as e:
            print(f"[EchoUI] Failed to shutdown brain: {e}")
        try:
            self.taskbar_bridge.clear()
        except Exception:
            pass
        try:
            self.proactive_system_monitor.stop()
        except Exception:
            pass
        try:
            from execution.reminders import reminder_manager
            reminder_manager.stop()
        except Exception:
            pass
        try:
            self.status_server.stop()
        except Exception:
            pass
        try:
            if hasattr(self, "hotkey_manager"):
                self.hotkey_manager.stop()
        except Exception as e:
            self.hotkey_logger.exception(
                "HOTKEY_EXCEPTION stage=shutdown exception_type=%s",
                type(e).__name__,
            )
        try:
            from config.constants import DATABASE_DIR
            from execution.restart_handoff import cleanup_stale_handoff_signals
            cleanup_stale_handoff_signals(
                DATABASE_DIR,
                max_age_seconds=300.0,
                exclude_secret=getattr(self, "_restart_handoff_secret", None),
            )
        except Exception:
            pass
        status_manager.set_stopped()
        self.app.quit()
        print("[Echo startup] Shutdown cleanup completed", flush=True)

if __name__ == "__main__":
    app = EchoUIController()
    sys.exit(app.run())
