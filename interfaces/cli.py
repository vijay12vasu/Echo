"""
Command-line presentation helpers - the parts of Echo that are just
about how things look in the terminal, not about what Echo actually
thinks or does.
"""

import sys
import time
import threading
import itertools


class Spinner:
    """Shows a small spinning animation in the terminal while Echo is
    working on a reply, so it's clear the program is busy, not stuck.

    Why this needs a thread: asking Echo for a reply (brain.think())
    blocks everything else until it finishes - nothing else can run at
    the same time, including printing a spinner. A thread lets a second,
    small task (the spinning animation) run alongside the first
    (waiting for Echo), so both appear to happen at once.
    """

    FRAMES = ["|", "/", "-", "\\"]

    def __init__(self, message: str = "Echo is thinking"):
        self.message = message
        self._stop_event = threading.Event()
        self._thread = None

    def start(self) -> None:
        """Start animating the spinner in the background."""

        self._stop_event.clear()

        # daemon=True: if the program exits unexpectedly, this
        # background thread won't keep it hanging open.
        self._thread = threading.Thread(target=self._animate, daemon=True)
        self._thread.start()

    def stop(self) -> None:
        """Stop the spinner and clear it from the current line."""

        self._stop_event.set()

        if self._thread:
            self._thread.join()

        clear_length = len(self.message) + 4
        sys.stdout.write("\r" + " " * clear_length + "\r")
        sys.stdout.flush()

    def _animate(self) -> None:

        for frame in itertools.cycle(self.FRAMES):

            if self._stop_event.is_set():
                break

            sys.stdout.write(f"\r{self.message} {frame}")
            sys.stdout.flush()

            time.sleep(0.2)