"""Small private ledger for explicit, short-lived user intentions."""

import json
import os
import re
import threading
import time
import uuid

from config.constants import INTENTIONS_FILE


_EXPLICIT_INTENTION = re.compile(
    r"\b(?:i(?:'|’)ll|i will|remind me to)\s+"
    r"(?P<action>(?:check|look at|review|open|read|finish|return to|visit|call|email)\b[^.!?\n]{1,180})"
    r"(?:(?:\s+)(?:later|after this task|after that|tomorrow|tonight|this evening))?",
    re.IGNORECASE,
)


class ProactiveIntentionMemory:
    """Stores only explicit future-action phrases; entries expire after seven days."""

    MAX_ITEMS = 50
    TTL_SECONDS = 7 * 24 * 60 * 60

    def __init__(self, file_path=None, clock=time.time):
        self.file = file_path or INTENTIONS_FILE
        self.clock = clock
        self._lock = threading.RLock()

    def capture(self, user_text, conversation_id=""):
        text = str(user_text or "")[:2000]
        match = _EXPLICIT_INTENTION.search(text)
        if not match:
            return None
        intention = re.sub(r"\s+", " ", match.group("action")).strip(" ,.")
        intention = re.sub(r"\s+(?:later|after this task|after that|tomorrow|tonight|this evening)$", "", intention, flags=re.IGNORECASE).strip()
        if len(intention) < 4:
            return None
        now = self.clock()
        item = {"id": str(uuid.uuid4()), "text": intention[:180],
                "conversation_id": str(conversation_id or "")[:80],
                "created_at": now, "expires_at": now + self.TTL_SECONDS,
                "trigger": "after_task" if re.search(r"\bafter this task\b", match.group(0), re.IGNORECASE) else "later",
                "status": "pending"}
        with self._lock:
            rows = self._load_unlocked(now)
            if any(row["text"].casefold() == item["text"].casefold() for row in rows):
                return next(row for row in rows if row["text"].casefold() == item["text"].casefold())
            rows.append(item)
            self._write_unlocked(rows[-self.MAX_ITEMS:])
        return dict(item)

    def pending(self, limit=20):
        with self._lock:
            rows = self._load_unlocked(self.clock())
            return [dict(item) for item in reversed(rows) if item.get("status") == "pending"][:max(1, min(50, int(limit)))]

    def complete(self, intention_id):
        with self._lock:
            rows = self._load_unlocked(self.clock())
            found = False
            for item in rows:
                if item.get("id") == str(intention_id):
                    item["status"] = "completed"
                    found = True
            if found:
                self._write_unlocked(rows)
            return found

    def consume_after_task(self):
        """Consume one explicit 'after this task' intention for a completion follow-up."""
        with self._lock:
            rows = self._load_unlocked(self.clock())
            item = next((row for row in rows if row.get("status") == "pending"
                         and row.get("trigger") == "after_task"), None)
            if not item:
                return None
            item["status"] = "completed"
            self._write_unlocked(rows)
            return str(item.get("text", ""))

    def _load_unlocked(self, now):
        try:
            with open(self.file, "r", encoding="utf-8") as stream:
                rows = json.load(stream)
        except (OSError, json.JSONDecodeError):
            rows = []
        rows = [row for row in rows if isinstance(row, dict) and
                float(row.get("expires_at", 0) or 0) > now]
        return rows[-self.MAX_ITEMS:]

    def _write_unlocked(self, rows):
        os.makedirs(os.path.dirname(os.path.abspath(self.file)), exist_ok=True)
        temporary = self.file + ".tmp"
        with open(temporary, "w", encoding="utf-8") as stream:
            json.dump(rows, stream, indent=2, ensure_ascii=False)
        os.replace(temporary, self.file)
