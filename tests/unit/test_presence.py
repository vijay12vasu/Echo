import time
import pytest
from brain.presence.event_bus import PresenceEventBus, PresenceEvent
from brain.presence.state import PresenceStateMachine, PresenceState
from brain.presence.engine import PresenceEngine

@pytest.fixture(autouse=True)
def reset_presence_singletons():
    PresenceEventBus.reset_instance()
    PresenceEngine.reset_instance()
    yield
    PresenceEventBus.reset_instance()
    PresenceEngine.reset_instance()

def test_event_bus_basic():
    bus = PresenceEventBus()
    received = []
    bus.subscribe("*", lambda e: received.append(e))

    bus.emit(PresenceEvent(type="test_event", source="test"))
    assert len(received) == 1
    assert received[0].type == "test_event"

def test_event_bus_coalesce():
    bus = PresenceEventBus()
    received = []
    bus.subscribe("rapid_*", lambda e: received.append(e))

    bus.emit(PresenceEvent(type="rapid_update", source="test", data={"id": 1}, coalesce_key="rapid_key"))
    bus.emit(PresenceEvent(type="rapid_update", source="test", data={"id": 2}, coalesce_key="rapid_key"))
    bus.emit(PresenceEvent(type="rapid_update", source="test", data={"id": 3}, coalesce_key="rapid_key"))

    # Should not be delivered immediately
    assert len(received) == 0

    # Force flush
    bus.flush_all_coalesced()

    assert len(received) == 1
    assert received[0].data["id"] == 3

def test_state_machine_transitions():
    sm = PresenceStateMachine()

    # IDLE -> WORKING
    assert sm.transition(PresenceState.WORKING) is True
    assert sm.state == PresenceState.WORKING

    # WORKING -> COMPLETED
    assert sm.transition(PresenceState.COMPLETED) is True
    assert sm.state == PresenceState.COMPLETED

    # IDLE -> INVALID -> should not happen naturally, safety valve
    assert sm.transition(PresenceState.IDLE) is True
    assert sm.transition(PresenceState.WORKING) is True

    sm.force_idle()
    assert sm.state == PresenceState.IDLE

def test_presence_engine_routing():
    engine = PresenceEngine()

    surface_events = []
    toast_events = []
    chat_events = []

    engine.on_surface_update = lambda state, data: surface_events.append(state)
    engine.on_toast = lambda e: toast_events.append(e)
    engine.on_chat_message = lambda event, message: chat_events.append((event, message))

    # Visible window, task start -> in-app state surface
    engine.set_window_visible(True)
    engine.emit(PresenceEvent(type="task_started", source="test", priority=2, data={"task": "test task"}))
    assert len(surface_events) >= 1
    assert len(toast_events) == 0

    # Task completion is informational and uses a notification even when Echo is focused.
    engine.set_window_visible(False)
    engine.emit(PresenceEvent(type="task_completed", source="test", priority=1, data={"task": "test task"}))
    assert len(chat_events) == 0
    assert len(toast_events) == 1
