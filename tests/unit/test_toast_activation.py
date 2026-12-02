import threading
import time
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

from PySide6.QtCore import QCoreApplication

from brain.memory.event_memory import EventMemory
from brain.memory.task_memory import TaskMemory
from brain.presence.engine import PresenceEngine
from brain.presence.event_bus import PresenceEvent
from interfaces.notifications import NotificationManager
from interfaces.qt_app import (
    BrainBridge,
    ChatState,
    EchoUIController,
    _request_windows_foreground,
    _restore_and_activate_window,
)


def test_task_toast_carries_only_event_and_task_activation_ids():
    with patch("interfaces.notifications.WindowsToaster") as toaster_cls:
        manager = NotificationManager()
        activated = MagicMock()
        manager.set_activation_handler(activated)

        manager.notify_task_update(
            "Your task is complete: ProactiveTest3.txt",
            event_id="event-123",
            task_id="task-456",
            notification_type="task_completed",
        )

        toast = toaster_cls.return_value.show_toast.call_args.args[0]
        toast.on_activated(None)

    toaster_cls.return_value.show_toast.assert_called_once_with(toast)
    activated.assert_called_once_with({
        "event_id": "event-123",
        "task_id": "task-456",
        "notification_type": "task_completed",
    })
    assert "ProactiveTest3.txt" not in str(activated.call_args.args[0])
    assert toast.launch_action is None


def test_presence_toast_forwards_stable_event_and_task_ids():
    event = PresenceEvent(
        type="task_completed", source="orchestrator", event_id="event-555",
        data={"task_id": "task-555", "task": "Create a file"},
        message="Your task is complete.",
    )
    controller = SimpleNamespace(_notification_event_type=EchoUIController._notification_event_type)
    with patch("interfaces.notifications.notification_manager.notify_task_update") as notify:
        EchoUIController._show_presence_toast(controller, event)

    notify.assert_called_once_with(
        "Your task is complete.", is_focused=False, event_id="event-555",
        task_id="task-555", notification_type="task_completed",
    )


def test_toast_activation_callback_is_queued_to_qt_thread():
    app = QCoreApplication.instance() or QCoreApplication([])
    gui_thread_id = threading.get_ident()

    class ChatStub:
        def set_status(self, _text):
            pass

        def append_message(self, *_args, **_kwargs):
            pass

        def receive_response(self, *_args):
            pass

    bridge = BrainBridge(ChatStub())
    observed = []
    bridge.toast_activation_handler = lambda payload: observed.append((payload, threading.get_ident()))

    worker = threading.Thread(
        target=lambda: bridge.toast_activation_signal.emit({"task_id": "task-789"})
    )
    worker.start()
    worker.join()
    assert observed == []

    for _ in range(100):
        app.processEvents()
        if observed:
            break
        time.sleep(0.005)

    assert observed == [({"task_id": "task-789"}, gui_thread_id)]


def test_restore_and_foreground_reuses_existing_minimized_window():
    class WindowStub:
        def __init__(self):
            self.calls = []

        def isMinimized(self):
            return True

        def isVisible(self):
            return True

        def showNormal(self):
            self.calls.append("restore")

        def show(self):
            self.calls.append("show")

        def raise_(self):
            self.calls.append("raise")

        def activateWindow(self):
            self.calls.append("activate")

        def winId(self):
            return 9876

    existing_window = WindowStub()
    foreground_request = MagicMock()

    hwnd = _restore_and_activate_window(existing_window, foreground_request)

    assert hwnd == 9876
    assert existing_window.calls == ["restore", "raise", "activate"]
    foreground_request.assert_called_once_with(9876)


def test_native_windows_foreground_request_restores_then_activates_hwnd():
    win32gui = MagicMock()
    win32con = SimpleNamespace(SW_RESTORE=9)

    _request_windows_foreground(9876, win32gui, win32con)

    win32gui.ShowWindow.assert_called_once_with(9876, 9)
    win32gui.SetForegroundWindow.assert_called_once_with(9876)


def test_notification_activation_looks_up_task_result_and_confirmation_event():
    class Memory:
        def __init__(self):
            self.events = MagicMock()
            self.tasks = MagicMock()

    controller = SimpleNamespace(brain=SimpleNamespace(memory=Memory()))
    controller.brain.memory.events.get_proactive_event_by_id.return_value = {
        "event_id": "event-1",
        "message": "Your task is complete: ProactiveTest3.txt.",
    }
    controller.brain.memory.tasks.get_task_by_id.return_value = {
        "task_id": "task-1",
        "original_task": "Create ProactiveTest3.txt",
        "status": "completed",
        "final_result": "Task completed successfully (1 steps).",
    }

    completed = EchoUIController._notification_result(controller, {
        "event_id": "event-1",
        "task_id": "task-1",
        "notification_type": "task_completed",
    })
    assert "Your task is complete: ProactiveTest3.txt." in completed
    assert "Task completed successfully" in completed
    controller.brain.memory.events.get_proactive_event_by_id.assert_called_with("event-1")
    controller.brain.memory.tasks.get_task_by_id.assert_called_with("task-1")

    controller.brain.memory.events.get_proactive_event_by_id.return_value = {
        "event_id": "event-2",
        "message": "I need your confirmation before I continue.\nSave Desktop\\ProactiveTest3.txt",
    }
    confirmation = EchoUIController._notification_result(controller, {
        "event_id": "event-2",
        "task_id": "task-1",
        "notification_type": "task_waiting_confirmation",
    })
    assert "confirmation before I continue" in confirmation
    assert "Save Desktop\\ProactiveTest3.txt" in confirmation


def test_confirmation_and_completion_toasts_open_same_chat_with_stored_results():
    class ChatStub:
        def __init__(self):
            self.visible = False
            self.messages = []
            self.activation_count = 0

        def isMinimized(self):
            return False

        def isVisible(self):
            return self.visible

        def show(self):
            self.visible = True

        def showNormal(self):
            self.visible = True

        def raise_(self):
            self.activation_count += 1

        def activateWindow(self):
            self.activation_count += 1

        def winId(self):
            return 1234

        def append_message(self, text, **kwargs):
            self.messages.append((text, kwargs))

    events = {
        "confirm-event": {"message": "I need your confirmation before I continue. Do you want me to proceed?\nSave Desktop\\ProactiveTest3.txt"},
        "complete-event": {"message": "Your task is complete: ProactiveTest3.txt."},
    }
    task = {
        "original_task": "Create a small test file called ProactiveTest3.txt on my Desktop.",
        "status": "completed",
        "final_result": "Task completed successfully.",
    }
    memory = SimpleNamespace(
        events=SimpleNamespace(get_proactive_event_by_id=lambda event_id: events.get(event_id)),
        tasks=SimpleNamespace(get_task_by_id=lambda task_id: task if task_id == "task-3" else None),
    )
    resume = MagicMock()
    orchestrator = SimpleNamespace(resume_task_with_result=resume)
    brain = SimpleNamespace(memory=memory, think=MagicMock(), orchestrator=orchestrator)
    chat = ChatStub()
    controller = SimpleNamespace(
        chat=chat,
        chat_state=ChatState.HIDDEN,
        brain=brain,
        _notification_result=lambda payload: EchoUIController._notification_result(controller, payload),
        _sync_presence_focus=MagicMock(),
    )

    with patch("interfaces.qt_app.sys.platform", "win32"), patch(
        "interfaces.qt_app._request_windows_foreground"
    ) as foreground:
        EchoUIController._on_toast_activation(controller, {
            "event_id": "confirm-event", "task_id": "task-3",
            "notification_type": "task_waiting_confirmation",
        })
        EchoUIController._on_toast_activation(controller, {
            "event_id": "complete-event", "task_id": "task-3",
            "notification_type": "task_completed",
        })

    assert controller.chat is chat
    assert controller.chat_state == ChatState.VISIBLE
    assert [message for message, _kwargs in chat.messages] == [
        "I need your confirmation before I continue. Do you want me to proceed?\nSave Desktop\\ProactiveTest3.txt",
        "Your task is complete: ProactiveTest3.txt.\nTask completed successfully.",
    ]
    assert all(kwargs == {} for _message, kwargs in chat.messages)
    assert chat.activation_count == 4
    assert foreground.call_count == 2
    brain.think.assert_not_called()
    resume.assert_not_called()


def test_ready_and_important_system_events_are_retrievable_by_toast_id(tmp_path):
    memory = EventMemory(str(tmp_path / "events.json"))
    for event_id, event_type, message in (
        ("ready-id", "echo_ready", "Echo is ready."),
        ("warning-id", "system_warning", "A system warning needs attention."),
    ):
        from brain.presence.event_bus import PresenceEvent
        event = PresenceEvent(
            type=event_type, source="test", priority=1,
            event_id=event_id, data={"critical": True},
            expires_at=time.time() + 60,
        )
        memory.add_proactive_event(event, message)
        assert memory.get_proactive_event_by_id(event_id)["message"] == message


def test_presence_persists_silent_ready_and_cancelled_event_ids_without_toasts(tmp_path):
    memory = EventMemory(str(tmp_path / "presence-events.json"))
    engine = object.__new__(PresenceEngine)
    engine._init()
    engine.set_event_memory(memory)
    engine.set_window_visible(False)
    emitted_toasts = []
    engine.on_toast = emitted_toasts.append

    ready = PresenceEvent(type="echo_ready", source="test", event_id="ready-event")
    engine._on_event(ready)
    cancelled = PresenceEvent(
        type="task_cancelled", source="test", event_id="cancel-event",
        data={"task_id": "task-cancelled"},
    )
    engine._on_event(cancelled)

    assert [event.event_id for event in emitted_toasts] == ["cancel-event"]
    assert memory.get_proactive_event_by_id("ready-event")["message"] == "Echo is ready."
    assert memory.get_proactive_event_by_id("cancel-event")["message"] == "Your task was cancelled."
    engine.bus.unsubscribe("*", engine._on_event)


def test_toast_event_and_task_memories_support_identifier_lookup(tmp_path):
    event_memory = EventMemory(str(tmp_path / "events.json"))
    event_memory.add({"kind": "proactive", "event_id": "unrelated"})
    event_memory.add_proactive_event(
        SimpleNamespace(
            event_id="event-abc", deduplication_key="", type="task_completed",
            source="test", priority=2, requires_user_attention=False,
            data={"task_id": "task-abc"}, timestamp=time.time(), expires_at=time.time() + 60,
        ),
        "Your task is complete.",
    )
    assert event_memory.get_proactive_event_by_id("event-abc")["message"] == "Your task is complete."
    assert event_memory.get_proactive_event_by_id("missing") is None

    task_memory = TaskMemory(str(tmp_path / "tasks.json"))
    task_memory._save_all({
        "active_tasks": {"task-live": {"task_id": "task-live", "status": "waiting_confirmation"}},
        "history": [{"task_id": "task-done", "status": "completed", "final_result": "Done."}],
    })
    assert task_memory.get_task_by_id("task-live")["status"] == "waiting_confirmation"
    assert task_memory.get_task_by_id("task-done")["final_result"] == "Done."
    assert task_memory.get_task_by_id("missing") is None


def test_activation_opens_existing_chat_and_appends_stored_result():
    class ChatStub:
        def __init__(self):
            self.calls = []

        def isMinimized(self):
            return False

        def isVisible(self):
            return False

        def show(self):
            self.calls.append("show")

        def showNormal(self):
            self.calls.append("restore")

        def raise_(self):
            self.calls.append("raise")

        def activateWindow(self):
            self.calls.append("activate")

        def winId(self):
            return 123

        def append_message(self, text, **kwargs):
            self.calls.append((text, kwargs))

    chat = ChatStub()
    controller = SimpleNamespace(
        chat=chat,
        chat_state=ChatState.HIDDEN,
        _notification_result=lambda _payload: "Your task is complete: ProactiveTest3.txt.",
        _sync_presence_focus=MagicMock(),
    )

    with patch("interfaces.qt_app.sys.platform", "win32"), patch(
        "interfaces.qt_app._request_windows_foreground"
    ) as foreground:
        EchoUIController._on_toast_activation(controller, {"event_id": "event-1"})
    foreground.assert_called_once_with(123)

    assert controller.chat is chat
    assert controller.chat_state == ChatState.VISIBLE
    assert chat.calls[:3] == ["show", "raise", "activate"]
    assert chat.calls[3] == (
        "Your task is complete: ProactiveTest3.txt.",
        {},
    )
    controller._sync_presence_focus.assert_called_once_with()
