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


class PresentationChannel:
    """Where an event should be presented."""
    SURFACE = "surface"           # Update Dynamic Surface UI
    TOAST = "toast"               # Show Windows toast notification
    SILENT = "silent"             # Log only, visible when user opens Echo
    SURFACE_AND_TOAST = "both"    # Both surface and toast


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
    TOAST_DEDUP_SECONDS = 10.0
    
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
        
        # Window visibility (updated by ChatWindow)
        self._window_visible = False
        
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
        self._window_visible = visible
    
    def emit(self, event: PresenceEvent):
        """Convenience: emit an event into the bus."""
        self.bus.emit(event)
    
    # ------------------------------------------------------------------
    # Event Handling
    # ------------------------------------------------------------------
    
    def _on_event(self, event: PresenceEvent):
        """Process every event from the bus."""
        # 1. Update state machine
        self._update_state(event)
        
        # 2. Route legacy progress events (backward compat)
        if event.type == "task_progress" and self.on_progress:
            try:
                self.on_progress(event.data)
            except Exception:
                pass
        
        # 3. Evaluate presentation
        channel = self._evaluate_presentation(event)
        self._present(channel, event)
    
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
            self.state_machine.decrement_tasks()
            self.state_machine.transition(PresenceState.COMPLETED, {
                "task": data.get("task", "Task completed"),
            })
            
        elif event_type == "task_failed":
            self.state_machine.decrement_tasks()
            self.state_machine.transition(PresenceState.NEEDS_ATTENTION, {
                "task": data.get("task", "Task failed"),
                "error": data.get("error", ""),
            })
            
        elif event_type in ("task_blocked", "task_input_required"):
            self.state_machine.transition(PresenceState.WAITING_FOR_USER, {
                "task": data.get("task", ""),
            })
            
        elif event_type == "task_progress":
            task_event = data.get("event", "")
            if task_event == "task_completed":
                self.state_machine.decrement_tasks()
                self.state_machine.transition(PresenceState.COMPLETED, {
                    "task": data.get("task", "Task completed"),
                })
            elif task_event == "task_failed":
                self.state_machine.decrement_tasks()
                self.state_machine.transition(PresenceState.NEEDS_ATTENTION, {
                    "task": data.get("task", "Task failed"),
                    "error": data.get("error", ""),
                })
            elif task_event == "task_cancelled":
                self.state_machine.decrement_tasks()
                self.state_machine.transition(PresenceState.IDLE)
            elif task_event == "task_paused":
                self.state_machine.transition(PresenceState.PAUSED, {
                    "task": data.get("task", ""),
                })
            elif task_event == "task_resumed":
                self.state_machine.transition(PresenceState.WORKING, {
                    "task": data.get("task", ""),
                    "can_pause": True
                })
            elif task_event == "task_waiting_confirmation":
                self.state_machine.transition(PresenceState.WAITING_FOR_USER, {
                    "task": data.get("task", ""),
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
        """
        Deterministic interruption evaluator.
        Decides where to present an event based on priority,
        window visibility, and dedup state.
        """
        # Critical events always get both channels
        if event.priority == 0:
            if not self._window_visible:
                return PresentationChannel.SURFACE_AND_TOAST
            return PresentationChannel.SURFACE
        
        # High priority: toast if hidden, surface always
        if event.priority == 1:
            if event.type == "task_progress":
                task_event = event.data.get("event", "")
                if task_event in ("task_completed", "task_failed"):
                    if not self._window_visible:
                        return PresentationChannel.SURFACE_AND_TOAST
                    return PresentationChannel.SURFACE
            
            if not self._window_visible:
                return PresentationChannel.TOAST
            return PresentationChannel.SURFACE
        
        # Normal priority: surface if visible, silent if hidden
        if event.priority == 2:
            if self._window_visible:
                return PresentationChannel.SURFACE
            return PresentationChannel.SILENT
        
        # Low priority: always silent
        return PresentationChannel.SILENT
    
    def _present(self, channel: str, event: PresenceEvent):
        """Route event to the appropriate presentation channel."""
        if channel in (PresentationChannel.SURFACE, PresentationChannel.SURFACE_AND_TOAST):
            self._push_surface()
        
        if channel in (PresentationChannel.TOAST, PresentationChannel.SURFACE_AND_TOAST):
            self._push_toast(event)
    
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
        toast_key = (event.type, event.source, str(event.data.get("task", "")))
        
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
