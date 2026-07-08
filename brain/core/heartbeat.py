"""
Echo Heartbeat

This loop keeps Echo alive.
"""

import threading
import time

from brain.core.state import RuntimeState, EchoState
from brain.core.thought import ThoughtEngine


class Heartbeat:

    def __init__(self, interval: float = 5.0):

        self.interval = interval

        self.state = RuntimeState()

        self.thoughts = ThoughtEngine()

        self.running = False

        self.thread = None

        self.tick_count = 0

    def start(self):

        if self.running:
            return

        self.running = True

        self.state.set(EchoState.ACTIVE)

        self.thread = threading.Thread(
            target=self._loop,
            daemon=True
        )

        self.thread.start()

        print("❤️ Echo heartbeat started.")

    def stop(self):

        self.running = False

        self.state.set(EchoState.SHUTDOWN)

        print("🛑 Echo heartbeat stopped.")

    def _loop(self):

        while self.running:

            self.tick()

            time.sleep(self.interval)

    def tick(self):

        self.tick_count += 1

        self.state.set(EchoState.THINKING)

        self.thoughts.think(
            f"Heartbeat #{self.tick_count}",
            source="heartbeat"
        )

        self.state.set(EchoState.ACTIVE)

    def status(self):

        return {
            "running": self.running,
            "ticks": self.tick_count,
            "state": str(self.state)
        }
        