"""
brain/presence/ui_spec.py

Structured UI specification system for Generative UI.

The backend produces UISpec objects that tell the frontend HOW to render
a response, instead of always producing plain chat text.

All rendering decisions are made deterministically by the backend.
The frontend renders predefined components from structured data — never
arbitrary LLM-generated HTML/JS/CSS.
"""

from enum import Enum
from typing import Optional, List, Dict, Any
import time


class PresentationMode(Enum):
    """How the frontend should render this response."""
    QUICK_REPLY = "quick_reply"          # Very short answer. Minimal compact interaction.
    FOCUSED_REPLY = "focused_reply"      # Normal conversational answer. Ephemeral surface.
    ACTION_PROGRESS = "action_progress"  # Echo is executing something. Dock remains visible.
    PROACTIVE_MESSAGE = "proactive_message" # Echo initiated communication.
    ACTION_PROPOSAL = "action_proposal"  # Proposal with action buttons.
    INPUT_REQUEST = "input_request"      # Question requiring immediate input.
    TASK_OVERVIEW = "task_overview"      # Multi-task summary


class UIAction:
    """A single action button in a proposal or choice."""
    __slots__ = ("id", "label", "style", "consequential")

    def __init__(self, id: str, label: str, style: str = "default",
                 consequential: bool = False):
        self.id = id
        self.label = label
        self.style = style            # "default", "primary", "danger", "muted"
        self.consequential = consequential  # Requires extra confirmation?

    def to_dict(self) -> dict:
        return {
            "id": self.id,
            "label": self.label,
            "style": self.style,
            "consequential": self.consequential,
        }


class UISpec:
    """
    A structured UI specification that the frontend renders.

    The backend builds this object. The frontend receives it as JSON
    and renders a predefined component — never arbitrary markup.
    """

    def __init__(self, mode: PresentationMode, *,
                 title: str = "",
                 summary: str = "",
                 body: str = "",
                 actions: Optional[List[UIAction]] = None,
                 tasks: Optional[List[Dict[str, Any]]] = None,
                 metadata: Optional[Dict[str, Any]] = None,
                 auto_dismiss_seconds: int = 0,
                 source: str = "brain"):
        self.mode = mode
        self.title = title
        self.summary = summary
        self.body = body
        self.actions = actions or []
        self.tasks = tasks or []
        self.metadata = metadata or {}
        self.auto_dismiss_seconds = auto_dismiss_seconds
        self.source = source
        self.created_at = time.time()

    def to_dict(self) -> dict:
        return {
            "mode": self.mode.value,
            "title": self.title,
            "summary": self.summary,
            "body": self.body,
            "actions": [a.to_dict() for a in self.actions],
            "tasks": self.tasks,
            "metadata": self.metadata,
            "auto_dismiss_seconds": self.auto_dismiss_seconds,
            "source": self.source,
            "created_at": self.created_at,
        }

    @staticmethod
    def focused_reply(body: str, source: str = "brain") -> "UISpec":
        """Shortcut for a normal conversational reply."""
        return UISpec(PresentationMode.FOCUSED_REPLY, body=body, source=source)

    @staticmethod
    def quick_reply(title: str, summary: str = "") -> "UISpec":
        """Shortcut for a very short, compact response."""
        # Auto dismisses in 5 seconds per Phase 13 smart dismissal
        return UISpec(PresentationMode.QUICK_REPLY, title=title, summary=summary,
                      auto_dismiss_seconds=5)

    @staticmethod
    def action_progress(title: str, summary: str = "") -> "UISpec":
        """Shortcut for task progress, keeps dock open."""
        return UISpec(PresentationMode.ACTION_PROGRESS, title=title, summary=summary)

    @staticmethod
    def proactive_message(title: str, summary: str, body: str = "", priority: str = "NORMAL") -> "UISpec":
        """Shortcut for proactive communication from Echo."""
        return UISpec(PresentationMode.PROACTIVE_MESSAGE, title=title,
                      summary=summary, body=body, metadata={"priority": priority})

    @staticmethod
    def proposal(title: str, summary: str, actions: List[UIAction],
                 source: str = "brain") -> "UISpec":
        """Shortcut for an action proposal."""
        return UISpec(PresentationMode.ACTION_PROPOSAL, title=title,
                      summary=summary, actions=actions, source=source)

    @staticmethod
    def input_request(title: str, options: List[UIAction]) -> "UISpec":
        """Shortcut for requesting missing information or choice."""
        return UISpec(PresentationMode.INPUT_REQUEST, title=title, actions=options)

    @staticmethod
    def task_overview(tasks: List[Dict[str, Any]]) -> "UISpec":
        """Shortcut for multi-task overview."""
        return UISpec(PresentationMode.TASK_OVERVIEW,
                      title=f"{len(tasks)} things in progress",
                      tasks=tasks)
