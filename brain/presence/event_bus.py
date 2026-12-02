"""
brain/presence/event_bus.py

Lightweight synchronous pub-sub event bus for Echo's Presence Layer.

Publishers call emit() which immediately invokes all subscribers.
Supports event coalescing: rapid events with the same coalesce_key
within a configurable window are merged into a single delivery.

No permanent background threads. The only timer is a single-shot
threading.Timer for coalesced event delivery.
"""

import threading
import time
import uuid
from dataclasses import dataclass, field
from typing import Callable, Dict, List, Optional, Any


@dataclass
class PresenceEvent:
    """A single event in Echo's presence system."""
    type: str               # "task_progress", "task_completed", "status_change", etc.
    source: str             # "orchestrator", "router", "browser", "tool", "system"
    priority: int = 2       # 0=critical, 1=high, 2=normal, 3=low
    data: dict = field(default_factory=dict)
    timestamp: float = field(default_factory=time.time)
    coalesce_key: str = ""  # Events with the same key within a window get merged
    event_id: str = field(default_factory=lambda: str(uuid.uuid4()))
    deduplication_key: str = ""
    deduplication_seconds: float = 2.0
    expires_at: Optional[float] = None
    requires_user_attention: bool = False
    requires_user_input: bool = False
    message: str = ""


class PresenceEventBus:
    """
    Thread-safe synchronous event bus with coalescing and deduplication.
    
    Usage:
        bus = PresenceEventBus.get_instance()
        bus.subscribe("task_*", my_handler)   # wildcard pattern
        bus.subscribe("status_change", my_handler)  # exact match
        bus.emit(PresenceEvent(type="task_completed", source="orchestrator", ...))
    """
    
    _instance = None
    _instance_lock = threading.Lock()
    
    COALESCE_WINDOW_MS = 500    # Merge rapid events within this window
    DEDUP_WINDOW_S = 2.0        # Suppress identical events within this window
    
    def __new__(cls):
        with cls._instance_lock:
            if cls._instance is None:
                cls._instance = super().__new__(cls)
                cls._instance._init()
            return cls._instance
    
    def _init(self):
        self._lock = threading.Lock()
        self._subscribers: Dict[str, List[Callable]] = {}
        
        # Coalescing state
        self._coalesce_timers: Dict[str, threading.Timer] = {}
        self._coalesce_latest: Dict[str, PresenceEvent] = {}
        
        # Deduplication state
        self._recent_events: List[tuple] = []  # (timestamp, type, source, data_hash)
    
    def subscribe(self, event_pattern: str, callback: Callable[[PresenceEvent], None]):
        """
        Subscribe to events matching a pattern.
        
        Patterns:
            "task_completed"    — exact match
            "task_*"            — wildcard prefix match (matches task_completed, task_failed, etc.)
            "*"                 — match all events
        """
        with self._lock:
            if event_pattern not in self._subscribers:
                self._subscribers[event_pattern] = []
            self._subscribers[event_pattern].append(callback)
    
    def unsubscribe(self, event_pattern: str, callback: Callable):
        """Remove a specific callback from a pattern."""
        with self._lock:
            if event_pattern in self._subscribers:
                try:
                    self._subscribers[event_pattern].remove(callback)
                except ValueError:
                    pass
    
    def emit(self, event: PresenceEvent):
        """
        Publish an event. Invokes matching subscribers synchronously,
        unless the event has a coalesce_key, in which case delivery
        is deferred by COALESCE_WINDOW_MS to merge rapid updates.
        """
        if event.expires_at is not None and event.expires_at <= time.time():
            return
        if self._is_duplicate(event):
            return
        
        if event.coalesce_key:
            self._coalesce_emit(event)
        else:
            self._deliver(event)
    
    def _is_duplicate(self, event: PresenceEvent) -> bool:
        """Check if an identical event was emitted very recently."""
        now = time.time()
        if event.deduplication_key:
            event_sig = ("dedupe", event.deduplication_key)
        else:
            data_hash = hash(str(sorted(event.data.items())) if event.data else "")
            event_sig = (event.type, event.source, data_hash)
        dedupe_seconds = max(0.0, float(getattr(event, "deduplication_seconds", self.DEDUP_WINDOW_S)))
        
        with self._lock:
            # Prune old entries
            self._recent_events = [
                (ts, *sig) for ts, *sig in self._recent_events
                if now - ts < dedupe_seconds
            ]
            
            for ts, *sig in self._recent_events:
                if tuple(sig) == event_sig:
                    return True
            
            self._recent_events.append((now, *event_sig))
        
        return False
    
    def _coalesce_emit(self, event: PresenceEvent):
        """Defer delivery to merge rapid updates with the same coalesce_key."""
        key = event.coalesce_key
        
        with self._lock:
            self._coalesce_latest[key] = event
            
            # Cancel existing timer for this key
            if key in self._coalesce_timers:
                self._coalesce_timers[key].cancel()
            
            # Set a new single-shot timer
            timer = threading.Timer(
                self.COALESCE_WINDOW_MS / 1000.0,
                self._flush_coalesced,
                args=(key,)
            )
            timer.daemon = True
            timer.start()
            self._coalesce_timers[key] = timer
    
    def _flush_coalesced(self, key: str):
        """Deliver the latest event for a coalesce_key."""
        with self._lock:
            event = self._coalesce_latest.pop(key, None)
            self._coalesce_timers.pop(key, None)
        
        if event:
            self._deliver(event)
    
    def _deliver(self, event: PresenceEvent):
        """Find matching subscribers and invoke them."""
        with self._lock:
            callbacks = list(self._get_matching_callbacks(event.type))
        
        for cb in callbacks:
            try:
                cb(event)
            except Exception as e:
                print(f"[PresenceEventBus] Subscriber error for {event.type}: {e}")
    
    def _get_matching_callbacks(self, event_type: str):
        """Yield all callbacks that match the event type."""
        # Exact match
        for cb in self._subscribers.get(event_type, []):
            yield cb
        
        # Wildcard matches
        for pattern, callbacks in self._subscribers.items():
            if pattern == event_type:
                continue  # Already handled
            if pattern == "*":
                yield from callbacks
            elif pattern.endswith("*"):
                prefix = pattern[:-1]
                if event_type.startswith(prefix):
                    yield from callbacks
    
    def flush_all_coalesced(self):
        """Force-deliver all pending coalesced events. Useful for testing."""
        with self._lock:
            keys = list(self._coalesce_latest.keys())
            for key in keys:
                if key in self._coalesce_timers:
                    self._coalesce_timers[key].cancel()
        
        for key in keys:
            self._flush_coalesced(key)
    
    @classmethod
    def reset_instance(cls):
        """Reset the singleton (for testing only)."""
        with cls._instance_lock:
            if cls._instance is not None:
                # Cancel any pending timers
                with cls._instance._lock:
                    for timer in cls._instance._coalesce_timers.values():
                        timer.cancel()
                cls._instance = None
