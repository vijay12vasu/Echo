"""Deterministic, lightweight policy for proactive delivery."""

from collections import OrderedDict
from dataclasses import dataclass
from enum import Enum
import time

from brain.presence.proactive_policy import EventType, ProactivePriority, classify_event, effective_event_type


class InteractionMode(str, Enum):
    SILENT = "silent"
    NOTIFICATION = "notification"
    CHAT_REQUIRED = "chat_required"
    CHAT_REQUIRED_AND_NOTIFICATION = "chat_required_and_notification"


class UserInteractionState(str, Enum):
    AVAILABLE = "available"
    CHAT_ACTIVE = "chat_active"
    TYPING = "typing"
    BUSY = "busy"
    FULLSCREEN = "fullscreen"
    PRESENTATION = "presentation"
    DEFERRED = "deferred"


@dataclass(frozen=True)
class InteractionAssessment:
    importance: int
    urgency: int
    relevance: int
    actionability: int
    attention_cost: int
    recent_interaction_penalty: int
    duplicate_penalty: int
    cooldown_penalty: int
    score: int
    requires_user_input: bool
    mode: InteractionMode
    defer: bool = False


class ProactiveInteractionPolicy:
    """Small integer rubric: value minus interruption and repetition cost.

    INTERRUPT_SCORE=6 is the minimum post-penalty score for a noncritical
    monitoring notification. Source-classified critical system events are
    notifications regardless of focus; they never open chat without an answer
    requirement.
    """

    INTERRUPT_SCORE = 6

    @staticmethod
    def assess(event, user_state, *, duplicate=False, cooldown=False):
        kind = effective_event_type(event)
        data = getattr(event, "data", {}) or {}
        priority, _ = classify_event(event)
        requires_user_input = bool(getattr(event, "requires_user_input", False)
                                   or data.get("requires_user_input")
                                   or kind in {EventType.TASK_CONFIRMATION_REQUIRED.value,
                                               "task_blocked", "task_input_required"})
        importance = {ProactivePriority.URGENT: 5, ProactivePriority.IMPORTANT: 4,
                      ProactivePriority.NORMAL: 2, ProactivePriority.LOW_PRIORITY: 1,
                      ProactivePriority.SILENT: 0}[priority]
        urgency = 5 if priority == ProactivePriority.URGENT else (3 if priority == ProactivePriority.IMPORTANT else 0)
        actionable = 2 if kind in {EventType.TASK_CONFIRMATION_REQUIRED.value, EventType.TASK_FAILED.value,
                                   EventType.STORAGE_WARNING.value, EventType.BATTERY_CHANGED.value} else 0
        relevance = 4 if data.get("internet_task_active") else (3 if kind in {
            EventType.TASK_COMPLETED.value, EventType.REMINDER_DUE.value,
            EventType.TASK_FAILED.value, EventType.TASK_CONFIRMATION_REQUIRED.value,
            EventType.STORAGE_WARNING.value, EventType.BATTERY_CHANGED.value,
        } else 0)
        attention_cost = 3 if user_state in {UserInteractionState.TYPING, UserInteractionState.BUSY,
                                             UserInteractionState.FULLSCREEN, UserInteractionState.PRESENTATION} else 0
        recent_penalty = 2 if user_state in {UserInteractionState.TYPING, UserInteractionState.BUSY} else 0
        duplicate_penalty = 5 if duplicate else 0
        cooldown_penalty = 4 if cooldown else 0
        base_value = importance + urgency + relevance + actionable
        score = importance + urgency + relevance + actionable - attention_cost - recent_penalty - duplicate_penalty - cooldown_penalty

        unavailable = user_state in {UserInteractionState.AVAILABLE, UserInteractionState.BUSY,
                                     UserInteractionState.FULLSCREEN, UserInteractionState.PRESENTATION,
                                     UserInteractionState.DEFERRED}
        if duplicate or cooldown:
            mode, defer = InteractionMode.SILENT, False
        elif kind == EventType.PROACTIVE_CONVERSATION.value:
            if user_state in {UserInteractionState.TYPING, UserInteractionState.FULLSCREEN, UserInteractionState.PRESENTATION}:
                mode, defer = InteractionMode.CHAT_REQUIRED, True
            else:
                mode, defer = InteractionMode.CHAT_REQUIRED, False
        elif requires_user_input:
            if user_state == UserInteractionState.TYPING:
                mode, defer = InteractionMode.CHAT_REQUIRED, True
            elif unavailable:
                mode, defer = InteractionMode.CHAT_REQUIRED_AND_NOTIFICATION, False
            else:
                mode, defer = InteractionMode.CHAT_REQUIRED, False
        elif importance == 0:
            mode, defer = InteractionMode.SILENT, False
        else:
            informative = kind in {
                EventType.TASK_COMPLETED.value, EventType.TASK_FAILED.value,
                EventType.TASK_CANCELLED.value, EventType.REMINDER_DUE.value,
                EventType.BATTERY_CHANGED.value, EventType.STORAGE_WARNING.value,
                EventType.PROCESS_WARNING.value, EventType.SYSTEM_WARNING.value,
            }
            # Connectivity is silent unless it affects an active internet task.
            if kind == EventType.NETWORK_CHANGED.value:
                informative = bool(data.get("internet_task_active"))
            if informative and (score >= ProactiveInteractionPolicy.INTERRUPT_SCORE
                                or priority == ProactivePriority.URGENT):
                mode, defer = InteractionMode.NOTIFICATION, False
            elif informative and kind in {EventType.TASK_COMPLETED.value, EventType.TASK_FAILED.value,
                                          EventType.TASK_CANCELLED.value, EventType.REMINDER_DUE.value}:
                mode, defer = InteractionMode.NOTIFICATION, False
            else:
                mode, defer = InteractionMode.SILENT, False
        return InteractionAssessment(importance, urgency, relevance, actionable,
                                    attention_cost, recent_penalty, duplicate_penalty,
                                    cooldown_penalty, score, requires_user_input, mode, defer)


class DeferredProactiveQueue:
    """Thread-safe bounded queue with stable-key replacement, expiry and priority ordering."""
    def __init__(self, max_items=20, default_ttl_seconds=24 * 3600, clock=time.time):
        import threading
        self.max_items = max(1, int(max_items))
        self.default_ttl_seconds = max(1.0, float(default_ttl_seconds))
        self.clock = clock
        self._lock = threading.RLock()
        self._items = OrderedDict()

    @staticmethod
    def key(event):
        data = getattr(event, "data", {}) or {}
        return str(getattr(event, "deduplication_key", "") or
                   f"{effective_event_type(event)}:{data.get('task_id') or data.get('run_id') or data.get('task') or data.get('message') or ''}")

    def add(self, event, message, assessment):
        now = self.clock()
        expiry = getattr(event, "expires_at", None) or now + self.default_ttl_seconds
        key = self.key(event)
        with self._lock:
            self._prune_unlocked(now)
            self._items.pop(key, None)
            self._items[key] = (int(getattr(event, "priority", 2)), now, expiry, event, str(message))
            while len(self._items) > self.max_items:
                self._items.popitem(last=False)
        return key

    def pop_next(self):
        now = self.clock()
        with self._lock:
            self._prune_unlocked(now)
            if not self._items:
                return None
            key = max(self._items, key=lambda k: (self._items[k][0] * -1, self._items[k][1]))
            _, _, _, event, message = self._items.pop(key)
            return event, message

    def clear(self):
        with self._lock:
            self._items.clear()

    def cancel_task(self, task_id):
        """Remove deferred task messages when their associated task is cancelled."""
        target = str(task_id or "")
        if not target:
            return 0
        with self._lock:
            matches = [key for key, item in self._items.items()
                       if str((getattr(item[3], "data", {}) or {}).get("task_id") or
                              (getattr(item[3], "data", {}) or {}).get("run_id") or "") == target]
            for key in matches:
                self._items.pop(key, None)
            return len(matches)

    def __len__(self):
        with self._lock:
            self._prune_unlocked(self.clock())
            return len(self._items)

    def _prune_unlocked(self, now):
        for key in [key for key, item in self._items.items() if item[2] <= now]:
            self._items.pop(key, None)
