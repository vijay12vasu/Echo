"""
interfaces/qt_app.py

Main entry point for the PySide6 UI layer.
Orchestrates the QSystemTrayIcon, Hotkeys, Dock, and Chat.
Wires up the Python Brain.
"""
import sys
import threading
import os
import time
import faulthandler
from enum import Enum
from PySide6.QtWidgets import QApplication, QSystemTrayIcon, QMenu
from PySide6.QtGui import QIcon, QAction, QPixmap, QPainter, QColor
from PySide6.QtCore import QObject, Signal, Qt, QTimer

import keyboard # for global hotkeys
from interfaces.qt_dock import DockWindow
from interfaces.qt_chat import ChatWindow
from brain.brain import Brain
from brain.presence.engine import PresenceEngine
from execution.scheduler import scheduler, Priority
from interfaces.status_manager import status_manager
from interfaces.status_server import StatusServer
from interfaces.taskbar_bridge import get_taskbar_bridge

class HotkeyBridge(QObject):
    """Bridges global hotkeys (background thread) to Qt Main Thread."""
    toggle_chat = Signal()

def get_tray_icon():
    if os.path.exists("assets/icon.png"):
        return QIcon.fromTheme("system-run", QIcon("assets/icon.png"))
    
    # Fallback generated icon if missing
    pixmap = QPixmap(32, 32)
    pixmap.fill(Qt.transparent)
    painter = QPainter(pixmap)
    painter.setRenderHint(QPainter.Antialiasing)
    painter.setBrush(QColor("#7b5cff"))
    painter.setPen(Qt.NoPen)
    painter.drawEllipse(2, 2, 28, 28)
    painter.end()
    return QIcon(pixmap)

class BrainBridge(QObject):
    """Bridges background thread events from Brain to the Qt Main Thread."""
    status_signal = Signal(str)
    progress_signal = Signal(dict)
    presence_signal = Signal(str, dict)
    response_signal = Signal(str, int)

    def __init__(self, dock, chat):
        super().__init__()
        self.dock = dock
        self.chat = chat
        
        self.status_signal.connect(self._on_status)
        self.progress_signal.connect(self._on_progress)
        # Explicit QueuedConnection: emitters are background threads
        self.presence_signal.connect(self.dock.update_presence, Qt.QueuedConnection)
        self.response_signal.connect(self.chat.receive_response, Qt.QueuedConnection)

    def _on_status(self, text):
        pass # Can route to chat status bar if implemented

    def _on_progress(self, event_data):
        pass

class ChatState(Enum):
    HIDDEN = "hidden"
    SHOWING = "showing"
    VISIBLE = "visible"
    HIDING = "hiding"

class EchoUIController:
    """The central command gate for all UI operations. Single instance."""
    def __init__(self):
        self.app = QApplication(sys.argv)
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
        
        # Taskbar Status Server
        self.status_server = StatusServer()
        self.status_server.start()
        
        # Native Windows Taskbar progress bridge (ITaskbarList3 COM)
        self.taskbar_bridge = get_taskbar_bridge()
        
        # Initialize Brain
        self.brain = Brain()
        self.presence = PresenceEngine()
        
        # UI Windows
        self.dock = DockWindow(self.brain)
        self.chat = ChatWindow(self.brain)
        
        # Setup Bridge
        self.bridge = BrainBridge(self.dock, self.chat)
        
        # Connect Brain callbacks to Qt Signals
        self.brain.ai.on_status = self.bridge.status_signal.emit
        self.brain.ai.on_progress = self.bridge.progress_signal.emit
        self.presence.on_surface_update = self.bridge.presence_signal.emit
        
        # Connect to sync taskbar status
        self.bridge.presence_signal.connect(self._sync_taskbar_status)
        
        # Publish initial state
        self._sync_taskbar_status("idle", {"message": "Ready"})
        
        # Connect UI Signals to Brain
        self.chat.message_sent.connect(self.handle_user_message)
        self.chat.close_requested.connect(self.request_chat_hide)
        self.dock.action_requested.connect(self.handle_dock_action)
        
        # Setup Tray
        self.setup_tray()
        
        # Setup Global Hotkey via QueuedConnection Bridge
        self.hotkey_bridge = HotkeyBridge()
        self.hotkey_bridge.toggle_chat.connect(self.request_chat_toggle)
        keyboard.add_hotkey('ctrl+shift+space', self.hotkey_bridge.toggle_chat.emit)

    def _sync_taskbar_status(self, state: str, data: dict):
        """Map the internal PresenceEngine state to the formal Taskbar JSON contract
        and update the native Windows taskbar progress bar."""
        msg = data.get("message", "Ready") if data else "Ready"
        is_task_active = self.brain.orchestrator.has_active_run() if getattr(self.brain, "orchestrator", None) else False
        
        # 1. Update the JSON status contract (consumed by StatusServer/Windhawk)
        status_manager.update_status(
            presence_state=state,
            task_active=is_task_active or state == "working",
            requires_confirmation=state == "waiting",
            can_cancel=is_task_active,
            message=msg,
            error=data.get("error", None) if data else None
        )
        
        # 2. Update the native Windows taskbar progress bar
        progress = data.get("progress") if data else None
        self.taskbar_bridge.set_state(state, progress=progress)
            
    def _heartbeat(self):
        self.last_gui_heartbeat = time.time()
        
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
        
        # Acquire HWND for taskbar progress bridge after window is shown
        if not self.taskbar_bridge.is_available:
            try:
                hwnd = self.chat.winId()
                self.taskbar_bridge.set_hwnd(hwnd)
            except Exception as e:
                print(f"[EchoUI] Failed to acquire HWND for taskbar bridge: {e}")
        
    def request_chat_hide(self):
        if self.chat_state in [ChatState.HIDING, ChatState.HIDDEN]:
            return
        self.chat_state = ChatState.HIDING
        self.chat.hide()
        self.chat_state = ChatState.HIDDEN
        
    def request_chat_toggle(self):
        if self.chat_state in [ChatState.HIDDEN, ChatState.HIDING]:
            self.request_chat_show()
        else:
            self.request_chat_hide()

    def setup_tray(self):
        self.tray = QSystemTrayIcon()
        # Use dynamic fallback icon if asset missing
        icon = get_tray_icon()
        self.tray.setIcon(icon)
        self.tray.setVisible(True)
        
        menu = QMenu()
        show_chat_action = QAction("Open Chat")
        show_chat_action.triggered.connect(self.request_chat_show)
        menu.addAction(show_chat_action)
        
        quit_action = QAction("Quit")
        quit_action.triggered.connect(self.quit)
        menu.addAction(quit_action)
        
        self.tray.setContextMenu(menu)

    def handle_user_message(self, message):
        """Dispatches message to the Brain scheduler."""
        # Immediately reflect thinking status in taskbar
        status_manager.update_status(presence_state="thinking", message="Thinking...")
        
        # Capture the conversation generation at submission time.
        # If the user submits another question before this one completes,
        # the generation will have advanced and the stale response will
        # be silently dropped by ChatWindow.receive_response().
        gen = self.chat._conversation_gen
        
        def task():
            try:
                res = self.brain.think(message)
                if isinstance(res, dict) and "result" in res:
                    self.bridge.response_signal.emit(res["result"], gen)
                else:
                    self.bridge.response_signal.emit(str(res), gen)
            except Exception as e:
                # Also protect error responses with the generation counter
                self.bridge.response_signal.emit(f"Error: {str(e)}", gen)
            finally:
                # Return to active after response (unless presence overrides)
                # Ensure we only clear the loading state if we are still the active generation
                if self.chat._conversation_gen == gen:
                    status_manager.update_status(presence_state="idle", message="Ready")
                
        scheduler.submit(Priority.HIGH, task)

    def handle_dock_action(self, action_id):
        if action_id == "open_chat":
            self.request_chat_show()
        elif action_id == "stop":
            if self.brain.orchestrator:
                scheduler.submit(Priority.CRITICAL, self.brain.orchestrator.cancel)
        elif action_id == "pause":
            if self.brain.orchestrator:
                scheduler.submit(Priority.HIGH, self.brain.orchestrator.pause)
                status_manager.update_status(presence_state="paused", message="Paused")

    def run(self):
        # Start watchdog now that initialization is complete and event loop is about to start
        if not self._watchdog_started:
            self._watchdog_started = True
            self.last_gui_heartbeat = time.time()  # Reset baseline
            watchdog_thread = threading.Thread(target=self._watchdog_loop, daemon=True)
            watchdog_thread.start()
        
        print("Starting Echo (PySide6 UI)...")
        sys.exit(self.app.exec())

    def quit(self):
        print("Quitting Echo...")
        try:
            self.taskbar_bridge.clear()
        except Exception:
            pass
        try:
            self.status_server.stop()
        except Exception:
            pass
        try:
            keyboard.unhook_all()
        except Exception:
            pass
        self.app.quit()

if __name__ == "__main__":
    app = EchoUIController()
    app.run()
