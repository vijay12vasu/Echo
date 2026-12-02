import logging
import queue
import threading
import time

import pytest
from PySide6.QtCore import QCoreApplication, QObject, Qt, Slot

from interfaces.hotkeys import GlobalHotkey, HOTKEY_ID, WM_HOTKEY
from interfaces.qt_app import HotkeyBridge


class FakeWin32Api:
    """Simulates the Win32 registration and message queue at the API boundary."""

    def __init__(self, failures=()):
        self.failures = set(failures)
        self.messages = queue.Queue()
        self.lock = threading.Lock()
        self.register_count = 0
        self.unregister_count = 0
        self.active = False

    def current_thread_id(self):
        return threading.get_ident()

    def create_message_queue(self):
        return None

    def register(self):
        with self.lock:
            self.register_count += 1
            if self.register_count in self.failures or self.active:
                return False, 1409
            self.active = True
            return True, 0

    def get_message(self):
        return self.messages.get(timeout=1.0)

    def post_quit(self, _thread_id):
        self.messages.put((0, 0, 0, 0))
        return True

    def unregister(self):
        with self.lock:
            self.unregister_count += 1
            self.active = False
        return True, 0

    def press_hotkey(self):
        self.messages.put((1, WM_HOTKEY, HOTKEY_ID, 0))

    def fail_listener(self):
        self.messages.put((-1, 0, 0, 123))


def _wait_for(predicate, timeout=1.5):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if predicate():
            return True
        time.sleep(0.005)
    return bool(predicate())


def _manager(api, callback=lambda: None, **kwargs):
    return GlobalHotkey(
        callback,
        api=api,
        logger=logging.getLogger("echo.hotkey.test"),
        retry_delay=0.005,
        monitor_interval=0.02,
        startup_timeout=0.5,
        **kwargs,
    )


def test_registration_succeeds_and_is_logged(caplog):
    api = FakeWin32Api()
    manager = _manager(api)
    with caplog.at_level(logging.INFO, logger="echo.hotkey.test"):
        manager.start()
        assert manager.start() is False
        try:
            assert _wait_for(lambda: manager.is_registered)
            assert api.register_count == 1
            assert "HOTKEY_REGISTER_SUCCESS" in caplog.text
        finally:
            manager.stop()


def test_registration_failure_is_detected_and_retries_are_bounded(caplog):
    api = FakeWin32Api(failures=range(1, 10))
    manager = _manager(api, startup_attempts=2, recovery_attempts=0)
    with caplog.at_level(logging.ERROR, logger="echo.hotkey.test"):
        manager.start()
        try:
            assert _wait_for(lambda: manager.failure_reported)
            assert api.register_count == 2
            assert "winerror=1409" in caplog.text
            assert "state=persistent_failure" in caplog.text
        finally:
            manager.stop()


def test_callback_emits_queued_qt_signal_to_gui_thread():
    app = QCoreApplication.instance() or QCoreApplication([])
    bridge = HotkeyBridge()
    main_thread = threading.get_ident()
    delivered = threading.Event()
    handler_threads = []

    class Receiver(QObject):
        @Slot()
        def on_hotkey(self):
            handler_threads.append(threading.get_ident())
            delivered.set()

    receiver = Receiver()
    bridge.toggle_chat.connect(receiver.on_hotkey, Qt.QueuedConnection)
    api = FakeWin32Api()
    manager = _manager(api, bridge.toggle_chat.emit)
    manager.start()
    try:
        assert _wait_for(lambda: manager.is_registered)
        api.press_hotkey()
        deadline = time.monotonic() + 1.0
        while not delivered.is_set() and time.monotonic() < deadline:
            app.processEvents()
            time.sleep(0.005)
        assert delivered.is_set()
        assert handler_threads == [main_thread]
    finally:
        manager.stop()


def test_listener_remains_active_after_hotkey_callback():
    api = FakeWin32Api()
    received = []
    manager = _manager(api, lambda: received.append("event"))
    manager.start()
    try:
        assert _wait_for(lambda: manager.is_registered)
        api.press_hotkey()
        api.press_hotkey()
        assert _wait_for(lambda: len(received) == 2)
        assert manager.is_registered
        assert manager._listener_thread.is_alive()
    finally:
        manager.stop()


def test_listener_cleanup_unregisters_during_shutdown():
    api = FakeWin32Api()
    manager = _manager(api)
    manager.start()
    assert _wait_for(lambda: manager.is_registered)

    manager.stop()

    assert not manager.is_registered
    assert not api.active
    assert api.unregister_count == 1


def test_restart_after_cleanup_creates_one_new_registration():
    api = FakeWin32Api()
    first = _manager(api)
    first.start()
    assert _wait_for(lambda: first.is_registered)
    first.stop()

    replacement = _manager(api)
    replacement.start()
    try:
        assert _wait_for(lambda: replacement.is_registered)
        assert api.register_count == 2
        assert api.active
    finally:
        replacement.stop()


def test_listener_recovery_is_bounded_after_unexpected_exit():
    api = FakeWin32Api(failures={2, 3})
    manager = _manager(api, recovery_attempts=2)
    manager.start()
    try:
        assert _wait_for(lambda: manager.is_registered)
        api.fail_listener()
        assert _wait_for(lambda: manager.failure_reported)
        assert manager.recovery_attempts == 2
        assert api.register_count == 3
        assert not manager.is_registered
    finally:
        manager.stop()


def test_hotkey_while_busy_does_not_stop_listener():
    api = FakeWin32Api()
    busy = threading.Event()
    seen_while_busy = threading.Event()

    def callback():
        if busy.is_set():
            seen_while_busy.set()

    manager = _manager(api, callback)
    manager.start()
    try:
        assert _wait_for(lambda: manager.is_registered)
        busy.set()
        api.press_hotkey()
        assert seen_while_busy.wait(1.0)
        assert manager.is_registered
        assert manager._listener_thread.is_alive()
    finally:
        manager.stop()


def test_callback_exception_is_logged_without_killing_listener(caplog):
    api = FakeWin32Api()
    calls = []

    def callback():
        calls.append("called")
        if len(calls) == 1:
            raise RuntimeError("bridge unavailable")

    manager = _manager(api, callback)
    with caplog.at_level(logging.ERROR, logger="echo.hotkey.test"):
        manager.start()
        try:
            assert _wait_for(lambda: manager.is_registered)
            api.press_hotkey()
            api.press_hotkey()
            assert _wait_for(lambda: len(calls) == 2)
            assert manager.is_registered
            assert manager._listener_thread.is_alive()
            assert "HOTKEY_EXCEPTION stage=callback" in caplog.text
        finally:
            manager.stop()

