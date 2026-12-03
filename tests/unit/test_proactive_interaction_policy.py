from brain.presence.event_bus import PresenceEvent
from brain.presence.engine import PresenceEngine
from brain.presence.interaction_policy import (
    DeferredProactiveQueue, InteractionMode, ProactiveInteractionPolicy,
    UserInteractionState,
)
from brain.memory.intention_memory import ProactiveIntentionMemory


def test_information_only_events_notify_and_routine_events_stay_silent():
    trivial = PresenceEvent(type="battery_changed", source="monitor", data={"percent": 79})
    completion = PresenceEvent(type="task_completed", source="orchestrator", data={"task": "organize files"})
    failure = PresenceEvent(type="task_failed", source="orchestrator", data={"error": "Missing file"})
    critical_battery = PresenceEvent(type="battery_changed", source="monitor", data={"percent": 15})
    wifi = PresenceEvent(type="network_changed", source="connectivity", data={"online": True})
    monitor = PresenceEvent(type="process_warning", source="monitor", data={"persistent": False, "severe": False})
    assert ProactiveInteractionPolicy.assess(trivial, UserInteractionState.AVAILABLE).mode == InteractionMode.SILENT
    assert ProactiveInteractionPolicy.assess(completion, UserInteractionState.AVAILABLE).mode == InteractionMode.NOTIFICATION
    assert ProactiveInteractionPolicy.assess(failure, UserInteractionState.AVAILABLE).mode == InteractionMode.NOTIFICATION
    assert ProactiveInteractionPolicy.assess(critical_battery, UserInteractionState.AVAILABLE).mode == InteractionMode.NOTIFICATION
    assert ProactiveInteractionPolicy.assess(wifi, UserInteractionState.AVAILABLE).mode == InteractionMode.SILENT
    assert ProactiveInteractionPolicy.assess(monitor, UserInteractionState.AVAILABLE).mode == InteractionMode.SILENT


def test_important_information_never_opens_chat_without_a_user_input_requirement():
    busy = PresenceEvent(type="task_failed", source="orchestrator", data={"error": "The task stopped."})
    urgent = PresenceEvent(type="system_warning", source="monitor", data={"critical": True})
    assert ProactiveInteractionPolicy.assess(busy, UserInteractionState.BUSY).mode == InteractionMode.NOTIFICATION
    assert ProactiveInteractionPolicy.assess(urgent, UserInteractionState.BUSY).mode == InteractionMode.NOTIFICATION


def test_important_busy_event_score_boundary_and_stored_delivery_metadata(tmp_path):
    from brain.memory.event_memory import EventMemory

    boundary = PresenceEvent(type="network_changed", source="connectivity",
                             data={"online": False, "internet_task_active": True})
    assessment = ProactiveInteractionPolicy.assess(boundary, UserInteractionState.BUSY)
    assert assessment.score == ProactiveInteractionPolicy.INTERRUPT_SCORE
    assert assessment.mode == InteractionMode.NOTIFICATION

    PresenceEngine.reset_instance()
    engine = PresenceEngine()
    memory = EventMemory(str(tmp_path / "events.json"))
    engine.set_event_memory(memory)
    engine.set_user_interaction_state(UserInteractionState.BUSY)
    event = PresenceEvent(type="task_failed", source="orchestrator",
                          data={"task_id": "task-9", "error": "Not found"})
    engine.emit(event)
    stored = memory.get_proactive_event_by_id(event.event_id)
    assert stored["delivery_mode"] == InteractionMode.NOTIFICATION.value
    assert stored["delivery_state"] == "notification_requested"
    assert stored["related_task_id"] == "task-9"
    PresenceEngine.reset_instance()


def test_duplicates_are_silent_and_deferred_queue_is_bounded_and_expires():
    event = PresenceEvent(type="task_completed", source="task", data={"task": "write report"})
    duplicate = ProactiveInteractionPolicy.assess(event, UserInteractionState.AVAILABLE, duplicate=True)
    assert duplicate.mode == InteractionMode.SILENT
    now = [10.0]
    queue = DeferredProactiveQueue(max_items=1, default_ttl_seconds=5, clock=lambda: now[0])
    assessment = ProactiveInteractionPolicy.assess(event, UserInteractionState.BUSY)
    queue.add(event, "Done.", assessment)
    newer = PresenceEvent(type="task_completed", source="task", data={"task": "ship release"})
    queue.add(newer, "Release shipped.", assessment)
    assert len(queue) == 1
    assert queue.pop_next() == (newer, "Release shipped.")
    cancellable = PresenceEvent(type="task_completed", source="task", data={"task_id": "task-3"})
    queue.add(cancellable, "Done.", assessment)
    assert queue.cancel_task("task-3") == 1
    assert len(queue) == 0
    queue.add(event, "Done.", assessment)
    now[0] += 6
    assert queue.pop_next() is None


def test_completion_while_busy_or_chat_visible_is_notification_only():
    PresenceEngine.reset_instance()
    engine = PresenceEngine()
    engine.set_user_interaction_state(UserInteractionState.BUSY)
    delivered = []
    notifications = []
    engine.on_chat_message = lambda event, message: delivered.append(message)
    engine.on_toast = notifications.append
    event = PresenceEvent(type="task_completed", source="orchestrator", data={"task": "create report"})
    engine.emit(event)
    assert delivered == []
    assert len(notifications) == 1
    assert len(engine._deferred) == 0
    engine.set_user_interaction_state(UserInteractionState.AVAILABLE)
    assert delivered == []
    engine.set_window_visible(True)
    visible_event = PresenceEvent(type="task_completed", source="orchestrator", data={"task": "archive report"})
    engine.emit(visible_event)
    assert delivered == []
    assert len(notifications) == 2
    assert len(engine._deferred) == 0
    PresenceEngine.reset_instance()


def test_confirmation_is_chat_required_when_focused_and_combined_when_away():
    confirm = PresenceEvent(type="task_waiting_confirmation", source="orchestrator",
                            data={"detail": "Delete the selected file?"})
    assert ProactiveInteractionPolicy.assess(confirm, UserInteractionState.CHAT_ACTIVE).mode == InteractionMode.CHAT_REQUIRED
    assert ProactiveInteractionPolicy.assess(confirm, UserInteractionState.AVAILABLE).mode == InteractionMode.CHAT_REQUIRED_AND_NOTIFICATION
    assert ProactiveInteractionPolicy.assess(confirm, UserInteractionState.BUSY).mode == InteractionMode.CHAT_REQUIRED_AND_NOTIFICATION
    assert ProactiveInteractionPolicy.assess(
        PresenceEvent(type="task_input_required", source="orchestrator", data={"requires_user_input": True}),
        UserInteractionState.CHAT_ACTIVE,
    ).mode == InteractionMode.CHAT_REQUIRED
    assert ProactiveInteractionPolicy.assess(
        PresenceEvent(type="clarification_required", source="router", priority=4,
                      data={"requires_user_input": True, "message": "Which folder do you mean?"}),
        UserInteractionState.CHAT_ACTIVE,
    ).mode == InteractionMode.CHAT_REQUIRED

    typing = ProactiveInteractionPolicy.assess(confirm, UserInteractionState.TYPING)
    assert typing.mode == InteractionMode.CHAT_REQUIRED
    assert typing.defer is True


def test_engine_opens_chat_only_for_user_input_and_not_for_information():
    PresenceEngine.reset_instance()
    engine = PresenceEngine()
    messages, notifications = [], []
    engine.on_chat_message = lambda event, message: messages.append(message)
    engine.on_toast = lambda event: notifications.append(event)
    engine.set_window_visible(True)
    engine.emit(PresenceEvent(type="task_completed", source="task", data={"task": "rename report"}))
    assert messages == []
    assert len(notifications) == 1

    engine.emit(PresenceEvent(type="task_waiting_confirmation", source="task",
                              data={"task_id": "confirm-1", "detail": "Delete the old folder?"}))
    assert len(messages) == 1
    assert "Do you want me to proceed?" in messages[0]
    assert len(notifications) == 1

    engine.set_window_visible(False)
    engine.set_user_interaction_state(UserInteractionState.BUSY)
    engine.emit(PresenceEvent(type="task_waiting_confirmation", source="task",
                              data={"task_id": "confirm-2", "detail": "Replace the file?"}))
    assert len(messages) == 1
    assert len(notifications) == 2
    assert len(engine._deferred) == 0
    PresenceEngine.reset_instance()


def test_relevant_intention_requires_a_response_but_idle_chatter_does_not():
    follow_up = PresenceEvent(type="task_completed", source="task",
                              data={"task": "review report", "requires_user_input": True})
    idle = PresenceEvent(type="echo_ready", source="idle")
    assert ProactiveInteractionPolicy.assess(follow_up, UserInteractionState.CHAT_ACTIVE).mode == InteractionMode.CHAT_REQUIRED
    assert ProactiveInteractionPolicy.assess(idle, UserInteractionState.AVAILABLE).mode == InteractionMode.SILENT


def test_intention_memory_stores_only_explicit_short_lived_intentions(tmp_path):
    clock = [100.0]
    memory = ProactiveIntentionMemory(str(tmp_path / "intentions.json"), clock=lambda: clock[0])
    assert memory.capture("The project folder is useful.") is None
    saved = memory.capture("I'll check that project folder later.", "conversation-1")
    assert saved["text"].lower().startswith("check that project folder")
    assert saved["conversation_id"] == "conversation-1"
    assert len(memory.pending()) == 1
    assert memory.complete(saved["id"])
    assert memory.pending() == []
    after_task = memory.capture("Remind me to review the PDF after this task.")
    assert after_task["trigger"] == "after_task"
    assert memory.consume_after_task() == "review the PDF"
    assert memory.consume_after_task() is None
    clock[0] += memory.TTL_SECONDS + 1
    assert memory.capture("Remind me to review the PDF tomorrow.")
    clock[0] += memory.TTL_SECONDS + 1
    assert memory.pending() == []
