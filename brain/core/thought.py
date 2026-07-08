"""
Echo Internal Thought System

Stores what Echo is thinking right now.
"""

from dataclasses import dataclass, field
from datetime import datetime
from typing import List


@dataclass
class Thought:

    message: str
    source: str = "system"
    priority: int = 1
    created_at: datetime = field(default_factory=datetime.now)


class ThoughtEngine:

    def __init__(self):

        self.current: Thought | None = None
        self.history: List[Thought] = []

    def think(self, message: str, source="system", priority=1):

        thought = Thought(
            message=message,
            source=source,
            priority=priority
        )

        self.current = thought
        self.history.append(thought)

        print(f"[THOUGHT] {message}")

        return thought

    def latest(self):

        return self.current

    def last(self, n=10):

        return self.history[-n:]

    def clear(self):

        self.current = None

    def count(self):

        return len(self.history)