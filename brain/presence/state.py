"""
brain/presence/state.py

Deterministic presence state machine for Echo.

Tracks Echo's current visible/intelligent state and drives
the Dynamic Surface UI. All transitions are event-driven —
no polling, no LLM calls.
"""

import time
import threading
from enum import Enum
from typing import Optional, Dict, Any


class PresenceState(str, Enum):
    IDLE = "idle"
    LISTENING = "listening"         # User is actively interacting
    THINKING = "thinking"           # LLM generating a response
    WORKING = "working"             # Orchestrator executing multi-step task
    WAITING_FOR_USER = "waiting"    # Needs confirmation or input
    COMPLETED = "completed"         # Task just finished (transient)
    NEEDS_ATTENTION = "attention"   # Failure or important event
    RECOVERING = "recovering"       # Recovery/re-planning in progress
    BACKGROUND = "background"       # Working but window is hidden
    PAUSED = "paused"               # Task execution paused

# Valid state transitions
_VALID_TRANSITIONS = {
    PresenceState.IDLE: {
        PresenceState.LISTENING, PresenceState.THINKING,
        PresenceState.WORKING, PresenceState.NEEDS_ATTENTION,
        PresenceState.BACKGROUND,
    },
    PresenceState.LISTENING: {
        PresenceState.THINKING, PresenceState.IDLE,
        PresenceState.WORKING,
    },
    PresenceState.THINKING: {
        PresenceState.IDLE, PresenceState.WORKING,
        PresenceState.COMPLETED, PresenceState.NEEDS_ATTENTION,
    },
    PresenceState.WORKING: {
        PresenceState.COMPLETED, PresenceState.NEEDS_ATTENTION,
        PresenceState.WAITING_FOR_USER, PresenceState.RECOVERING,
        PresenceState.IDLE, PresenceState.BACKGROUND,
        PresenceState.PAUSED,
    },
    PresenceState.PAUSED: {
        PresenceState.WORKING, PresenceState.IDLE,
        PresenceState.COMPLETED, PresenceState.NEEDS_ATTENTION,
    },
    PresenceState.WAITING_FOR_USER: {
        PresenceState.WORKING, PresenceState.IDLE,
        PresenceState.LISTENING,
    },
    PresenceState.COMPLETED: {
        PresenceState.IDLE, PresenceState.WORKING,
        PresenceState.LISTENING, PresenceState.THINKING,
    },
    PresenceState.NEEDS_ATTENTION: {
        PresenceState.IDLE, PresenceState.WORKING,
        PresenceState.LISTENING, PresenceState.RECOVERING,
    },
    PresenceState.RECOVERING: {
        PresenceState.WORKING, PresenceState.NEEDS_ATTENTION,
        PresenceState.IDLE, PresenceState.COMPLETED,
    },
    PresenceState.BACKGROUND: {
        PresenceState.IDLE, PresenceState.WORKING,
        PresenceState.COMPLETED, PresenceState.NEEDS_ATTENTION,
    },
}

# Auto-decay timers (state -> (target_state, seconds))
_AUTO_DECAY = {
    PresenceState.COMPLETED: (PresenceState.IDLE, 5.0),
    PresenceState.NEEDS_ATTENTION: (PresenceState.IDLE, 30.0),
}


class PresenceStateMachine:
    """
    Manages Echo's current presence state with auto-decay timers.
    
    Thread-safe. State changes emit notifications via on_state_change callback.
    """
    
    def __init__(self):
        self._lock = threading.RLock()
        self._state = PresenceState.IDLE
        self._active_task_count = 0
        self._last_transition_time = time.time()
        self._decay_timer: Optional[threading.Timer] = None
        self._state_data: Dict[str, Any] = {}
        
        # Callback: (old_state, new_state, data) -> None
        self.on_state_change = None
    
    @property
    def state(self) -> PresenceState:
        with self._lock:
            return self._state
    
    @property
    def active_task_count(self) -> int:
        with self._lock:
            return self._active_task_count
    
    @property
    def state_data(self) -> Dict[str, Any]:
        with self._lock:
            return dict(self._state_data)
    
    def transition(self, new_state: PresenceState, data: Optional[Dict] = None) -> bool:
        """
        Attempt to transition to a new state.
        Returns True if the transition was valid and executed.
        """
        notify_data = None
        executed = False
        
        with self._lock:
            old_state = self._state
            
            if new_state == old_state:
                # Same state — just update data if provided
                if data:
                    self._state_data.update(data)
                    notify_data = dict(self._state_data)
                executed = True
            else:
                is_valid = True
                valid_targets = _VALID_TRANSITIONS.get(old_state, set())
                if new_state not in valid_targets:
                    # Allow forced transitions from any state to IDLE (safety valve)
                    if new_state != PresenceState.IDLE:
                        is_valid = False
                
                if is_valid:
                    # Cancel any pending decay timer
                    if self._decay_timer:
                        self._decay_timer.cancel()
                        self._decay_timer = None
                    
                    self._state = new_state
                    self._last_transition_time = time.time()
                    self._state_data = data or {}
                    
                    # Track task count
                    if new_state == PresenceState.WORKING:
                        self._active_task_count = max(1, self._active_task_count)
                    elif new_state in (PresenceState.COMPLETED, PresenceState.IDLE):
                        self._active_task_count = max(0, self._active_task_count - 1)
                        if self._active_task_count > 0:
                            # Still have tasks running — stay in WORKING
                            self._state = PresenceState.WORKING
                            new_state = PresenceState.WORKING
                    
                    # Schedule auto-decay if applicable
                    if new_state in _AUTO_DECAY:
                        target, seconds = _AUTO_DECAY[new_state]
                        self._decay_timer = threading.Timer(seconds, self._auto_decay, args=(new_state, target))
                        self._decay_timer.daemon = True
                        self._decay_timer.start()
                    
                    notify_data = dict(self._state_data)
                    executed = True

        if executed:
            if notify_data is not None:
                self._notify_change(old_state, new_state, notify_data)
            return True
            
        return False
    
    def increment_tasks(self):
        """Track that a new task has started."""
        with self._lock:
            self._active_task_count += 1
    
    def decrement_tasks(self):
        """Track that a task has finished."""
        with self._lock:
            self._active_task_count = max(0, self._active_task_count - 1)
    
    def force_idle(self):
        """Force transition to IDLE regardless of current state (safety valve)."""
        self.transition(PresenceState.IDLE)
    
    def _auto_decay(self, from_state: PresenceState, to_state: PresenceState):
        """Called by the decay timer to transition back to a resting state."""
        with self._lock:
            # Only decay if we're still in the expected state
            if self._state != from_state:
                return
        
        self.transition(to_state)
    
    def _notify_change(self, old_state: PresenceState, new_state: PresenceState, data: dict):
        """Invoke the state change callback if registered."""
        if self.on_state_change:
            try:
                self.on_state_change(old_state, new_state, data)
            except Exception as e:
                print(f"[PresenceStateMachine] Callback error: {e}")
    
    def snapshot(self) -> dict:
        """Get a JSON-serializable snapshot of the current state."""
        with self._lock:
            return {
                "state": self._state.value,
                "active_tasks": self._active_task_count,
                "data": dict(self._state_data),
                "since": self._last_transition_time,
            }
