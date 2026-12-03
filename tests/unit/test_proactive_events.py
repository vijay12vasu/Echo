import time
from unittest.mock import MagicMock, patch

import pytest

from brain.presence.engine import PresenceEngine
from brain.presence.event_bus import PresenceEvent, PresenceEventBus
from brain.presence.proactive_policy import EventType, ProactivePriority, classify_event
from brain.presence.system_monitor import ProactiveSystemMonitor


@pytest.fixture(autouse=True)
def reset_presence():
    PresenceEngine.reset_instance()
    yield
    PresenceEngine.reset_instance()


def test_event_creation_has_id_timestamp_payload_and_expiry():
    now = time.time()
    event = PresenceEvent(
        type=EventType.STORAGE_WARNING.value,
        source="test",
        data={"drive": "C:", "free_gb": 9.2},
        expires_at=now + 60,
    )

    assert event.event_id
    assert event.timestamp >= now
    assert event.data == {"drive": "C:", "free_gb": 9.2}
    assert event.expires_at > event.timestamp


def test_event_bus_deduplicates_and_discards_expired_events():
    bus = PresenceEventBus()
    received = []
    bus.subscribe("*", received.append)
    bus.emit(PresenceEvent(type="network_changed", source="test", deduplication_key="network:offline"))
    bus.emit(PresenceEvent(type="network_changed", source="test", deduplication_key="network:offline"))
    bus.emit(PresenceEvent(type="test", source="test", expires_at=time.time() - 1))

    assert len(received) == 1


@pytest.mark.parametrize("event,expected", [
    (PresenceEvent(type="task_progress", source="test"), ProactivePriority.SILENT),
    (PresenceEvent(type="network_changed", source="test", data={"online": False}), ProactivePriority.NORMAL),
    (PresenceEvent(type="task_started", source="test", data={"task": "copy file"}), ProactivePriority.NORMAL),
    (PresenceEvent(type="task_failed", source="test", data={"error": "disk full"}), ProactivePriority.IMPORTANT),
    (PresenceEvent(type="task_waiting_confirmation", source="test"), ProactivePriority.IMPORTANT),
    (PresenceEvent(type="battery_changed", source="test", data={"percent": 8}), ProactivePriority.IMPORTANT),
    (PresenceEvent(type="battery_changed", source="test", data={"percent": 50}), ProactivePriority.SILENT),
    (PresenceEvent(type="storage_warning", source="test", data={"free_gb": 9.2}), ProactivePriority.IMPORTANT),
    (PresenceEvent(type="system_warning", source="test", data={"critical": True}), ProactivePriority.URGENT),
    (PresenceEvent(type="system_warning", source="test", data={"critical": False, "message": "Warning"}), ProactivePriority.SILENT),
])
def test_policy_classifies_event_priority_without_ai(event, expected):
    priority, _message = classify_event(event)
    assert priority == expected


def test_startup_ready_event_is_emitted_once_per_ui_instance():
    from interfaces.qt_app import EchoUIController

    controller = EchoUIController.__new__(EchoUIController)
    controller._ready_event_emitted = False
    controller.presence = PresenceEngine()
    received = []
    controller.presence.bus.subscribe("echo_ready", received.append)

    assert controller._emit_ready_event() is True
    assert controller._emit_ready_event() is False
    assert len(received) == 1
    assert received[0].message == "Echo is ready."


@pytest.mark.parametrize("event_type", [
    "task_started", "task_waiting_confirmation", "task_completed", "task_failed", "task_cancelled",
])
def test_task_lifecycle_events_get_deterministic_messages(event_type):
    event = PresenceEvent(type=event_type, source="orchestrator", data={"task": "copy report"})
    _priority, message = classify_event(event)
    assert message
    assert event.message == message


def test_confirmation_event_preserves_pending_step_detail():
    event = PresenceEvent(
        type="task_waiting_confirmation", source="orchestrator",
        data={"steps": [{"status": "active", "text": "Delete C:\\temp\\item.txt"}]},
    )
    _priority, message = classify_event(event)
    assert "Delete C:\\temp\\item.txt" in message


def test_task_completion_notifies_without_opening_chat_when_available_or_busy():
    engine = PresenceEngine()
    messages, toasts = [], []
    engine.on_proactive_message = lambda event, message: messages.append((event.type, message))
    engine.on_toast = lambda event: toasts.append(event.message)

    engine.set_window_visible(True)
    focused = PresenceEvent(type="task_completed", source="test", data={"task": "copy report"})
    engine.emit(focused)
    assert messages == []
    assert len(toasts) == 1

    from brain.presence.interaction_policy import UserInteractionState
    engine.set_user_interaction_state(UserInteractionState.BUSY)
    hidden = PresenceEvent(type="task_completed", source="test", data={"task": "archive files"})
    engine.emit(hidden)
    assert messages == []
    assert len(engine._deferred) == 0
    assert len(toasts) == 2


def test_urgent_event_can_toast_even_when_echo_is_focused():
    engine = PresenceEngine()
    toasts = []
    engine.on_toast = toasts.append
    engine.set_window_visible(True)
    event = PresenceEvent(type="system_warning", source="test", data={"critical": True, "message": "Critical condition"})

    classify_event(event)
    from brain.presence.interaction_policy import InteractionMode
    assert engine._evaluate_presentation(event) == InteractionMode.NOTIFICATION
    engine.emit(event)
    assert len(toasts) == 1


def test_duplicate_task_events_produce_one_notification():
    engine = PresenceEngine()
    messages = []
    engine.on_toast = lambda event: messages.append(event)
    engine.set_window_visible(False)
    for _ in range(2):
        engine.emit(PresenceEvent(
            type="task_completed", source="orchestrator", data={"task": "copy report", "task_id": "t-1"},
            deduplication_key="t-1:task_completed", deduplication_seconds=60,
        ))

    assert len(messages) == 1


def test_network_monitor_publishes_only_actual_cached_state_transitions():
    from brain.ai.router import AIRouter

    router = object.__new__(AIRouter)
    router.online_provider_available = None
    router.orchestrator = None
    bus = PresenceEventBus()
    received = []
    bus.subscribe("network_changed", received.append)
    with patch("brain.ai.router._has_internet", side_effect=[True, False, False, True]):
        router._sample_network_availability()  # Establish baseline, not a transition.
        router._sample_network_availability()
        router._sample_network_availability()  # No repeat while state remains offline.
        router._sample_network_availability()

    assert [event.data["online"] for event in received] == [False, True]


def test_network_loss_during_internet_task_is_important():
    from brain.ai.router import AIRouter

    active_run = MagicMock()
    active_run.is_terminal.return_value = False
    active_run.original_task = "Search the web for current prices"
    router = object.__new__(AIRouter)
    router.online_provider_available = True
    router.orchestrator = MagicMock(active_runs={"task": active_run})
    events = []
    PresenceEventBus().subscribe("network_changed", events.append)
    with patch("brain.ai.router._has_internet", return_value=False):
        router._sample_network_availability()

    assert classify_event(events[0])[0] == ProactivePriority.IMPORTANT


def test_battery_threshold_crossing_notifies_once_until_recovered():
    events = []
    bus = PresenceEventBus()
    bus.subscribe("battery_changed", events.append)
    monitor = ProactiveSystemMonitor(bus=bus, interval_seconds=300)

    monitor._poll_battery({"percent": 8})
    monitor._poll_battery({"percent": 8})
    monitor._poll_battery({"percent": 50})
    monitor._poll_battery({"percent": 9})

    assert [event.data["threshold"] for event in events] == ["critical", "critical"]


def test_storage_warning_is_emitted_once_until_condition_recovers():
    events = []
    bus = PresenceEventBus()
    bus.subscribe("storage_warning", events.append)
    monitor = ProactiveSystemMonitor(bus=bus)
    low = {"free": 8 * 1024**3, "used_percent": 97}
    healthy = {"free": 20 * 1024**3, "used_percent": 70}

    monitor._poll_storage(low)
    monitor._poll_storage(low)
    monitor._poll_storage(healthy)
    monitor._poll_storage(low)

    assert len(events) == 2


def test_important_events_are_stored_in_bounded_expiring_memory(tmp_path):
    from brain.memory.event_memory import EventMemory

    memory = EventMemory(str(tmp_path / "events.json"))
    engine = PresenceEngine()
    engine.set_event_memory(memory)
    event = PresenceEvent(
        type="storage_warning", source="test", data={"drive": "C:", "free_gb": 8.7},
        deduplication_key="storage:C:warning",
    )
    engine.emit(event)

    stored = memory.recent_proactive(warning_only=True)
    assert len(stored) == 1
    assert stored[0]["event_id"] == event.event_id
    assert "8.7 GB" in stored[0]["message"]


def test_expired_proactive_memory_entries_are_not_retrieved(tmp_path):
    from brain.memory.event_memory import EventMemory

    memory = EventMemory(str(tmp_path / "events.json"))
    event = PresenceEvent(
        type="battery_changed", source="test", data={"percent": 8},
        timestamp=time.time() - 1000, expires_at=time.time() - 1,
    )
    memory.add_proactive_event(event, "Battery is low.")
    assert memory.recent_proactive() == []


def test_reminders_publish_structured_bus_events():
    from interfaces.qt_app import EchoUIController

    events = []
    PresenceEventBus().subscribe("reminder_due", events.append)
    EchoUIController._publish_reminder_event("Submit the report")

    assert len(events) == 1
    assert events[0].data["message"] == "Submit the report"
    assert classify_event(events[0])[1] == "Reminder: Submit the report"


def test_warning_history_answer_uses_event_memory_without_llm(tmp_path):
    from brain.brain import Brain
    from brain.memory.event_memory import EventMemory

    memory = EventMemory(str(tmp_path / "events.json"))
    event = PresenceEvent(type="battery_changed", source="test", data={"percent": 8})
    _priority, message = classify_event(event)
    memory.add_proactive_event(event, message)
    brain = object.__new__(Brain)
    brain.memory = MagicMock(events=memory)
    brain.ai = MagicMock()

    answer = brain._answer_proactive_history("What did Echo warn me about earlier?")

    assert "Battery is low at 8%" in answer
    brain.ai.generate.assert_not_called()


def test_short_followup_context_includes_latest_proactive_event(tmp_path):
    from brain.cognition.context_analyzer import ContextAnalyzer
    from brain.memory.event_memory import EventMemory

    class Tasks:
        def get_summary(self):
            return None

    class Knowledge:
        def search_experiences(self, *args, **kwargs):
            return []

    class Memory:
        def __init__(self):
            self.events = EventMemory(str(tmp_path / "events.json"))
            self.tasks = Tasks()
            self.knowledge = Knowledge()

        def recent_conversation(self):
            return []

    memory = Memory()
    event = PresenceEvent(type="storage_warning", source="test", data={"drive": "C:", "free_gb": 8})
    _priority, message = classify_event(event)
    memory.events.add_proactive_event(event, message)
    analyzer = ContextAnalyzer.__new__(ContextAnalyzer)
    analyzer.memory = memory
    analyzer.kb = MagicMock()
    analyzer.conversation_state = MagicMock()
    analyzer.conversation_state.get_context.return_value = {}

    result = analyzer.analyze("Why?")

    assert "Most recent SYSTEM EVENT" in result["situational_context"]
    assert "8.0 GB free" in result["situational_context"]

