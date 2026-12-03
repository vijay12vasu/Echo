import json
import os
import threading
from datetime import datetime, timezone

from config.constants import EVENTS_FILE


class EventMemory:

    MAX_EVENTS = 100
    PROACTIVE_TTL_SECONDS = 30 * 24 * 60 * 60

    def __init__(self, file_path=None):

        self.file = file_path or EVENTS_FILE
        self._lock = threading.RLock()

        print(f"[EventMemory] Using file: {self.file}")

        if not os.path.exists(self.file):
            with open(self.file, "w") as f:
                json.dump([], f)

    def add(self, event):
        with self._lock:
            data = self._load_unlocked()
            data.append({
                "time": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
                "event": event
            })
            self._write_unlocked(data[-self.MAX_EVENTS:])

    def add_proactive_event(self, event, message):
        """Persist an important system event with a bounded expiry."""
        event_data = {
            "kind": "proactive",
            "event_id": event.event_id,
            "deduplication_key": event.deduplication_key,
            "type": event.type,
            "source": event.source,
            "priority": int(event.priority),
            "requires_user_attention": bool(event.requires_user_attention),
            "requires_user_input": bool(getattr(event, "requires_user_input", False)),
            "related_task_id": str((event.data or {}).get("task_id") or (event.data or {}).get("run_id") or ""),
            "delivery_mode": str(getattr(event, "delivery_mode", "")),
            "delivery_state": str(getattr(event, "delivery_state", "recorded")),
            "delivered": bool(getattr(event, "delivered", False)),
            "cooldown_seconds": max(0.0, float(getattr(event, "cooldown_seconds", 0.0) or 0.0)),
            "payload": event.data,
            "message": str(message)[:500],
            "timestamp": datetime.fromtimestamp(event.timestamp, timezone.utc).isoformat(),
            "expires_at": datetime.fromtimestamp(
                event.expires_at or (event.timestamp + self.PROACTIVE_TTL_SECONDS), timezone.utc
            ).isoformat(),
        }
        with self._lock:
            data = self._load_unlocked()
            if any(
                row.get("event", {}).get("kind") == "proactive"
                and row.get("event", {}).get("event_id") == event.event_id
                for row in data
            ):
                return False
            data.append({"time": datetime.now().strftime("%Y-%m-%d %H:%M:%S"), "event": event_data})
            self._write_unlocked(data[-self.MAX_EVENTS:])
        return True

    def recent_proactive(self, limit=10, warning_only=False, query=""):
        """Return unexpired proactive entries newest first."""
        now = datetime.now(timezone.utc)
        query = str(query or "").strip().casefold()
        with self._lock:
            rows = self._load_unlocked()
        matches = []
        for row in reversed(rows):
            event = row.get("event", {})
            if event.get("kind") != "proactive":
                continue
            try:
                expires = datetime.fromisoformat(event.get("expires_at", ""))
                if expires.tzinfo is None:
                    expires = expires.replace(tzinfo=timezone.utc)
            except (TypeError, ValueError):
                continue
            if expires <= now:
                continue
            if warning_only and int(event.get("priority", 4)) > 1:
                continue
            searchable = f"{event.get('type', '')} {event.get('message', '')} {event.get('payload', {})}".casefold()
            if query and query not in searchable:
                continue
            matches.append(event)
            if len(matches) >= max(1, min(100, int(limit))):
                break
        return matches

    def latest_proactive(self):
        events = self.recent_proactive(limit=1)
        return events[0] if events else None

    def get_proactive_event_by_id(self, event_id):
        """Look up one unexpired proactive event by its opaque activation ID."""
        if not event_id:
            return None
        target = str(event_id)
        return next((
            event for event in self.recent_proactive(limit=self.MAX_EVENTS)
            if str(event.get("event_id", "")) == target
        ), None)

    def _load_unlocked(self):
        try:
            with open(self.file, "r", encoding="utf-8") as f:
                payload = json.load(f)
            return payload if isinstance(payload, list) else []
        except (OSError, json.JSONDecodeError):
            return []

    def _write_unlocked(self, data):
        os.makedirs(os.path.dirname(os.path.abspath(self.file)), exist_ok=True)
        temporary = self.file + ".tmp"
        with open(temporary, "w", encoding="utf-8") as f:
            json.dump(data, f, indent=4, ensure_ascii=False)
        os.replace(temporary, self.file)

    def load(self):
        with self._lock:
            return self._load_unlocked()
