import json
import os
import re
import threading
from datetime import datetime, timedelta, timezone

from config.constants import PROFILE_FILE


class ProfileMemory:

    MAX_PREFERENCES = 30
    PREFERENCE_TTL_DAYS = 365
    MAX_MEMORY_SUMMARY_CHARS = 600
    _RESERVED = "_echo_preferences_v1"
    _SUMMARY_KEY = "_echo_memory_summary_v1"
    _SECRET = re.compile(r"(?i)(?:password|passcode|api[_ -]?key|access[_ -]?token|refresh[_ -]?token|secret|credential)")
    _SECRET_VALUE = re.compile(
        r"(?i)\b(?:sk-[a-z0-9_-]{12,}|gh[pousr]_[a-z0-9]{12,}|github_pat_[a-z0-9_]{12,}|"
        r"xox[baprs]-[a-z0-9-]{12,}|akia[a-z0-9]{12,}|eyj[a-z0-9_-]{20,})\b"
    )

    def __init__(self):

        self.file = PROFILE_FILE
        self._lock = threading.RLock()

        print(f"[ProfileMemory] Using file: {self.file}")

        if not os.path.exists(self.file):
            with open(self.file, "w") as f:
                json.dump({}, f)

    def _load_raw(self):
        try:
            with open(self.file, "r", encoding="utf-8") as f:
                data = json.load(f)
            return data if isinstance(data, dict) else {}
        except (OSError, json.JSONDecodeError):
            return {}

    def load(self):
        """Return legacy profile fields plus sanitized, current preferences."""
        with self._lock:
            data = self._load_raw()
            preferences = self._current_preferences(data)
            data.pop(self._RESERVED, None)
            data.pop(self._SUMMARY_KEY, None)
            if preferences:
                data["preferences"] = [
                    {key: item.get(key) for key in ("key", "value", "source", "confidence", "updated_at")}
                    for item in preferences
                ]
            return data

    def save(self, data):
        with self._lock, open(self.file, "w", encoding="utf-8") as f:
            json.dump(data, f, indent=4)

    def remember(self, key, value):
        with self._lock:
            data = self._load_raw()
            data[str(key)] = value
            with open(self.file, "w", encoding="utf-8") as f:
                json.dump(data, f, indent=4)

    def recall(self, key):
        data = self.load()
        return data.get(key)

    def get_memory_summary(self) -> str:
        """Return compact synthesized user summary stored in profile.json."""
        with self._lock:
            data = self._load_raw()
            summary = str(data.get(self._SUMMARY_KEY) or "").strip()
            return summary[:self.MAX_MEMORY_SUMMARY_CHARS]

    def set_memory_summary(self, summary: str) -> str:
        """Persist compact synthesized user summary (<= 600 chars) without touching preferences."""
        clean = " ".join(str(summary or "").strip().split())
        if len(clean) > self.MAX_MEMORY_SUMMARY_CHARS:
            clean = clean[:self.MAX_MEMORY_SUMMARY_CHARS - 3].rstrip(" ,.;") + "..."
        if self._SECRET.search(clean) or self._SECRET_VALUE.search(clean):
            return ""
        with self._lock:
            data = self._load_raw()
            if clean:
                data[self._SUMMARY_KEY] = clean
            else:
                data.pop(self._SUMMARY_KEY, None)
            with open(self.file, "w", encoding="utf-8") as f:
                json.dump(data, f, indent=4)
        return clean

    @staticmethod
    def _safe_preference(key, value):
        key = " ".join(str(key or "").strip().lower().split())[:60]
        value = " ".join(str(value or "").strip().split())[:240]
        if (not key or not value or ProfileMemory._SECRET.search(key)
                or ProfileMemory._SECRET.search(value) or ProfileMemory._SECRET_VALUE.search(value)):
            return None
        return key, value

    def remember_preference(self, key, value, *, source="explicit", confidence=None):
        """Store a bounded low-risk preference; explicit user corrections win."""
        safe = self._safe_preference(key, value)
        if not safe or source not in {"explicit", "inferred"}:
            return False
        key, value = safe
        confidence = float(confidence if confidence is not None else (1.0 if source == "explicit" else 0.5))
        confidence = max(0.0, min(1.0, confidence))
        if source == "inferred":
            confidence = min(confidence, 0.79)
        now = datetime.now(timezone.utc)
        with self._lock:
            data = self._load_raw()
            entries = self._current_preferences(data)
            old = next((item for item in entries if item.get("key") == key), None)
            if old and old.get("source") == "explicit" and source == "inferred":
                # Allow an explicit-source check to guard inferred guesses, unless overridden explicitly
                return False
            updated = {
                "key": key,
                "value": value,
                "source": source,
                "confidence": max(confidence, float(old.get("confidence", 0)) if old and old.get("source") == source else 0),
                "updated_at": now.isoformat(),
                "expires_at": (now + timedelta(days=self.PREFERENCE_TTL_DAYS)).isoformat(),
                "reinforcement_count": (int(old.get("reinforcement_count", 0) or 0) + 1) if old else 0,
                "last_accessed_at": now.isoformat(),
            }
            entries = [item for item in entries if item.get("key") != key]
            entries.append(updated)
            data[self._RESERVED] = entries[-self.MAX_PREFERENCES:]
            with open(self.file, "w", encoding="utf-8") as f:
                json.dump(data, f, indent=4)
        return True

    def forget_preference(self, key):
        target = " ".join(str(key or "").strip().lower().split())
        with self._lock:
            data = self._load_raw()
            entries = data.get(self._RESERVED, [])
            kept = [item for item in entries if item.get("key") != target]
            data[self._RESERVED] = kept
            with open(self.file, "w", encoding="utf-8") as f:
                json.dump(data, f, indent=4)
            return len(kept) != len(entries)

    def preferences(self):
        with self._lock:
            return list(self._current_preferences(self._load_raw()))

    def list_entries(self):
        """Return all visible preference and legacy user fact entries for UI inspection/editing."""
        with self._lock:
            raw = self._load_raw()
            entries = []
            seen_keys = set()
            for item in self._current_preferences(raw):
                k = str(item.get("key") or "").strip()
                v = str(item.get("value") or "").strip()
                if not k or not v:
                    continue
                seen_keys.add(k.lower())
                entries.append({
                    "key": k,
                    "value": v,
                    "source": str(item.get("source") or "explicit"),
                    "updated_at": str(item.get("updated_at") or ""),
                    "kind": "preference",
                })
            for k, v in raw.items():
                if k in {self._RESERVED, self._SUMMARY_KEY, "_meta", "preferences"}:
                    continue
                key_str = str(k or "").strip()
                if not key_str or key_str.lower() in seen_keys:
                    continue
                if isinstance(v, (dict, list)):
                    val_str = json.dumps(v, ensure_ascii=False)
                else:
                    val_str = str(v or "").strip()
                if not val_str:
                    continue
                if self._SECRET.search(key_str) or self._SECRET.search(val_str) or self._SECRET_VALUE.search(val_str):
                    continue
                entries.append({
                    "key": key_str,
                    "value": val_str,
                    "source": "legacy",
                    "updated_at": "",
                    "kind": "legacy",
                })
            return entries

    def upsert_entry(self, key: str, value: str, *, source: str = "manual_ui") -> bool:
        """Create or update a profile preference/fact atomically from UI or manual edit."""
        clean_key = " ".join(str(key or "").strip().split())
        clean_val = " ".join(str(value or "").strip().split())
        if not clean_key or not clean_val:
            return False
        if self._SECRET.search(clean_key) or self._SECRET.search(clean_val) or self._SECRET_VALUE.search(clean_val):
            return False
        # Remove any matching legacy top-level key before saving explicit preference
        with self._lock:
            raw = self._load_raw()
            norm_target = clean_key.lower()
            removed_legacy = False
            for existing_k in list(raw.keys()):
                if existing_k in {self._RESERVED, self._SUMMARY_KEY, "_meta", "preferences"}:
                    continue
                if str(existing_k).strip().lower() == norm_target:
                    raw.pop(existing_k, None)
                    removed_legacy = True
            if removed_legacy:
                with open(self.file, "w", encoding="utf-8") as f:
                    json.dump(raw, f, indent=4)
        ok = self.remember_preference(clean_key, clean_val, source="explicit", confidence=1.0)
        if ok and source == "manual_ui":
            with self._lock:
                raw = self._load_raw()
                entries = raw.get(self._RESERVED, [])
                if isinstance(entries, list):
                    for item in entries:
                        if isinstance(item, dict) and item.get("key") == norm_target:
                            item["ui_source"] = "manual_ui"
                    with open(self.file, "w", encoding="utf-8") as f:
                        json.dump(raw, f, indent=4)
        return ok

    def delete_entry(self, key: str) -> bool:
        """Delete a preference or legacy user fact cleanly by key."""
        target = " ".join(str(key or "").strip().lower().split())
        if not target:
            return False
        deleted = False
        with self._lock:
            raw = self._load_raw()
            entries = raw.get(self._RESERVED, [])
            if isinstance(entries, list):
                kept = [
                    item for item in entries
                    if not (isinstance(item, dict) and " ".join(str(item.get("key") or "").strip().lower().split()) == target)
                ]
                if len(kept) != len(entries):
                    raw[self._RESERVED] = kept
                    deleted = True
            for existing_k in list(raw.keys()):
                if existing_k in {self._RESERVED, self._SUMMARY_KEY, "_meta", "preferences"}:
                    continue
                if " ".join(str(existing_k).strip().lower().split()) == target:
                    raw.pop(existing_k, None)
                    deleted = True
            if deleted:
                with open(self.file, "w", encoding="utf-8") as f:
                    json.dump(raw, f, indent=4)
        return deleted

    def touch_preferences(self, keys):
        """Reinforce accessed preferences, incrementing reinforcement_count and extending TTL."""
        if isinstance(keys, str):
            key_list = [keys]
        else:
            key_list = list(keys or [])
        targets = {" ".join(str(k or "").strip().lower().split()) for k in key_list if str(k or "").strip()}
        if not targets:
            return 0
        now = datetime.now(timezone.utc)
        now_iso = now.isoformat()
        new_expiry = (now + timedelta(days=self.PREFERENCE_TTL_DAYS)).isoformat()
        touched = 0
        with self._lock:
            data = self._load_raw()
            entries = data.get(self._RESERVED, [])
            if not isinstance(entries, list):
                return 0
            for item in entries:
                if not isinstance(item, dict):
                    continue
                norm_key = " ".join(str(item.get("key") or "").strip().lower().split())
                if norm_key in targets:
                    item["reinforcement_count"] = int(item.get("reinforcement_count", 0) or 0) + 1
                    item["last_accessed_at"] = now_iso
                    item["expires_at"] = new_expiry
                    touched += 1
            if touched:
                data[self._RESERVED] = entries[-self.MAX_PREFERENCES:]
                with open(self.file, "w", encoding="utf-8") as f:
                    json.dump(data, f, indent=4)
        return touched

    @classmethod
    def _current_preferences(cls, data):
        now = datetime.now(timezone.utc)
        current = []
        for item in data.get(cls._RESERVED, []) if isinstance(data.get(cls._RESERVED), list) else []:
            if not isinstance(item, dict):
                continue
            safe = cls._safe_preference(item.get("key"), item.get("value"))
            if not safe:
                continue
            try:
                expires = datetime.fromisoformat(item.get("expires_at", ""))
                if expires.tzinfo is None:
                    expires = expires.replace(tzinfo=timezone.utc)
                if expires <= now:
                    continue
            except (TypeError, ValueError):
                continue
            current.append(dict(item, key=safe[0], value=safe[1]))
        return current[-cls.MAX_PREFERENCES:]
