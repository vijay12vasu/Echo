"""
Echo's graphical chat window - a real window instead of a black
terminal. This is step 1 toward Echo running in the background with no
console at all: everything else (tray icon, auto-start, notifications)
needs somewhere to open into, and this is that somewhere.

Uses Tkinter because it's built into Python already - no extra install,
which matters on a laptop that's already doing a lot of work without a
graphics card.
"""

import threading
import time
import tkinter as tk
from tkinter import scrolledtext

from brain.brain import Brain
from execution.reminders import reminder_manager


class ChatWindow:

    MIN_THINKING_DISPLAY_SECONDS = 0.6

    # How often the background watcher checks whether Echo has
    # something to say on its own. Same idea as heartbeat.py's CLI
    # watcher, just feeding a window instead of a terminal.
    CHECK_INTERVAL_SECONDS = 15

    def __init__(self):

        self.brain = Brain()

        self.window = tk.Tk()
        self.window.title("Echo")
        self.window.geometry("500x600")

        self._spinner_active = False
        self._spinner_frame = 0
        self._stop_event = threading.Event()

        # on_unprompted: for check_in() messages only - casual,
        # ambient chatter, so the tray only notifies if the window is
        # hidden (no point popping a notification for something
        # already visible on screen).
        self.on_unprompted = None

        # on_reminder: for reminders you explicitly scheduled. These
        # are time-sensitive and something you asked for, so they
        # should always notify, window open or not - different rule
        # on purpose, not an oversight.
        self.on_reminder = None

        self._build_widgets()

        self._append("Echo", "Hi, I'm here. What are you working on?")

        threading.Thread(target=self._watch, daemon=True).start()

        reminder_manager.notify = self._on_reminder_fired

    def _build_widgets(self):

        self.history = scrolledtext.ScrolledText(
            self.window,
            wrap=tk.WORD,
            state="disabled",
            font=("Segoe UI", 10)
        )
        self.history.pack(padx=10, pady=(10, 0), fill=tk.BOTH, expand=True)

        self.status_label = tk.Label(
            self.window,
            text="",
            font=("Segoe UI", 9, "italic"),
            fg="gray",
            anchor="w"
        )
        self.status_label.pack(padx=10, fill=tk.X)

        bottom = tk.Frame(self.window)
        bottom.pack(padx=10, pady=10, fill=tk.X)

        self.entry = tk.Entry(bottom, font=("Segoe UI", 10))
        self.entry.pack(side=tk.LEFT, fill=tk.X, expand=True)
        self.entry.bind("<Return>", lambda event: self._send())
        self.entry.focus()

        self.send_button = tk.Button(bottom, text="Send", command=self._send)
        self.send_button.pack(side=tk.LEFT, padx=(5, 0))

    def _append(self, speaker: str, text: str):

        self.history.config(state="normal")
        self.history.insert(tk.END, f"{speaker}: {text}\n\n")
        self.history.config(state="disabled")
        self.history.see(tk.END)

    def clear_display(self):
        """Wipes the visible chat text only. Echo's actual memory
        (database/conversations.json, loaded fresh by Brain.think() on
        every message) is completely untouched - what's on screen and
        what Echo remembers are two separate things.
        """

        self.history.config(state="normal")
        self.history.delete("1.0", tk.END)
        self.history.config(state="disabled")

        self._append("Echo", "Hi, I'm here. What are you working on?")

    def _send(self):

        message = self.entry.get().strip()

        if not message:
            return

        self.entry.delete(0, tk.END)

        self._append("You", message)

        self.send_button.config(state="disabled")

        self._request_start_time = time.time()
        self._spinner_active = True
        self._animate_status()

        threading.Thread(target=self._get_reply, args=(message,), daemon=True).start()

    def _animate_status(self):

        if not self._spinner_active:
            return

        dots = "." * ((self._spinner_frame % 3) + 1)
        self.status_label.config(text=f"Echo is thinking{dots}")
        self._spinner_frame += 1

        self.window.after(300, self._animate_status)

    def _get_reply(self, message: str):

        try:
            reply = self.brain.think(message)

        except Exception as e:
            reply = f"Something went wrong: {e}"

        elapsed = time.time() - self._request_start_time
        remaining = self.MIN_THINKING_DISPLAY_SECONDS - elapsed

        if remaining > 0:
            time.sleep(remaining)

        self.window.after(0, self._show_reply, reply)

    def _show_reply(self, reply: str):

        self._spinner_active = False
        self.status_label.config(text="")

        self._append("Echo", reply)

        self.send_button.config(state="normal")

    def _watch(self):

        while not self._stop_event.is_set():

            time.sleep(self.CHECK_INTERVAL_SECONDS)

            try:
                message = self.brain.check_in()

            except Exception:
                continue

            if message:
                self.window.after(0, self._handle_unprompted, message)

    def _handle_unprompted(self, message: str):

        self._append("Echo", message)

        if self.on_unprompted:
            self.on_unprompted(message)

    def _on_reminder_fired(self, message: str):
        """Called from ReminderManager's own background thread -
        window.after() hands it back to Tkinter's main thread safely.
        """

        self.window.after(0, self._handle_reminder, message)

    def _handle_reminder(self, message: str):

        self._append("Echo", message)

        if self.on_reminder:
            self.on_reminder(message)

    def stop(self):

        self._stop_event.set()

    def run(self):

        self.window.mainloop()