import threading
import time

from PySide6.QtCore import QCoreApplication

from interfaces.qt_app import BrainBridge, _queue_chat_status_clear_if_current


def test_worker_status_clear_is_queued_to_gui_thread():
    app = QCoreApplication.instance() or QCoreApplication([])
    gui_thread_id = threading.get_ident()

    class ChatStub:
        _conversation_gen = 4

        def __init__(self):
            self.status_updates = []

        def set_status(self, text):
            self.status_updates.append((text, threading.get_ident()))

        def receive_response(self, text, generation):
            pass

    chat = ChatStub()
    bridge = BrainBridge(chat)

    worker = threading.Thread(
        target=_queue_chat_status_clear_if_current,
        args=(bridge, chat, 4),
    )
    worker.start()
    worker.join()

    assert chat.status_updates == []
    for _ in range(100):
        app.processEvents()
        if chat.status_updates:
            break
        time.sleep(0.005)

    assert chat.status_updates == [("", gui_thread_id)]


def test_worker_does_not_clear_status_for_a_newer_conversation():
    app = QCoreApplication.instance() or QCoreApplication([])

    class ChatStub:
        _conversation_gen = 5

        def set_status(self, text):
            raise AssertionError("A stale request must not change the UI status")

        def receive_response(self, text, generation):
            pass

    chat = ChatStub()
    bridge = BrainBridge(chat)
    worker = threading.Thread(
        target=_queue_chat_status_clear_if_current,
        args=(bridge, chat, 4),
    )
    worker.start()
    worker.join()
    app.processEvents()


def test_provider_status_is_queued_and_retained_for_its_response():
    app = QCoreApplication.instance() or QCoreApplication([])
    gui_thread_id = threading.get_ident()

    class ChatStub:
        _conversation_gen = 12

        def __init__(self):
            self.status_updates = []

        def set_status(self, text):
            self.status_updates.append((text, threading.get_ident()))

        def receive_response(self, text, generation):
            pass

    chat = ChatStub()
    bridge = BrainBridge(chat)

    def worker_publish():
        bridge.set_request_generation(12)
        bridge.publish_status("Local • Phi-4-mini")
        _queue_chat_status_clear_if_current(bridge, chat, 12)
        bridge.clear_request_generation()

    worker = threading.Thread(target=worker_publish)
    worker.start()
    worker.join()

    assert chat.status_updates == []
    for _ in range(100):
        app.processEvents()
        if chat.status_updates:
            break
        time.sleep(0.005)

    assert chat.status_updates == [("Local • Phi-4-mini", gui_thread_id)]


def test_worker_proactive_event_is_queued_to_gui_thread():
    from brain.presence.event_bus import PresenceEvent

    app = QCoreApplication.instance() or QCoreApplication([])
    gui_thread_id = threading.get_ident()

    class ChatStub:
        def __init__(self):
            self.messages = []

        def append_message(self, text, **kwargs):
            self.messages.append((text, kwargs, threading.get_ident()))

        def set_status(self, _text):
            pass

        def receive_response(self, _text, _generation):
            pass

    chat = ChatStub()
    bridge = BrainBridge(chat)
    event = PresenceEvent(type="storage_warning", source="test")

    worker = threading.Thread(
        target=lambda: bridge.proactive_signal.emit(event, "C: drive storage is getting low.")
    )
    worker.start()
    worker.join()
    assert not chat.messages

    for _ in range(100):
        app.processEvents()
        if chat.messages:
            break
        time.sleep(0.005)

    assert len(chat.messages) == 1
    text, kwargs, thread_id = chat.messages[0]
    assert "C: drive storage" in text
    assert kwargs == {"is_system": True, "is_proactive": True}
    assert thread_id == gui_thread_id


def test_worker_proactive_chat_delivery_is_queued_to_gui_thread():
    from brain.presence.event_bus import PresenceEvent

    app = QCoreApplication.instance() or QCoreApplication([])
    gui_thread_id = threading.get_ident()

    class ChatStub:
        def __init__(self):
            self.messages = []

        def append_message(self, text):
            self.messages.append((text, threading.get_ident()))

        def set_status(self, _text):
            pass

        def receive_response(self, _text, _generation):
            pass

    chat = ChatStub()
    bridge = BrainBridge(chat)
    callback_threads = []
    bridge.proactive_chat_handler = lambda _event, message: (
        callback_threads.append(threading.get_ident()), chat.append_message(message)
    )
    event = PresenceEvent(type="task_completed", source="test")

    worker = threading.Thread(target=lambda: bridge.proactive_chat_signal.emit(event, "Your task is complete."))
    worker.start()
    worker.join()
    assert chat.messages == []

    for _ in range(100):
        app.processEvents()
        if chat.messages:
            break
        time.sleep(0.005)

    assert chat.messages == [("Your task is complete.", gui_thread_id)]
    assert callback_threads == [gui_thread_id]
