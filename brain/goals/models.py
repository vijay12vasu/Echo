from dataclasses import dataclass


@dataclass
class Goal:

    name: str

    priority: int

    deadline: str | None = None

    keywords: list[str] | None = None

    active: bool = True