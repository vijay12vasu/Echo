import json
import os
import re
import threading
from datetime import datetime, timedelta, timezone

from config.constants import CONVERSATIONS_FILE

_SECRET_PATTERN = re.compile(
    r"(?i)\b(?:sk-[a-z0-9_-]{12,}|gh[pousr]_[a-z0-9]{12,}|github_pat_[a-z0-9_]{12,}|"
    r"xox[baprs]-[a-z0-9-]{12,}|akia[a-z0-9]{12,}|eyj[a-z0-9_-]{20,})\b"
)

def _sanitize_message(text: str) -> str:
    if not text or not isinstance(text, str):
        return text
    return _SECRET_PATTERN.sub("[REDACTED_SECRET]", text)

class ConversationMemory:
    MAX_CONVERSATION_HISTORY = 50

    def __init__(self, file_path=None, archive=True):

        self.file = file_path or CONVERSATIONS_FILE
        self.archive = archive
        self._lock = threading.Lock()
        
        # Local state for deterministic selection
        self.pending_selection = None
        self._latest_task_failure = None
        from brain.memory.intention_memory import ProactiveIntentionMemory
        self.intentions = ProactiveIntentionMemory()

        print(f"[ConversationMemory] Using file: {self.file}")

        os.makedirs(os.path.dirname(os.path.abspath(self.file)), exist_ok=True)
        if not os.path.exists(self.file):
            with open(self.file, "w") as f:
                json.dump([], f)

    def save(self, user, assistant, project=None, intent=None, tool_results=None, provider=None):
        clean_user = _sanitize_message(str(user or ""))
        clean_assistant = _sanitize_message(str(assistant or ""))
        with self._lock:
            with open(self.file, "r") as f:
                try:
                    data = json.load(f)
                except:
                    data = []

            now_iso = datetime.now().isoformat()
            
            # --- Phase A: Session Tracking ---
            session_id = None
            old_session_id = None
            if data:
                last_time_str = data[-1].get("time")
                if last_time_str:
                    try:
                        last_time = datetime.fromisoformat(last_time_str)
                        if (datetime.now() - last_time).total_seconds() > 4 * 3600:
                            session_id = datetime.now().strftime("%Y%m%d_%H%M%S")
                            old_session_id = data[-1].get("session_id")
                        else:
                            session_id = data[-1].get("session_id")
                    except:
                        pass
                        
            if not session_id:
                session_id = datetime.now().strftime("%Y%m%d_%H%M%S")

            exchange = {
                "user": clean_user,
                "assistant": clean_assistant,
                "time": now_iso,
                "session_id": session_id
            }
            self.intentions.capture(clean_user, session_id)
            if intent:
                exchange["intent"] = str(intent)[:80]
            if provider:
                exchange["provider"] = str(provider)[:40]
            if tool_results:
                exchange["tool_results"] = list(tool_results)[-5:]
            data.append(exchange)

            # --- Phase A: Archive to Long-Term Memory ---
            if self.archive:
                try:
                    from brain.memory.knowledge_base import KnowledgeBase
                    kb = KnowledgeBase(start_background=False)
                    try:
                        kb.add_conversation_exchange(
                            session_id,
                            project or "unknown",
                            clean_user,
                            clean_assistant,
                            now_iso,
                            intent=intent,
                        )
                    except TypeError:
                        kb.add_conversation_exchange(
                            session_id,
                            project or "unknown",
                            clean_user,
                            clean_assistant,
                            now_iso,
                        )
                except Exception as e:
                    print(f"[ConversationMemory] Error archiving to long-term memory: {e}")

            data = data[-self.MAX_CONVERSATION_HISTORY:]

            with open(self.file, "w") as f:
                json.dump(data, f, indent=4)
                
            return session_id, old_session_id

    def recent_tool_results(self, *, operation=None, limit=5, max_age_hours=6):
        """Return up to `limit` newest unexpired tool snapshots (most recent first)."""
        with self._lock:
            try:
                with open(self.file, "r", encoding="utf-8") as f:
                    data = json.load(f)
            except (OSError, json.JSONDecodeError):
                return []
        now = datetime.now(timezone.utc)
        results = []
        op_filter = str(operation or "").lower() if operation else None
        for exchange in reversed(data[-20:]):
            for result in reversed(exchange.get("tool_results", [])):
                if op_filter and str(result.get("operation") or result.get("tool") or "").lower() != op_filter:
                    continue
                try:
                    created = datetime.fromisoformat(result.get("created_at", ""))
                    if created.tzinfo is None:
                        created = created.replace(tzinfo=timezone.utc)
                    expires = datetime.fromisoformat(result.get("expires_at", ""))
                    if expires.tzinfo is None:
                        expires = expires.replace(tzinfo=timezone.utc)
                except (TypeError, ValueError):
                    continue
                if created <= now <= expires and now - created <= timedelta(hours=max_age_hours):
                    results.append({"exchange": exchange, "result": result})
                    if len(results) >= max(1, int(limit)):
                        return results
        return results

    def find_tool_result(self, *, operation: str, drive: str = None, max_age_hours=6):
        """Find the newest unexpired snapshot for a specific operation (and optional drive)."""
        drive_norm = f"{str(drive).strip(':\\/').upper()}:" if drive else None
        for item in self.recent_tool_results(operation=operation, limit=10, max_age_hours=max_age_hours):
            snap = item.get("result") or {}
            if not drive_norm:
                return item
            structured = snap.get("structured_data")
            snap_drive = ""
            if isinstance(structured, dict) and structured.get("drive"):
                snap_drive = str(structured["drive"]).strip("\\/").upper()
            elif snap.get("path"):
                snap_drive = str(snap["path"])[:2].upper()
            if snap_drive == drive_norm:
                return item
        return None

    def record_task_failure(self, task: str, error: str, *, task_id: str = "") -> dict:
        """Persist the latest background task failure cleanly in memory and conversations.json."""
        clean_task = _sanitize_message(str(task or "background task"))
        clean_error = _sanitize_message(str(error or "The task failed."))
        record = {
            "task": clean_task,
            "error": clean_error,
            "task_id": str(task_id or ""),
            "time": datetime.now(timezone.utc).isoformat(),
        }
        self._latest_task_failure = record
        assistant_msg = (
            clean_error if clean_error.lower().startswith("task failed")
            else f"Task failed: {clean_error}"
        )
        with self._lock:
            try:
                with open(self.file, "r", encoding="utf-8") as f:
                    data = json.load(f)
            except (OSError, json.JSONDecodeError):
                data = []
            session_id = data[-1].get("session_id") if data else datetime.now().strftime("%Y%m%d_%H%M%S")
            exchange = {
                "user": clean_task,
                "assistant": assistant_msg,
                "time": datetime.now().isoformat(),
                "session_id": session_id,
                "intent": "TASK_FAILURE",
                "task_failure": record,
            }
            data.append(exchange)
            data = data[-self.MAX_CONVERSATION_HISTORY:]
            try:
                with open(self.file, "w", encoding="utf-8") as f:
                    json.dump(data, f, indent=4)
            except OSError:
                pass
        return record

    def latest_task_failure(self, max_age_hours: int = 6):
        """Return the latest recorded background task failure within max_age_hours, if any."""
        now = datetime.now(timezone.utc)
        rec = getattr(self, "_latest_task_failure", None)
        if isinstance(rec, dict) and rec.get("error"):
            try:
                ts = datetime.fromisoformat(str(rec.get("time") or ""))
                if ts.tzinfo is None:
                    ts = ts.replace(tzinfo=timezone.utc)
                if now - ts <= timedelta(hours=max_age_hours):
                    return rec
            except (TypeError, ValueError):
                return rec
        with self._lock:
            try:
                with open(self.file, "r", encoding="utf-8") as f:
                    data = json.load(f)
            except (OSError, json.JSONDecodeError):
                return None
        for exchange in reversed(data[-20:]):
            tf = exchange.get("task_failure")
            if isinstance(tf, dict) and tf.get("error"):
                try:
                    ts = datetime.fromisoformat(str(tf.get("time") or exchange.get("time") or ""))
                    if ts.tzinfo is None:
                        ts = ts.replace(tzinfo=timezone.utc)
                    if now - ts <= timedelta(hours=max_age_hours):
                        return tf
                except (TypeError, ValueError):
                    return tf
        return None

    def latest_tool_result(self, list_result=None, max_age_hours=6):
        """Return the newest unexpired structured result, optionally a list result."""
        with self._lock:
            try:
                with open(self.file, "r", encoding="utf-8") as f:
                    data = json.load(f)
            except (OSError, json.JSONDecodeError):
                return None
        now = datetime.now(timezone.utc)
        for exchange in reversed(data[-20:]):
            for result in reversed(exchange.get("tool_results", [])):
                if list_result is not None and bool(result.get("list_result")) != list_result:
                    continue
                try:
                    created = datetime.fromisoformat(result.get("created_at", ""))
                    if created.tzinfo is None:
                        created = created.replace(tzinfo=timezone.utc)
                    expires = datetime.fromisoformat(result.get("expires_at", ""))
                    if expires.tzinfo is None:
                        expires = expires.replace(tzinfo=timezone.utc)
                except (TypeError, ValueError):
                    continue
                if created <= now <= expires and now - created <= timedelta(hours=max_age_hours):
                    return {"exchange": exchange, "result": result}
        return None

    def annotate_latest_selection(self, entity_id):
        """Persist a resolved selection on the result that supplied the entity."""
        with self._lock:
            try:
                with open(self.file, "r", encoding="utf-8") as f:
                    data = json.load(f)
            except (OSError, json.JSONDecodeError):
                return False
            for exchange in reversed(data[-20:]):
                for result in reversed(exchange.get("tool_results", [])):
                    for entity in result.get("entities", []):
                        if entity.get("id") == entity_id:
                            result["selected_entity"] = entity
                            with open(self.file, "w", encoding="utf-8") as f:
                                json.dump(data[-self.MAX_CONVERSATION_HISTORY:], f, indent=2, ensure_ascii=False)
                            return True
        return False

    def load(self):
        with self._lock:
            try:
                with open(self.file, "r") as f:
                    return json.load(f)
            except:
                return []

    def forget_conversations_containing(self, keyword: str) -> int:
        if not keyword or not isinstance(keyword, str):
            return 0
        kw = keyword.lower().strip()
        with self._lock:
            try:
                with open(self.file, "r", encoding="utf-8") as f:
                    data = json.load(f)
            except Exception:
                return 0
            original_len = len(data)
            data = [
                ex for ex in data
                if kw not in str(ex.get("user", "")).lower() and kw not in str(ex.get("assistant", "")).lower()
            ]
            removed = original_len - len(data)
            with open(self.file, "w", encoding="utf-8") as f:
                json.dump(data, f, indent=4)
            try:
                from brain.memory.knowledge_base import KnowledgeBase
                kb = KnowledgeBase(start_background=False)
                kb.delete_conversations_containing(keyword)
            except Exception:
                pass
            return removed
