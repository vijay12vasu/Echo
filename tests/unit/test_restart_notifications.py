from types import MethodType, SimpleNamespace
from unittest.mock import MagicMock, patch

from interfaces import qt_app


class _Timer:
    def __init__(self):
        self.stopped = False

    def stop(self):
        self.stopped = True


def _controller(*, recovery=False):
    return SimpleNamespace(
        _restart_handoff_secret="auth-token",
        _restart_handoff_parent_pid=1234,
        _restart_recovery=recovery,
        _restart_completion_notified=False,
        _restart_exit_timer=_Timer(),
        chat=MagicMock(),
    )


def test_ready_replacement_delivers_completion_after_old_process_exits(monkeypatch):
    controller = _controller()
    import time
    controller._restart_exit_deadline = time.monotonic() + 100.0
    announce = MagicMock()
    controller._announce_restart_result = announce

    monkeypatch.setattr(qt_app, "_restart_parent_has_exited", lambda _pid: False)
    monkeypatch.setattr(qt_app.QTimer, "singleShot", MagicMock())
    qt_app.EchoUIController._check_restart_parent_exit(controller)
    announce.assert_not_called()

    monkeypatch.setattr(qt_app, "_restart_parent_has_exited", lambda _pid: True)
    qt_app.EchoUIController._check_restart_parent_exit(controller)

    announce.assert_called_once_with("I'm back! Restart complete.", "restart_complete")
    assert controller._restart_exit_timer.stopped


def test_completion_notification_is_deduplicated(monkeypatch):
    controller = _controller()
    notifications = MagicMock()
    monkeypatch.setattr(qt_app, "_startup_log", MagicMock())
    monkeypatch.setattr(
        "interfaces.notifications.notification_manager.notify_task_update", notifications
    )

    assert qt_app.EchoUIController._announce_restart_result(
        controller, "I'm back! Restart complete.", "restart_complete"
    ) is True
    assert qt_app.EchoUIController._announce_restart_result(
        controller, "I'm back! Restart complete.", "restart_complete"
    ) is False

    controller.chat.append_restart_notice.assert_not_called()
    controller.chat.append_message.assert_not_called()
    notifications.assert_called_once_with(
        "I'm back! Restart complete.", is_focused=False,
        notification_type="restart_complete",
    )


def test_recovery_startup_uses_honest_recovery_notification(monkeypatch):
    controller = _controller(recovery=True)
    controller._restart_exit_deadline = 100.0
    controller._announce_restart_result = MagicMock()
    monkeypatch.setattr(qt_app, "_restart_parent_has_exited", lambda _pid: True)

    qt_app.EchoUIController._check_restart_parent_exit(controller)

    controller._announce_restart_result.assert_called_once_with(
        "I'm back! I recovered from a startup issue and Echo is ready.",
        "restart_recovered",
    )


def test_parent_exit_timeout_reports_failure_without_success(monkeypatch):
    controller = _controller()
    controller._restart_exit_deadline = 5.0
    errors = MagicMock()
    monkeypatch.setattr(qt_app, "_restart_parent_has_exited", lambda _pid: False)
    monkeypatch.setattr(qt_app.time, "monotonic", lambda: 6.0)
    monkeypatch.setattr(qt_app.status_manager, "set_error", errors)
    monkeypatch.setattr(qt_app, "_startup_log", MagicMock())
    notifications = MagicMock()
    monkeypatch.setattr(
        "interfaces.notifications.notification_manager.notify_task_update", notifications
    )
    controller._announce_restart_result = MethodType(
        qt_app.EchoUIController._announce_restart_result, controller
    )

    qt_app.EchoUIController._check_restart_parent_exit(controller)

    failure_message = "Echo is ready, but the previous process did not close cleanly. Please close it before trying another restart."
    controller.chat.append_restart_notice.assert_not_called()
    controller.chat.append_message.assert_not_called()
    notifications.assert_called_once_with(
        failure_message, is_focused=False,
        notification_type="restart_parent_exit_timeout",
    )
    assert controller._restart_exit_timer.stopped
    errors.assert_called_once_with(
        "The previous Echo process did not exit cleanly", "RESTART_PARENT_EXIT_TIMEOUT"
    )


def test_success_notice_is_scheduled_only_after_real_readiness_and_handoff(monkeypatch):
    controller = SimpleNamespace(
        brain=SimpleNamespace(
            memory=object(), planner=object(), executor=object(),
            ai=SimpleNamespace(generate_with_tools=MagicMock()),
            tool_executor=SimpleNamespace(execute=MagicMock()),
        ),
        app=SimpleNamespace(thread=lambda: "gui-thread"),
        _controller_initialized=True,
        _restart_handoff_secret="auth-token",
        _restart_handoff_parent_pid=1234,
        _emit_ready_event=MagicMock(),
        proactive_system_monitor=SimpleNamespace(start=MagicMock()),
        _start_restart_exit_watch=MagicMock(),
    )
    from interfaces.status_manager import status_manager
    monkeypatch.setattr(qt_app.QApplication, "instance", lambda: controller.app)
    monkeypatch.setattr(qt_app.QThread, "currentThread", lambda: "gui-thread")
    monkeypatch.setattr(status_manager, "mark_ready", lambda **_kwargs: True)
    calls = []
    monkeypatch.setattr(
        "execution.restart_handoff.publish_handoff_signal",
        lambda *_args, **_kwargs: calls.append("authenticated_ui_ready"),
    )
    controller._start_restart_exit_watch.side_effect = lambda: calls.append("watch_parent_exit")

    qt_app.EchoUIController._mark_ready_after_event_loop(controller)

    assert calls == ["authenticated_ui_ready", "watch_parent_exit"]
    controller._emit_ready_event.assert_called_once()
    controller.proactive_system_monitor.start.assert_called_once()


def test_failed_ui_readiness_never_schedules_success_notification(monkeypatch):
    controller = SimpleNamespace(
        brain=SimpleNamespace(
            memory=object(), planner=object(), executor=object(),
            ai=SimpleNamespace(generate_with_tools=MagicMock()),
            tool_executor=SimpleNamespace(execute=MagicMock()),
        ),
        app=SimpleNamespace(thread=lambda: "gui-thread"),
        _controller_initialized=True,
        _restart_handoff_secret="auth-token",
        _restart_handoff_parent_pid=1234,
        _emit_ready_event=MagicMock(),
        proactive_system_monitor=SimpleNamespace(start=MagicMock()),
        _start_restart_exit_watch=MagicMock(),
    )
    from interfaces.status_manager import status_manager
    monkeypatch.setattr(qt_app.QApplication, "instance", lambda: controller.app)
    monkeypatch.setattr(qt_app.QThread, "currentThread", lambda: "gui-thread")
    monkeypatch.setattr(status_manager, "mark_ready", lambda **_kwargs: False)
    monkeypatch.setattr(status_manager, "set_error", MagicMock())
    publish = MagicMock()
    monkeypatch.setattr("execution.restart_handoff.publish_handoff_signal", publish)

    qt_app.EchoUIController._mark_ready_after_event_loop(controller)

    publish.assert_not_called()
    controller._start_restart_exit_watch.assert_not_called()


def test_restart_toast_activation_restores_the_matching_chat_notice():
    controller = SimpleNamespace()
    cases = {
        "restart_complete": "I'm back! Restart complete.",
        "restart_recovered": "I'm back! I recovered from a startup issue and Echo is ready.",
        "restart_parent_exit_timeout": (
            "Echo is ready, but the previous process did not close cleanly. "
            "Please close it before trying another restart."
        ),
        "restart_failed": "Echo could not complete the restart. Please launch Echo again and check the lifecycle log.",
    }
    for notification_type, expected in cases.items():
        assert qt_app.EchoUIController._notification_result(
            controller, {"notification_type": notification_type}
        ) == expected
