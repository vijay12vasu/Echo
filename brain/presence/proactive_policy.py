"""Deterministic event priorities and user-facing text for proactive Echo."""

from enum import Enum, IntEnum


class EventType(str, Enum):
    ECHO_READY = "echo_ready"
    TASK_STARTED = "task_started"
    TASK_PROGRESS = "task_progress"
    TASK_CONFIRMATION_REQUIRED = "task_waiting_confirmation"
    TASK_COMPLETED = "task_completed"
    TASK_FAILED = "task_failed"
    TASK_CANCELLED = "task_cancelled"
    NETWORK_CHANGED = "network_changed"
    BATTERY_CHANGED = "battery_changed"
    STORAGE_WARNING = "storage_warning"
    PROCESS_WARNING = "process_warning"
    REMINDER_DUE = "reminder_due"
    SYSTEM_WARNING = "system_warning"
    PROACTIVE_CONVERSATION = "proactive_conversation"


class ProactivePriority(IntEnum):
    URGENT = 0
    IMPORTANT = 1
    NORMAL = 2
    LOW_PRIORITY = 3
    SILENT = 4


_TASK_EVENT_TYPES = {
    EventType.TASK_STARTED.value,
    EventType.TASK_PROGRESS.value,
    EventType.TASK_CONFIRMATION_REQUIRED.value,
    EventType.TASK_COMPLETED.value,
    EventType.TASK_FAILED.value,
    EventType.TASK_CANCELLED.value,
    "task_blocked",
    "task_input_required",
}


def effective_event_type(event):
    """Resolve legacy task_progress wrappers to their underlying lifecycle event."""
    event_type = str(getattr(event, "type", ""))
    if event_type == EventType.TASK_PROGRESS.value:
        nested = str(getattr(event, "data", {}).get("event", ""))
        if nested in _TASK_EVENT_TYPES:
            return nested
    return event_type


def classify_event(event):
    """Set deterministic importance and message fields; never invokes an LLM."""
    event_type = effective_event_type(event)
    data = getattr(event, "data", {}) or {}
    message = ""
    attention = False
    requires_input = bool(getattr(event, "requires_user_input", False) or data.get("requires_user_input"))

    if event_type == EventType.ECHO_READY.value:
        priority, message = ProactivePriority.NORMAL, "Echo is ready."
    elif event_type == EventType.TASK_STARTED.value:
        priority = ProactivePriority.NORMAL
        task = str(data.get("task", "your task"))[:180]
        message = f"Echo is working on your task: {task}."
    elif event_type == EventType.TASK_CONFIRMATION_REQUIRED.value or event_type in ("task_blocked", "task_input_required"):
        priority, attention = ProactivePriority.IMPORTANT, True
        requires_input = True
        detail = str(data.get("detail", ""))[:240]
        if not detail:
            steps = data.get("steps") or []
            active_step = next((step for step in steps if step.get("status") in ("active", "running", "pending")), None)
            if active_step:
                detail = str(active_step.get("text") or active_step.get("description") or "")[:240]
        message = "I need your confirmation before I continue. Do you want me to proceed?"
        if detail:
            message += f"\n{detail}"
    elif event_type == EventType.TASK_COMPLETED.value:
        priority = ProactivePriority.NORMAL
        task = str(data.get("task", "your task"))[:150]
        result = str(data.get("result_summary", "")).strip()
        message = f"Done. {result[:220]}" if result else f"Your task is complete: {task}."
    elif event_type == EventType.TASK_FAILED.value:
        priority, attention = ProactivePriority.IMPORTANT, False
        error = str(data.get("error", data.get("result_summary", "")))[:220]
        message = "Your task failed."
        if error:
            message += f" {error}"
    elif event_type == EventType.TASK_CANCELLED.value:
        priority, message = ProactivePriority.LOW_PRIORITY, "Your task was cancelled."
    elif event_type == EventType.NETWORK_CHANGED.value:
        if data.get("internet_task_active"):
            priority, attention = ProactivePriority.IMPORTANT, True
        else:
            priority = ProactivePriority.NORMAL
        message = "Internet connection restored." if data.get("online") else "You're offline. Local Echo features are still available."
    elif event_type == EventType.BATTERY_CHANGED.value:
        percent = data.get("percent")
        if isinstance(percent, (int, float)) and percent <= 20:
            priority, attention = ProactivePriority.IMPORTANT, True
            message = f"Battery is low at {int(percent)}%."
        else:
            priority = ProactivePriority.SILENT
    elif event_type == EventType.STORAGE_WARNING.value:
        priority, attention = ProactivePriority.IMPORTANT, True
        drive = str(data.get("drive", "C:"))[:8]
        free_gb = data.get("free_gb")
        if isinstance(free_gb, (int, float)):
            message = f"{drive} drive storage is getting low: {free_gb:.1f} GB free."
        else:
            message = f"{drive} drive storage is getting low."
    elif event_type == EventType.REMINDER_DUE.value:
        priority = ProactivePriority.NORMAL
        message = f"Reminder: {str(data.get('message', 'your scheduled task is due'))[:220]}"
    elif event_type == EventType.SYSTEM_WARNING.value:
        if data.get("critical"):
            priority, attention = ProactivePriority.URGENT, True
            message = str(data.get("message", "A critical system condition needs your attention."))[:240]
        else:
            priority, message = ProactivePriority.SILENT, ""
    elif event_type == EventType.PROCESS_WARNING.value:
        # Process fluctuations are silent until an upstream detector explicitly
        # marks a persistent severe failure.
        if data.get("persistent") and data.get("severe"):
            priority, attention = ProactivePriority.IMPORTANT, True
            message = str(data.get("message", "An important process has failed."))[:240]
        else:
            priority = ProactivePriority.SILENT
    elif event_type == EventType.PROACTIVE_CONVERSATION.value:
        priority = ProactivePriority.NORMAL
        message = str(data.get("message", getattr(event, "message", "")))
        attention = True
        requires_input = True
    else:
        priority = ProactivePriority(max(0, min(4, int(getattr(event, "priority", ProactivePriority.NORMAL)))))
        message = str(data.get("message", ""))[:240]

    # Routine progress updates are never broadcast as individual messages.
    if str(getattr(event, "type", "")) == EventType.TASK_PROGRESS.value:
        priority, message, attention = ProactivePriority.SILENT, "", False

    if requires_input and not message and str(getattr(event, "type", "")) != EventType.TASK_PROGRESS.value:
        priority, attention = ProactivePriority.IMPORTANT, True
        message = "I need your input before I can continue. What would you like me to do?"

    event.priority = int(priority)
    event.requires_user_attention = attention
    event.requires_user_input = requires_input
    if message:
        event.message = message
    return priority, message
