import os
import threading
import pygetwindow as gw
from PIL import Image
from windows_toasts import WindowsToaster, Toast, ToastAudio, ToastDisplayImage, ToastImagePosition
import config.settings

class NotificationManager:
    """Manages background task completion notifications."""

    def __init__(self):
        self._toaster = WindowsToaster("Echo")
        self._activation_handler = None
        self._activation_lock = threading.Lock()

    def set_activation_handler(self, handler):
        """Set the process-local toast activation callback (usually a Qt signal)."""
        with self._activation_lock:
            self._activation_handler = handler

    @staticmethod
    def _activation_payload(event_id=None, task_id=None, notification_type=None):
        """Keep toast activation data to opaque identifiers and a small event type."""
        payload = {}
        if event_id:
            payload["event_id"] = str(event_id)[:128]
        if task_id:
            payload["task_id"] = str(task_id)[:128]
        if notification_type:
            payload["notification_type"] = str(notification_type)[:64]
        return payload

    def _queue_activation(self, payload):
        with self._activation_lock:
            handler = self._activation_handler
        if handler:
            try:
                handler(dict(payload))
            except Exception as e:
                print(f"[NotificationManager] Toast activation dispatch failed: {type(e).__name__}")

    def notify_response_completed(self, message: str, result: str, on_click=None, is_focused: bool = False):
        """Shows a notification if Echo is not focused and notifications are enabled."""
        if not config.settings.DESKTOP_NOTIFICATIONS_ENABLED:
            return

        # Do not notify if the window is currently focused by the user
        if is_focused:
            return

        try:
            toast = Toast()
            toast.audio = ToastAudio(silent=True)
            
            # Simple native composition: title + message
            title = "✓ Echo"
            preview = message[:60] + "..." if message and len(message) > 60 else (message or "Task complete")
            toast.text_fields = [title, preview]
            
            if on_click:
                toast.on_activated = lambda args: on_click()
                
            self._toaster.show_toast(toast)
        except Exception as e:
            print(f"[NotificationManager] Failed to show toast: {e}")

    def notify_task_update(
        self, message: str, is_focused: bool = False, *,
        event_id=None, task_id=None, notification_type=None, title: str = "Echo",
    ) -> bool:
        """Show a native Echo toast for a background/proactive event without opening ChatWindow."""
        if not config.settings.DESKTOP_NOTIFICATIONS_ENABLED or is_focused:
            return False
        try:
            toast = Toast()
            toast.audio = ToastAudio(silent=True)
            toast.text_fields = [str(title or "Echo")[:80] or "Echo", message[:180]]
            activation_payload = self._activation_payload(event_id, task_id, notification_type)
            # This callback stays in the already-running Echo process. Do not
            # set a protocol launch action, which could start a second process.
            toast.on_activated = lambda _args, payload=activation_payload: self._queue_activation(payload)
            self._toaster.show_toast(toast)
            return True
        except Exception as e:
            print(f"[NotificationManager] Failed to show task toast: {e}")
            return False

# Global singleton
notification_manager = NotificationManager()
