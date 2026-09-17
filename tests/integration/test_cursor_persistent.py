import sys
import os
sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), '../..')))
# test_cursor_persistent.py — verification helper, delete after testing
#
# v2: the first version of this script moved the cursor every ~1.2s
# forever, which is likely what caused the "Python is not responding"
# freeze - window.move() and evaluate_js() get called from a
# background thread while WebView2's own message loop lives on the
# main thread, and hammering that bridge in a tight infinite loop is
# a plausible way to wedge it. This version moves the window ONCE,
# then only ever calls the much lighter set_thinking() afterward
# (a single evaluate_js() call, no window.move() loop) - if it STILL
# freezes, that tells us the hang isn't about call frequency at all,
# which is useful information either way.
#
# Watch the CONSOLE (not just the screen) while this runs - as of
# this version, interfaces/virtual_cursor.py prints a diagnostic line
# for every step of window styling (pywin32 available? HWND found?
# click-through/color-key/region-clip each OK or FAILED and why).
# Copy/paste whatever it prints - that tells us exactly which step is
# failing instead of us guessing from screenshots.
#
# If it freezes again: don't wait on the "Python is not responding"
# dialog - it can hang indefinitely if this really is a thread
# deadlock. Use Task Manager -> find the python.exe running this ->
# End Task, then paste back whatever DID print to the console before
# the freeze.

import time
import threading
import webview

from interfaces.virtual_cursor import VirtualCursorWindow

if __name__ == "__main__":
    print("[test] creating cursor window...", flush=True)
    cursor = VirtualCursorWindow()

    def run():
        time.sleep(1)
        print("[test] moving cursor to (400, 300)...", flush=True)
        cursor.move_to(400, 300)
        time.sleep(2)  # let the move animation finish before doing anything else
        print("[test] cursor placed. Toggling 'thinking' every 3s - watch the screen AND this console.", flush=True)
        while True:
            cursor.set_thinking(True)
            time.sleep(3)
            cursor.set_thinking(False)
            time.sleep(3)

    threading.Thread(target=run, daemon=True).start()
    webview.start(gui="edgechromium")
