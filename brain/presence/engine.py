"""
brain/presence/engine.py

Central Presence Engine — coordinates event bus, state machine,
and presentation routing.

This is the single integration point that connects Echo's subsystems
(orchestrator, router, tools) to the UI layer (Dynamic Surface,
notifications, chat).

No LLM calls. All decisions are deterministic.
"""

import time
import threading
from typing import Callable, Optional, Dict, Any

from brain.presence.event_bus import PresenceEventBus, PresenceEvent
from brain.presence.state import PresenceStateMachine, PresenceState
from brain.presence.proactive_policy import (
    EventType, ProactivePriority, classify_event, effective_event_type,
)
from brain.presence.interaction_policy import (
    DeferredProactiveQueue, InteractionMode, ProactiveInteractionPolicy,
    UserInteractionState,
)


class PresenceEngine:
    """
    Central coordinator for Echo's presence system.
    
    Responsibilities:
    1. Subscribe to the event bus
    2. Update the state machine based on events
    3. Evaluate interruption decisions (deterministic)
    4. Route presentation to the appropriate channel
    
    Usage:
        engine = PresenceEngine.get_instance()
        engine.on_surface_update = lambda state, data: push_to_js(state, data)
        engine.on_toast = lambda event: show_notification(event)
    """
    
    _instance = None
    _instance_lock = threading.Lock()
    
    # Suppress identical toasts within this window
    TOAST_DEDUP_SECONDS = 60.0
    
    def __new__(cls):
        with cls._instance_lock:
            if cls._instance is None:
                cls._instance = super().__new__(cls)
                cls._instance._init()
            return cls._instance
    
    def _init(self):
        self.bus = PresenceEventBus()
        self.state_machine = PresenceStateMachine()
        
        # Presentation callbacks (set by ChatWindow)
        self.on_surface_update: Optional[Callable] = None   # (state, data) -> None
        self.on_toast: Optional[Callable] = None             # (event) -> None
        self.on_progress: Optional[Callable] = None          # (event_data) -> None  (legacy compat)
        self.on_proactive_message: Optional[Callable] = None  # (event, message) -> None
        self.on_chat_message: Optional[Callable] = None  # (event, message) -> None; GUI bridge owns thread marshalling
        self.event_memory = None
        self.intention_memory = None
        
        # Window visibility (updated by ChatWindow)
        self._window_visible = False
        self._interaction_lock = threading.RLock()
        self._interaction_state = UserInteractionState.AVAILABLE
        self._deferred = DeferredProactiveQueue()
        self._recent_deliveries = {}
        self._delivery_cooldown_seconds = 120.0
        
        # Toast dedup
        self._recent_toasts: list = []
        self._toast_lock = threading.Lock()
        
        self._thinking_timer: Optional[threading.Timer] = None
        self._thinking_threshold = 0.8
        self._thinking_generation = 0
        
        # Subscribe to all events
        self.bus.subscribe("*", self._on_event)
        
        # Forward state machine changes to surface
        self.state_machine.on_state_change = self._on_state_change
    
    @property
    def state(self) -> PresenceState:
        return self.state_machine.state
    
    def set_window_visible(self, visible: bool):
        """Called by ChatWindow when visibility changes."""
        with self._interaction_lock:
            self._window_visible = bool(visible)
            if visible:
                self._interaction_state = UserInteractionState.CHAT_ACTIVE
            elif self._interaction_state == UserInteractionState.CHAT_ACTIVE:
                self._interaction_state = UserInteractionState.AVAILABLE

    def set_user_interaction_state(self, state):
        """Publish a lightweight UI/OS interaction snapshot from the controller."""
        try:
            state = state if isinstance(state, UserInteractionState) else UserInteractionState(str(state))
        except ValueError:
            state = UserInteractionState.AVAILABLE
        with self._interaction_lock:
            self._interaction_state = state
        if state in (UserInteractionState.AVAILABLE, UserInteractionState.CHAT_ACTIVE):
            self.flush_deferred()

    @property
    def user_interaction_state(self):
        with self._interaction_lock:
            return self._interaction_state

    def flush_deferred(self):
        """Deliver at most one useful queued message when interaction is safe."""
        if self.user_interaction_state not in (UserInteractionState.AVAILABLE, UserInteractionState.CHAT_ACTIVE):
            return False
        item = self._deferred.pop_next()
        if not item:
            return False
        event, message = item
        self._deliver_chat(event, message)
        return True
    
    def emit(self, event: PresenceEvent):
        """Convenience: emit an event into the bus."""
        self.bus.emit(event)

    def set_event_memory(self, event_memory):
        """Attach the existing bounded event-memory store."""
        self.event_memory = event_memory
    
    # ------------------------------------------------------------------
    # Event Handling
    # ------------------------------------------------------------------
    
    def _on_event(self, event: PresenceEvent):
        """Process every event from the bus."""
        if event.expires_at is not None and event.expires_at <= time.time():
            return

        priority, message = classify_event(event)
        if effective_event_type(event) == EventType.TASK_CANCELLED.value:
            data = event.data if isinstance(event.data, dict) else {}
            self._deferred.cancel_task(data.get("task_id") or data.get("run_id"))
        if effective_event_type(event) == EventType.TASK_COMPLETED.value and self.intention_memory:
            try:
                follow_up = self.intention_memory.consume_after_task()
                if follow_up:
                    message = f"You mentioned wanting to {follow_up}. Would you like me to help with that?"
                    event.message = message
                    event.requires_user_input = True
            except Exception as exc:
                print(f"[PresenceEngine] Intention lookup failed: {type(exc).__name__}")

        # 1. Update state machine
        self._update_state(event)
        
        # 2. Route legacy progress events (backward compat)
        if event.type == "task_progress" and self.on_progress:
            try:
                self.on_progress(event.data)
            except Exception:
                pass
        
        # 3. Evaluate presentation
        assessment = self._assess_interaction(event)
        # Policy classification runs again for a standalone assessment; restore
        # any enriched conversational wording before history and toast delivery.
        if message:
            event.message = message
        event.delivery_mode = assessment.mode.value
        event.cooldown_seconds = self._delivery_cooldown_seconds
        event.delivered = assessment.mode != InteractionMode.SILENT
        event.delivery_state = "deferred" if assessment.defer else (
            "queued_to_ui" if assessment.mode == InteractionMode.CHAT_REQUIRED
            else ("notification_requested" if assessment.mode in (
                InteractionMode.NOTIFICATION, InteractionMode.CHAT_REQUIRED_AND_NOTIFICATION
            ) else "silent")
        )
        if assessment.defer:
            self._deferred.add(event, message, assessment)
        self._present(assessment.mode, event, message, defer=assessment.defer)
        storable_types = {
            EventType.TASK_COMPLETED.value, EventType.REMINDER_DUE.value,
            EventType.TASK_CANCELLED.value, EventType.ECHO_READY.value,
            EventType.NETWORK_CHANGED.value,
        }
        if message and (int(priority) <= int(ProactivePriority.IMPORTANT)
                        or effective_event_type(event) in storable_types):
            self._store_important_event(event, message)

    def _assess_interaction(self, event):
        now = time.time()
        key = self._deferred.key(event)
        with self._interaction_lock:
            expired = [entry for entry, ts in self._recent_deliveries.items()
                       if now - ts >= self._delivery_cooldown_seconds]
            for entry in expired:
                self._recent_deliveries.pop(entry, None)
            duplicate = event.event_id in self._recent_deliveries
            cooldown = key in self._recent_deliveries
        return ProactiveInteractionPolicy.assess(
            event, self.user_interaction_state, duplicate=duplicate, cooldown=cooldown,
        )

    def _store_important_event(self, event, message):
        if not self.event_memory:
            return
        try:
            self.event_memory.add_proactive_event(event, message)
        except Exception as exc:
            print(f"[PresenceEngine] Event memory write failed: {type(exc).__name__}")
    
    def _update_state(self, event: PresenceEvent):
        """Map events to state transitions."""
        event_type = event.type
        data = event.data
        
        # Clear any pending thinking timer if a new event arrives
        if self._thinking_timer:
            self._thinking_timer.cancel()
            self._thinking_timer = None
            
        # Any new event bumps the generation, rendering stale timers invalid
        self._thinking_generation += 1
        current_generation = self._thinking_generation
        
        if event_type == "status_thinking":
            def _commit_thinking(gen: int):
                if self._thinking_generation != gen:
                    return
                # Also double check state machine is not already past thinking
                if self.state_machine.state in (PresenceState.WORKING, PresenceState.COMPLETED):
                    return
                    
                self.state_machine.transition(PresenceState.THINKING, {
                    "provider": data.get("provider", ""),
                    "text": data.get("text", "Thinking..."),
                })
            
            import threading
            self._thinking_timer = threading.Timer(self._thinking_threshold, _commit_thinking, args=[current_generation])
            self._thinking_timer.start()
            return
        
        elif event_type == "status_idle":
            self.state_machine.transition(PresenceState.IDLE)
        
        elif event_type == "task_started":
            self.state_machine.increment_tasks()
            self.state_machine.transition(PresenceState.WORKING, {
                "task": data.get("task", "Working..."),
                "run_id": data.get("run_id", ""),
            })
        
        elif event_type == "task_completed":
            self.state_machine.transition(PresenceState.COMPLETED, {
                "task": data.get("task", "Task completed"),
            })
            
        elif event_type == "task_failed":
            self.state_machine.decrement_tasks()
            self.state_machine.transition(PresenceState.NEEDS_ATTENTION, {
                "task": data.get("task", "Task failed"),
                "error": data.get("error", ""),
            })
            
        elif event_type in ("task_waiting_confirmation", "task_blocked", "task_input_required"):
            self.state_machine.transition(PresenceState.WAITING_FOR_USER, {
                "task": data.get("task", ""),
            })

        elif event_type == EventType.TASK_CANCELLED.value:
            self.state_machine.transition(PresenceState.IDLE)
            
        elif event_type == "task_progress":
            task_event = data.get("event", "")
            if task_event in ("task_completed", "task_failed", "task_cancelled", "task_waiting_confirmation"):
                # The matching canonical lifecycle event updates the state
                # once; this coalesced wrapper only carries task progress.
                return
            elif task_event == "task_paused":
                self.state_machine.transition(PresenceState.PAUSED, {
                    "task": data.get("task", ""),
                })
            elif task_event == "task_resumed":
                self.state_machine.transition(PresenceState.WORKING, {
                    "task": data.get("task", ""),
                    "can_pause": True
                })
            elif task_event == "task_recovery":
                self.state_machine.transition(PresenceState.RECOVERING, {
                    "task": data.get("task", ""),
                })
            else:
                steps = data.get("steps", [])
                current_step = ""
                progress = 0
                if steps:
                    total = len(steps)
                    completed = sum(1 for s in steps if s.get("status") in ("completed", "success", "skipped"))
                    progress = int((completed / total) * 100)
                    active = [s for s in steps if s.get("status") in ("running", "pending", "working")]
                    if active:
                        current_step = active[0].get("desc", "")
                    elif completed > 0:
                        current_step = f"{completed}/{total} steps complete"

                self.state_machine.transition(PresenceState.WORKING, {
                    "task": data.get("task", "Working..."),
                    "step": current_step,
                    "progress": progress,
                    "can_pause": True
                })
        
        elif event_type == "user_interacting":
            self.state_machine.transition(PresenceState.LISTENING)
        
        elif event_type == "reminder_fired":
            self.state_machine.transition(PresenceState.NEEDS_ATTENTION, {
                "text": data.get("message", "Reminder"),
            })
    
    def _evaluate_presentation(self, event: PresenceEvent) -> str:
        """Compatibility wrapper around the authoritative interaction policy."""
        return self._assess_interaction(event).mode
    
    def _present(self, channel: str, event: PresenceEvent, message="", defer=False):
        """Route event to the appropriate presentation channel."""
        if channel == InteractionMode.CHAT_REQUIRED and not defer and message:
            self._deliver_chat(event, message)
        # CHAT_REQUIRED_AND_NOTIFICATION waits for a notification click to
        # open Echo and present the pending question.
        if channel in (InteractionMode.NOTIFICATION, InteractionMode.CHAT_REQUIRED_AND_NOTIFICATION):
            self._push_toast(event)

    def _deliver_chat(self, event, message):
        callback = self.on_chat_message
        if callback:
            try:
                callback(event, message)
            except Exception as exc:
                print(f"[PresenceEngine] Chat delivery failed: {type(exc).__name__}")
        elif self.on_proactive_message:
            # Compatibility for non-Qt integrations; Echo's Qt app uses the
            # queued normal-assistant-message signal above.
            try:
                self.on_proactive_message(event, message)
            except Exception as exc:
                print(f"[PresenceEngine] In-app event routing failed: {type(exc).__name__}")
        now = time.time()
        with self._interaction_lock:
            self._recent_deliveries[event.event_id] = now
            self._recent_deliveries[self._deferred.key(event)] = now
    
    def _push_surface(self):
        """Push current state to the Dynamic Surface UI."""
        if self.on_surface_update:
            try:
                snapshot = self.state_machine.snapshot()
                self.on_surface_update(snapshot["state"], snapshot["data"])
            except Exception as e:
                print(f"[PresenceEngine] Surface update error: {e}")
    
    def _push_toast(self, event: PresenceEvent):
        """Show a Windows toast notification, with dedup."""
        if not self.on_toast:
            return
        
        # Dedup check
        now = time.time()
        toast_key = (
            effective_event_type(event), event.source,
            event.deduplication_key or str(event.data.get("task_id", event.data.get("task", ""))),
        )
        
        with self._toast_lock:
            self._recent_toasts = [
                (ts, key) for ts, key in self._recent_toasts
                if now - ts < self.TOAST_DEDUP_SECONDS
            ]
            
            for ts, key in self._recent_toasts:
                if key == toast_key:
                    return  # Suppress duplicate
            
            self._recent_toasts.append((now, toast_key))
        
        try:
            self.on_toast(event)
        except Exception as e:
            print(f"[PresenceEngine] Toast error: {e}")
        with self._interaction_lock:
            now = time.time()
            self._recent_deliveries[event.event_id] = now
            self._recent_deliveries[self._deferred.key(event)] = now
    
    # ------------------------------------------------------------------
    # State Change Handler
    # ------------------------------------------------------------------
    
    def _on_state_change(self, old_state: PresenceState, new_state: PresenceState, data: dict):
        """Called by the state machine on every transition. Always update surface."""
        self._push_surface()
    
    @classmethod
    def reset_instance(cls):
        """Reset the singleton (for testing only)."""
        with cls._instance_lock:
            cls._instance = None
        PresenceEventBus.reset_instance()
