"""Coarse local battery and storage threshold checks for proactive events."""

import threading
import time

from brain.presence.event_bus import PresenceEvent, PresenceEventBus
from brain.presence.proactive_policy import EventType


class ProactiveSystemMonitor:
    """Poll only cheap local counters; never scans processes or the filesystem."""

    INTERVAL_SECONDS = 300
    STORAGE_WARNING_BYTES = 10 * 1024 ** 3
    STORAGE_RECOVERY_BYTES = 12 * 1024 ** 3

    def __init__(self, bus=None, battery_reader=None, storage_reader=None, interval_seconds=None):
        self.bus = bus or PresenceEventBus()
        self.battery_reader = battery_reader or self._read_battery
        self.storage_reader = storage_reader or self._read_storage
        self.interval_seconds = max(30.0, float(interval_seconds or self.INTERVAL_SECONDS))
        self._stop = threading.Event()
        self._thread = None
        self._lock = threading.Lock()
        self._battery_bucket = None
        self._battery_transition = 0
        self._storage_warning_active = False
        self._storage_transition = 0

    @staticmethod
    def _read_battery():
        try:
            import psutil
            battery = psutil.sensors_battery()
            if battery is None:
                return None
            return {"percent": float(battery.percent), "charging": bool(battery.power_plugged)}
        except Exception:
            return None

    @staticmethod
    def _read_storage():
        try:
            import psutil
            usage = psutil.disk_usage("C:\\")
            return {"total": int(usage.total), "free": int(usage.free), "used_percent": float(usage.percent)}
        except Exception:
            return None

    def start(self):
        with self._lock:
            if self._thread and self._thread.is_alive():
                return False
            self._stop.clear()
            self._thread = threading.Thread(target=self._run, name="EchoProactiveSystemMonitor", daemon=True)
            self._thread.start()
            return True

    def stop(self, timeout=2.0):
        self._stop.set()
        thread = self._thread
        if thread and thread is not threading.current_thread():
            thread.join(timeout=max(0.0, timeout))

    def _run(self):
        while not self._stop.is_set():
            try:
                self.poll_once()
            except Exception:
                pass
            self._stop.wait(self.interval_seconds)

    def poll_once(self):
        """Sample local state once; injectable readers keep tests hermetic."""
        self._poll_battery(self.battery_reader())
        self._poll_storage(self.storage_reader())

    def _poll_battery(self, snapshot):
        if not snapshot:
            return
        try:
            percent = max(0.0, min(100.0, float(snapshot["percent"])))
        except (KeyError, TypeError, ValueError):
            return
        bucket = "critical" if percent <= 10 else ("low" if percent <= 20 else "normal")
        previous = self._battery_bucket
        self._battery_bucket = bucket
        if previous == bucket or bucket == "normal":
            return
        self._battery_transition += 1
        self.bus.emit(PresenceEvent(
            type=EventType.BATTERY_CHANGED.value,
            source="local_system_monitor",
            data={"percent": percent, "charging": bool(snapshot.get("charging", False)), "threshold": bucket},
            deduplication_key=f"battery:{bucket}:{self._battery_transition}",
            deduplication_seconds=60,
            expires_at=time.time() + 24 * 60 * 60,
        ))

    def _poll_storage(self, snapshot):
        if not snapshot:
            return
        try:
            free = int(snapshot["free"])
            used_percent = float(snapshot["used_percent"])
        except (KeyError, TypeError, ValueError):
            return
        critical = free <= self.STORAGE_WARNING_BYTES or used_percent >= 95.0
        recovered = free >= self.STORAGE_RECOVERY_BYTES and used_percent < 93.0
        if critical and not self._storage_warning_active:
            self._storage_warning_active = True
            self._storage_transition += 1
            free_gb = free / (1024 ** 3)
            self.bus.emit(PresenceEvent(
                type=EventType.STORAGE_WARNING.value,
                source="local_system_monitor",
                data={"drive": "C:", "free_bytes": free, "free_gb": free_gb, "used_percent": used_percent},
                deduplication_key=f"storage:C:critical:{self._storage_transition}",
                deduplication_seconds=60,
                expires_at=time.time() + 24 * 60 * 60,
            ))
        elif recovered:
            self._storage_warning_active = False
