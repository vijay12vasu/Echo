"""
Echo Runtime State

Controls Echo's current operating mode.
"""

from enum import Enum, auto
from dataclasses import dataclass
from datetime import datetime


class EchoState(Enum):
    BOOTING = auto()
    ACTIVE = auto()
    THINKING = auto()
    FOCUS = auto()
    IDLE = auto()
    DREAM = auto()
    SLEEP = auto()
    SHUTDOWN = auto()


@dataclass
class RuntimeState:
    current: EchoState = EchoState.BOOTING
    previous: EchoState = EchoState.BOOTING
    since: datetime = datetime.now()

    def set(self, new_state: EchoState):
        if new_state == self.current:
            return

        self.previous = self.current
        self.current = new_state
        self.since = datetime.now()

    def is_active(self):
        return self.current == EchoState.ACTIVE

    def is_idle(self):
        return self.current == EchoState.IDLE

    def is_sleeping(self):
        return self.current == EchoState.SLEEP

    def is_dreaming(self):
        return self.current == EchoState.DREAM

    def is_thinking(self):
        return self.current == EchoState.THINKING

    def __str__(self):
        return f"{self.current.name}"