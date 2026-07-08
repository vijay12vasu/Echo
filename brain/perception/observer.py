from brain.perception.active_window import get_active_window
from brain.perception.battery import get_battery
from brain.perception.clipboard import get_clipboard
from brain.perception.browser import get_browser
from brain.perception.all_windows import get_all_windows

from brain.perception.vscode import VSCodeObserver


class Observer:

    def __init__(self):

        self.vscode = VSCodeObserver()

    def observe(self):

        context = {

            "current_window": get_active_window(),

            "all_windows": get_all_windows(),

            "battery": get_battery(),

            "clipboard": get_clipboard(),

            "browser": get_browser()

        }

        context["vscode"] = self.vscode.observe(context)

        return context