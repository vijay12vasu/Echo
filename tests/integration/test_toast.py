import sys
import os
sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), '../..')))
"""
test_toast.py - standalone check for windows-toasts, BEFORE wiring
this into the real reminder flow in interfaces/tray.py.

Two things this needs to prove:
1. Does the notification show as "Echo" (or similar), not "python"?
2. Does clicking the notification actually fire on_activated?

Disposable, same status as your other test_*.py scripts.

Run with:
    pip install windows-toasts
    python test_toast.py
"""

from windows_toasts import WindowsToaster, Toast


if __name__ == "__main__":
    def on_click(activated_event_args):
        print("[test_toast] Notification was CLICKED - this is where 'open the chat window' would go.")


    toaster = WindowsToaster("Echo")

    toast = Toast()
    toast.text_fields = ["Echo Reminder", "This is a test reminder message."]
    toast.on_activated = on_click

    toaster.show_toast(toast)

    print("[test_toast] Toast sent - check your notification (Action Center / top-right corner).")
    print("[test_toast] Click it, then check this console for the click confirmation.")

    input("Press Enter to exit once you've tested clicking it...\n")
