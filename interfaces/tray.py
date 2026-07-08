"""
System tray icon for Echo - the small icon near the clock that lets
Echo run continuously in the background, with the chat window hidden
until you actually want it.

Uses pystray for the icon itself, and Pillow just to draw a simple
icon image in code - no separate image file needs to ship with the
project.
"""

import threading

from PIL import Image, ImageDraw
import pystray
import keyboard

from interfaces.chat import ChatWindow


HOTKEY = "ctrl+space"


def _create_icon_image():
    """Draw a simple round "E" icon in code."""

    size = 64

    image = Image.new("RGB", (size, size), "white")
    draw = ImageDraw.Draw(image)

    draw.ellipse((4, 4, size - 4, size - 4), fill="#4A90D9")
    draw.text((size // 2 - 6, size // 2 - 10), "E", fill="white")

    return image


class TrayApp:
    """Wraps the chat window with a tray icon, so Echo can sit quietly
    in the background and still speak up on its own via tray
    notifications, plus be summoned instantly with a hotkey.
    """

    def __init__(self):

        self.chat_window = ChatWindow()

        self.chat_window.on_unprompted = self._on_unprompted
        self.chat_window.on_reminder = self._on_reminder

        self.chat_window.window.protocol("WM_DELETE_WINDOW", self._hide_window)

        self.chat_window.window.withdraw()

        self.icon = pystray.Icon(
            "echoAI",
            icon=_create_icon_image(),
            title="Echo",
            menu=pystray.Menu(
                pystray.MenuItem("Open Echo", self._show_window, default=True),
                pystray.MenuItem("Exit", self._exit)
            )
        )

        keyboard.add_hotkey(HOTKEY, self._hotkey_pressed)

    def _restore_window(self):
        """Brings the window to front and gives it focus, whether it
        was hidden (withdrawn) or minimized (iconic).

        deiconify() alone doesn't reliably un-minimize on Windows -
        state('normal') forces it out of the iconic state properly.
        Windows also blocks apps from stealing foreground focus outright
        (foreground lock) - toggling -topmost on then off is the
        standard workaround, briefly forcing this window above
        everything else so focus_force() actually sticks.
        """

        window = self.chat_window.window

        window.deiconify()
        window.state("normal")
        window.attributes("-topmost", True)
        window.lift()
        window.focus_force()
        window.attributes("-topmost", False)

    def _hotkey_pressed(self):

        # keyboard's hook runs on its own thread - hand this back to
        # Tkinter's main thread, same rule as every other cross-thread
        # callback in this file.
        self.chat_window.window.after(0, self._restore_window)

    def _show_window(self, icon=None, item=None):

        self.chat_window.window.after(0, self._restore_window)

    def _hide_window(self):

        self.chat_window.window.withdraw()
        self.chat_window.clear_display()

    def _on_unprompted(self, message: str):

        if self.chat_window.window.state() == "withdrawn":

            try:
                self.icon.notify(message, "Echo")
            except Exception:
                pass

    def _on_reminder(self, message: str):

        try:
            self.icon.notify(message, "Echo Reminder")
        except Exception:
            pass

    def _exit(self, icon=None, item=None):

        keyboard.remove_hotkey(HOTKEY)
        self.chat_window.stop()
        self.icon.stop()
        self.chat_window.window.after(0, self.chat_window.window.destroy)

    def run(self):

        threading.Thread(target=self.icon.run, daemon=True).start()

        self.chat_window.window.mainloop()