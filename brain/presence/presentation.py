"""
brain/presence/presentation.py

Deterministic Presentation Mode Selector.

Decides HOW a response should be presented to the user, using
existing architecture signals (Orchestrator state, Executive Gate,
Presence state, task info). No LLM calls.

This extends — not replaces — the existing PresenceEngine by adding
a response-level decision layer. The PresenceEngine handles real-time
state transitions and surface/toast routing. This module decides the
UISpec mode for a specific response payload.
"""

from typing import Optional, Dict, Any, List

from brain.presence.ui_spec import PresentationMode, UISpec, UIAction


class PresentationSelector:
    """
    Deterministic rules that map response context to a PresentationMode.

    Called by Brain.think() AFTER the response text is generated,
    to wrap it in the appropriate UISpec before sending to the frontend.
    """

    # Response patterns that indicate a proposal / suggestion
    _PROPOSAL_MARKERS = [
        "would you like me to",
        "should i ",
        "i can ",
        "want me to",
        "shall i ",
        "i could ",
        "do you want",
    ]

    _CHOICE_MARKERS = [
        "option a",
        "option b",
        "choose between",
        "which one",
        "pick one",
    ]

    def select(self, *,
               response_text: str,
               orchestrator_state: Optional[str] = None,
               pending_confirmation: bool = False,
               active_task_count: int = 0,
               task_summaries: Optional[List[Dict[str, Any]]] = None,
               is_proactive: bool = False,
               source: str = "brain") -> UISpec:
        """
        Select the appropriate UISpec for this response.

        Args:
            response_text: The generated response body
            orchestrator_state: Current orchestrator status name (e.g. "EXECUTING")
            pending_confirmation: Whether a consequential action is awaiting confirmation
            active_task_count: Number of currently active tasks
            task_summaries: List of {task, status} for task overview
            is_proactive: Whether this is a proactive (Echo-initiated) message
            source: Origin of the response
        """

        # 1. Consequential action confirmation — always ACTION_PROPOSAL
        if pending_confirmation:
            return UISpec.proposal(
                title="Confirm Action",
                summary=response_text,
                actions=[
                    UIAction("confirm", "Do it", style="primary", consequential=True),
                    UIAction("cancel", "Cancel", style="muted"),
                ],
                source=source,
            )

        # 2. Task overview if multiple active tasks and user asked about status
        if active_task_count >= 2 and task_summaries:
            lower = response_text.lower()
            if any(w in lower for w in ["task", "progress", "status", "working on"]):
                summary = f"{len(task_summaries)} active tasks"
                return UISpec.action_progress(title="Status", summary=summary)

        # 3. Proactive messages get PROACTIVE_MESSAGE treatment
        if is_proactive:
            if len(response_text) < 120:
                return UISpec.proactive_message(title="Echo", summary=response_text)
            return UISpec.proactive_message(
                title="Echo",
                summary=response_text[:120] + ("..." if len(response_text) > 120 else ""),
                body=response_text,
            )

        # 4. Check for natural proposal / suggestion patterns
        lower = response_text.lower()
        if any(marker in lower for marker in self._PROPOSAL_MARKERS):
            # Only wrap as proposal if it's short enough to be actionable
            if len(response_text) < 300:
                return UISpec.proposal(
                    title="Suggestion",
                    summary=response_text,
                    actions=[
                        UIAction("yes", "Yes", style="primary"),
                        UIAction("no", "Not now", style="muted"),
                    ],
                    source=source,
                )

        # 5. Check for choice patterns
        if any(marker in lower for marker in self._CHOICE_MARKERS):
            if len(response_text) < 400:
                return UISpec.input_request(
                    title="Choose Option",
                    options=[
                        UIAction("option_a", "Option A", style="primary"),
                        UIAction("option_b", "Option B", style="default"),
                    ],
                )

        # 6. Short status-like responses during task execution
        if orchestrator_state in ("EXECUTING", "VERIFYING", "REPLANNING", "RECOVERING"):
            if len(response_text) < 80:
                return UISpec.action_progress(title="Working", summary=response_text)

        # 7. Default: normal conversational reply
        if len(response_text) < 100 and not "\n" in response_text:
            return UISpec.quick_reply(title="Echo", summary=response_text)
            
        return UISpec.focused_reply(response_text, source=source)


# Singleton instance
_selector = PresentationSelector()


def select_presentation(**kwargs) -> UISpec:
    """Module-level convenience function."""
    return _selector.select(**kwargs)
