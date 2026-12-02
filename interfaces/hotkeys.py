"""Reliable lifecycle wrapper for Echo's Windows global hotkey."""

import ctypes
import logging
import threading
from ctypes import wintypes


HOTKEY_LABEL = "Ctrl+Shift+Space"
HOTKEY_ID = 1
WM_HOTKEY = 0x0312
WM_QUIT = 0x0012
MOD_CONTROL = 0x0002
MOD_SHIFT = 0x0004
MOD_NOREPEAT = 0x4000
VK_SPACE = 0x20


def configure_hotkey_logger(log_dir):
    """Write lifecycle diagnostics to a rotating file without logging key content."""
    import os
    from logging.handlers import RotatingFileHandler

    os.makedirs(log_dir, exist_ok=True)
    logger = logging.getLogger("echo.hotkey")
    logger.setLevel(logging.INFO)
    if not any(getattr(handler, "_echo_hotkey_handler", False) for handler in logger.handlers):
        handler = RotatingFileHandler(
            os.path.join(log_dir, "echo_hotkey.log"),
            maxBytes=1_000_000,
            backupCount=2,
            encoding="utf-8",
        )
        handler._echo_hotkey_handler = True
        handler.setFormatter(logging.Formatter("%(asctime)s %(levelname)s %(message)s"))
        logger.addHandler(handler)
    return logger


class _Win32HotkeyApi:
    """Small Win32 adapter; registration and its message queue share one thread."""

    def __init__(self):
        if not hasattr(ctypes, "WinDLL"):
            raise OSError("Windows RegisterHotKey is only available on Windows")
        self._user32 = ctypes.WinDLL("user32", use_last_error=True)
        self._kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)

        self._user32.PeekMessageW.argtypes = [
            ctypes.POINTER(wintypes.MSG), wintypes.HWND, wintypes.UINT,
            wintypes.UINT, wintypes.UINT,
        ]
        self._user32.PeekMessageW.restype = wintypes.BOOL
        self._user32.RegisterHotKey.argtypes = [
            wintypes.HWND, ctypes.c_int, wintypes.UINT, wintypes.UINT,
        ]
        self._user32.RegisterHotKey.restype = wintypes.BOOL
        self._user32.UnregisterHotKey.argtypes = [wintypes.HWND, ctypes.c_int]
        self._user32.UnregisterHotKey.restype = wintypes.BOOL
        self._user32.GetMessageW.argtypes = [
            ctypes.POINTER(wintypes.MSG), wintypes.HWND, wintypes.UINT,
            wintypes.UINT,
        ]
        self._user32.GetMessageW.restype = ctypes.c_int
        self._user32.PostThreadMessageW.argtypes = [
            wintypes.DWORD, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM,
        ]
        self._user32.PostThreadMessageW.restype = wintypes.BOOL
        self._kernel32.GetCurrentThreadId.restype = wintypes.DWORD

    def current_thread_id(self):
        return int(self._kernel32.GetCurrentThreadId())

    def create_message_queue(self):
        msg = wintypes.MSG()
        self._user32.PeekMessageW(ctypes.byref(msg), None, 0, 0, 0)

    def register(self):
        modifiers = MOD_CONTROL | MOD_SHIFT | MOD_NOREPEAT
        ok = bool(self._user32.RegisterHotKey(None, HOTKEY_ID, modifiers, VK_SPACE))
        return ok, 0 if ok else ctypes.get_last_error()

    def get_message(self):
        msg = wintypes.MSG()
        result = int(self._user32.GetMessageW(ctypes.byref(msg), None, 0, 0))
        error = ctypes.get_last_error() if result == -1 else 0
        return result, int(msg.message), int(msg.wParam), error

    def post_quit(self, thread_id):
        return bool(self._user32.PostThreadMessageW(thread_id, WM_QUIT, 0, 0))

    def unregister(self):
        ok = bool(self._user32.UnregisterHotKey(None, HOTKEY_ID))
        return ok, 0 if ok else ctypes.get_last_error()


class GlobalHotkey:
    """Owns one RegisterHotKey listener and retries unexpected failure a bounded number of times."""

    def __init__(
        self,
        callback,
        api=None,
        logger=None,
        startup_attempts=3,
        recovery_attempts=2,
        retry_delay=0.25,
        monitor_interval=2.0,
        startup_timeout=3.0,
    ):
        self.callback = callback
        self.api = api or _Win32HotkeyApi()
        self.logger = logger or logging.getLogger("echo.hotkey")
        self.startup_attempts = max(1, int(startup_attempts))
        self.max_recovery_attempts = max(0, int(recovery_attempts))
        self.retry_delay = max(0.0, float(retry_delay))
        self.monitor_interval = max(0.01, float(monitor_interval))
        self.startup_timeout = max(0.05, float(startup_timeout))

        self._lock = threading.RLock()
        self._stop = threading.Event()
        self._registered = threading.Event()
        self._failure_reported = threading.Event()
        self._started = False
        self._stopping = False
        self._recovery_attempts = 0
        self._listener_thread = None
        self._listener_thread_id = None
        self._last_registration_error = None
        self._supervisor_thread = None

    @property
    def is_registered(self):
        return self._registered.is_set()

    @property
    def recovery_attempts(self):
        return self._recovery_attempts

    @property
    def failure_reported(self):
        return self._failure_reported.is_set()

    def start(self):
        with self._lock:
            if self._started or self._stopping:
                return False
            self._started = True
            self.logger.info("HOTKEY_REGISTER_START hotkey=%s", HOTKEY_LABEL)
            self._supervisor_thread = threading.Thread(
                target=self._supervise,
                name="EchoHotkeySupervisor",
                daemon=True,
            )
            self._supervisor_thread.start()
            return True

    def _supervise(self):
        self._launch_with_retries(self.startup_attempts)

        while not self._stop.wait(self.monitor_interval):
            with self._lock:
                listener = self._listener_thread
                stopping = self._stopping
            if stopping:
                return
            if listener is not None and listener.is_alive():
                continue

            if self._recovery_attempts >= self.max_recovery_attempts:
                self._report_persistent_failure()
                return

            self._recovery_attempts += 1
            self.logger.warning(
                "HOTKEY_LISTENER_STOPPED hotkey=%s recovery_attempt=%d",
                HOTKEY_LABEL,
                self._recovery_attempts,
            )
            if self._launch_with_retries(1):
                self._failure_reported.clear()
                self.logger.info("HOTKEY_RECOVERY_SUCCESS hotkey=%s", HOTKEY_LABEL)
            elif self._recovery_attempts >= self.max_recovery_attempts:
                self._report_persistent_failure()
                return

    def _launch_with_retries(self, attempts):
        for attempt in range(1, attempts + 1):
            if self._stop.is_set():
                return False
            if self._launch_listener():
                return True
            if attempt < attempts and self._stop.wait(self.retry_delay * attempt):
                return False
        return False

    def _launch_listener(self):
        ready = threading.Event()
        with self._lock:
            old_thread = self._listener_thread
            if old_thread is not None and old_thread.is_alive():
                return self._registered.is_set()
            self._registered.clear()
            self._last_registration_error = None
            listener = threading.Thread(
                target=self._listen,
                args=(ready,),
                name="EchoGlobalHotkey",
                daemon=True,
            )
            self._listener_thread = listener
            listener.start()

        if not ready.wait(self.startup_timeout):
            self.logger.error(
                "HOTKEY_REGISTER_FAILURE hotkey=%s reason=listener_start_timeout",
                HOTKEY_LABEL,
            )
            with self._lock:
                thread_id = self._listener_thread_id
            if thread_id:
                self.api.post_quit(thread_id)
            listener.join(timeout=1.0)
            return False

        if self._registered.is_set():
            self.logger.info("HOTKEY_REGISTER_SUCCESS hotkey=%s", HOTKEY_LABEL)
            return True
        return False

    def _listen(self, ready):
        registered = False
        unexpected_exit = False
        try:
            thread_id = self.api.current_thread_id()
            with self._lock:
                self._listener_thread_id = thread_id
            self.api.create_message_queue()
            registered, error_code = self.api.register()
            if not registered:
                self._last_registration_error = error_code
                self.logger.error(
                    "HOTKEY_REGISTER_FAILURE hotkey=%s winerror=%s",
                    HOTKEY_LABEL,
                    error_code,
                )
                ready.set()
                return

            self._registered.set()
            ready.set()
            while not self._stop.is_set():
                result, message, wparam, error_code = self.api.get_message()
                if result == -1:
                    raise OSError(error_code, "GetMessageW failed")
                if result == 0:
                    break
                if message == WM_HOTKEY and wparam == HOTKEY_ID:
                    self._handle_hotkey_event()
        except Exception as exc:
            unexpected_exit = not self._stop.is_set()
            self.logger.exception(
                "HOTKEY_EXCEPTION stage=listener exception_type=%s",
                type(exc).__name__,
            )
            ready.set()
        finally:
            self._registered.clear()
            ready.set()
            if registered:
                try:
                    ok, error_code = self.api.unregister()
                    if ok:
                        self.logger.info("HOTKEY_UNREGISTER hotkey=%s", HOTKEY_LABEL)
                    else:
                        self.logger.error(
                            "HOTKEY_EXCEPTION stage=unregister winerror=%s",
                            error_code,
                        )
                except Exception as exc:
                    self.logger.exception(
                        "HOTKEY_EXCEPTION stage=unregister exception_type=%s",
                        type(exc).__name__,
                    )
            if unexpected_exit:
                self.logger.error("HOTKEY_LISTENER_STOPPED hotkey=%s", HOTKEY_LABEL)

    def _handle_hotkey_event(self):
        self.logger.info("HOTKEY_EVENT_RECEIVED hotkey=%s", HOTKEY_LABEL)
        try:
            self.callback()
            self.logger.info("HOTKEY_SIGNAL_EMITTED hotkey=%s", HOTKEY_LABEL)
        except Exception as exc:
            # Keep the Win32 message loop alive even if the Qt bridge fails.
            self.logger.exception(
                "HOTKEY_EXCEPTION stage=callback exception_type=%s",
                type(exc).__name__,
            )

    def _report_persistent_failure(self):
        if not self._failure_reported.is_set():
            self._failure_reported.set()
            self.logger.critical(
                "HOTKEY_REGISTER_FAILURE hotkey=%s state=persistent_failure",
                HOTKEY_LABEL,
            )

    def stop(self):
        with self._lock:
            if self._stopping:
                return
            self._stopping = True
            self._stop.set()
            listener = self._listener_thread
            supervisor = self._supervisor_thread
            thread_id = self._listener_thread_id

        if listener and listener.is_alive() and thread_id:
            try:
                if not self.api.post_quit(thread_id):
                    self.logger.error("HOTKEY_EXCEPTION stage=stop reason=post_quit_failed")
            except Exception as exc:
                self.logger.exception(
                    "HOTKEY_EXCEPTION stage=stop exception_type=%s",
                    type(exc).__name__,
                )

        if listener and listener is not threading.current_thread():
            listener.join(timeout=2.0)
        if supervisor and supervisor is not threading.current_thread():
            supervisor.join(timeout=2.0)
        if listener and listener.is_alive():
            self.logger.error("HOTKEY_EXCEPTION stage=stop reason=listener_did_not_exit")
