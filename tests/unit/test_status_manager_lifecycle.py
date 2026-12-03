import json
import threading

from interfaces.status_manager import StatusManager, status_manager


def reset_manager():
    status_manager._init_state()


def mark_ready(**overrides):
    args = {
        "qt_event_loop_running": True,
        "controller_initialized": True,
        "core_components_ready": True,
        "action_gateway_available": True,
        "router_available": True,
        "offline_supported": True,
        "internet_available": False,
    }
    args.update(overrides)
    return status_manager.mark_ready(**args)


def test_initial_state_is_starting_and_does_not_claim_ready():
    reset_manager()
    state = json.loads(status_manager.get_status_json())
    assert state["lifecycle_state"] == "STARTING"
    assert state["message"] == "Starting..."
    assert status_manager.get_display_message() == "Echo • Starting..."
    assert not status_manager.update_status(presence_state="idle", message="Ready")


def test_initializing_and_loading_ai_are_visible_before_ready():
    reset_manager()
    assert status_manager.mark_initializing()
    assert status_manager.get_display_message() == "Echo • Initializing..."
    assert status_manager.mark_loading_ai()
    assert status_manager.get_display_message() == "Echo • Loading AI..."
    assert not status_manager.publish_task_event("early-task", "task_started", "secret task")
    assert status_manager.snapshot()["lifecycle_state"] == "LOADING_AI"


def test_ready_requires_every_prerequisite_and_ignores_internet_availability():
    reset_manager()
    status_manager.mark_initializing()
    status_manager.mark_loading_ai()
    assert not mark_ready(action_gateway_available=False)
    assert status_manager.snapshot()["lifecycle_state"] == "LOADING_AI"
    assert mark_ready(internet_available=False)
    assert status_manager.get_display_message() == "Echo • Ready"


def test_request_status_transitions_thinking_working_then_ready():
    reset_manager()
    assert mark_ready()
    assert status_manager.begin_request("request-1")
    assert status_manager.snapshot()["lifecycle_state"] == "THINKING"
    assert status_manager.publish_request_status("request-1", "Thinking...", "THINKING")
    assert status_manager.get_display_message() == "Echo • Thinking..."
    assert status_manager.publish_request_status("request-1", "Local • Phi-4-mini")
    assert status_manager.get_display_message() == "Echo • Local • Phi-4-mini"
    assert status_manager.finish_request("request-1")
    assert status_manager.snapshot()["lifecycle_state"] == "READY"
    assert status_manager.begin_request("request-2")
    assert status_manager.publish_request_status("request-2", "Local • Qwen")
    assert status_manager.get_display_message() == "Echo • Local • Qwen"
    assert status_manager.finish_request("request-2")


def test_task_status_works_and_confirmation_has_user_facing_text():
    reset_manager()
    mark_ready()
    assert status_manager.publish_task_event("task-1", "task_started", "Save file")
    assert status_manager.snapshot()["lifecycle_state"] == "WORKING"
    assert status_manager.publish_task_event("task-1", "task_waiting_confirmation", "Save file")
    assert status_manager.get_display_message() == "Echo • Needs your input"
    assert status_manager.snapshot()["requires_confirmation"] is True


def test_late_ready_or_background_completion_cannot_overwrite_confirmation():
    reset_manager()
    mark_ready()
    status_manager.begin_request("foreground")
    status_manager.publish_task_event("confirm-task", "task_started", "Confirm action")
    status_manager.publish_task_event("confirm-task", "task_waiting_confirmation", "Confirm action")
    assert not status_manager.update_status(presence_state="idle", message="Ready")
    status_manager.publish_task_event("background", "task_started", "Other task")
    status_manager.publish_task_event("background", "task_completed")
    assert status_manager.snapshot()["lifecycle_state"] == "WAITING_CONFIRMATION"
    assert status_manager.get_display_message() == "Echo • Needs your input"


def test_late_background_completion_does_not_clear_another_foreground_request():
    reset_manager()
    mark_ready()
    status_manager.publish_task_event("task-1", "task_started", "Background work")
    status_manager.begin_request("foreground-2")
    status_manager.publish_request_status("foreground-2", "Thinking...", "THINKING")
    status_manager.publish_task_event("task-1", "task_completed")
    assert status_manager.snapshot()["lifecycle_state"] == "THINKING"
    assert status_manager.snapshot()["task_active"] is True


def test_old_task_terminal_callback_does_not_remove_a_different_active_task():
    reset_manager()
    mark_ready()
    status_manager.publish_task_event("task-new", "task_started", "New task")
    assert not status_manager.publish_task_event("task-old", "task_cancelled")
    assert status_manager.snapshot()["task_id"] == "task-new"
    assert status_manager.snapshot()["lifecycle_state"] == "WORKING"


def test_restarting_and_stopping_reject_ordinary_status_updates():
    reset_manager()
    mark_ready()
    assert status_manager.set_restarting()
    assert not status_manager.update_status(presence_state="idle", message="Ready")
    assert status_manager.get_display_message() == "Echo • Restarting..."
    assert status_manager.set_stopping()
    assert status_manager.get_display_message() == "Echo • Restarting..."

    reset_manager()
    mark_ready()
    assert status_manager.set_stopping()
    assert not status_manager.update_status(presence_state="working", message="Late worker")
    assert status_manager.get_display_message() == "Echo • Stopping..."


def test_error_and_recovery_transitions_are_explicit_and_safe():
    reset_manager()
    assert status_manager.set_error("Traceback (most recent call last): File \"secret.py\", line 1")
    assert status_manager.snapshot()["lifecycle_state"] == "ERROR"
    assert status_manager.snapshot()["presence_state"] == "attention"
    assert status_manager.get_display_message() == "Echo • Error: Status unavailable"
    assert status_manager.set_recovering("Restarting router")
    assert status_manager.get_display_message() == "Echo • Recovering..."
    assert mark_ready()
    assert status_manager.snapshot()["lifecycle_state"] == "READY"


def test_worker_updates_are_synchronized_and_increment_status_version():
    reset_manager()
    mark_ready()
    status_manager.begin_request("worker-request")
    initial_version = status_manager.snapshot()["status_version"]
    result = []
    worker = threading.Thread(
        target=lambda: result.append(
            status_manager.publish_request_status("worker-request", "Local • Qwen")
        )
    )
    worker.start()
    worker.join(timeout=2)
    state = status_manager.snapshot()
    assert result == [True]
    assert state["status_version"] > initial_version
    assert state["process_id"]


def test_dead_gui_heartbeat_expires_ready_instead_of_leaving_stale_status():
    reset_manager()
    mark_ready()
    with status_manager._lock:
        status_manager._heartbeat_monotonic -= StatusManager.HEARTBEAT_STALE_SECONDS + 1
    state = status_manager.snapshot()
    assert state["lifecycle_state"] == "STATUS_UNAVAILABLE"
    assert status_manager.get_display_message() == "Echo • Status unavailable"
    status_manager.heartbeat()
    assert status_manager.snapshot()["lifecycle_state"] == "READY"


def test_stopped_status_is_terminal():
    reset_manager()
    mark_ready()
    assert status_manager.set_stopping()
    assert status_manager.set_stopped()
    assert not status_manager.set_error("late failure")
    assert status_manager.get_display_message() == "Echo • Stopped"
