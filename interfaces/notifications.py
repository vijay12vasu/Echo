import os
import pygetwindow as gw
from PIL import Image
from windows_toasts import WindowsToaster, Toast, ToastDisplayImage, ToastImagePosition
import config.settings

class NotificationManager:
    """Manages background task completion notifications."""

    def __init__(self):
        self._toaster = WindowsToaster("Echo")

    def notify_response_completed(self, message: str, result: str, on_click=None, is_focused: bool = False):
        """Shows a notification if Echo is not focused and notifications are enabled."""
        if not config.settings.DESKTOP_NOTIFICATIONS_ENABLED:
            return

        # Do not notify if the window is currently focused by the user
        if is_focused:
            return

        try:
            toast = Toast()
            
            # Simple native composition: title + message
            title = "✓ Echo"
            preview = message[:60] + "..." if message and len(message) > 60 else (message or "Task complete")
            toast.text_fields = [title, preview]
            
            if on_click:
                toast.on_activated = lambda args: on_click()
                
            self._toaster.show_toast(toast)
        except Exception as e:
            print(f"[NotificationManager] Failed to show toast: {e}")

# Global singleton
notification_manager = NotificationManager()
