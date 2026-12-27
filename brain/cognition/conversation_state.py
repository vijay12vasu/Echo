import json
import os
import re
import time
import threading
from typing import Dict, Any, List, Optional

from config.constants import DATABASE_DIR
from config.settings import MEMORY_DEBOUNCE_SECONDS

# Fields added in Phase F/G (with defaults for backward compat)
_STATE_DEFAULTS = {
    "current_project": None,
    "main_goal": None,
    "current_topic": None,
    "previous_topic": None,
    "topic_stack": [],
    "current_task": None,
    "last_action": None,
    "last_result": None,
    "unresolved_issues": [],
    "recently_solved": [],
    "recent_decisions": [],
    "completed_tasks": [],
    "blocked_tasks": [],
    "abandoned_tasks": [],
    "last_interaction_time": 0,
}

class ConversationState:
    """
    Maintains a lightweight, real-time derived state of the ongoing conversation.
    Updated asynchronously to ensure <100ms synchronous latency.
    """
    def __init__(self, ai_router, project_memory):
        self.ai = ai_router
        self.project_memory = project_memory
        self.file_path = os.path.join(DATABASE_DIR, "conversation_state.json")
        self._load_state()
        
        # Debouncing and Queue state
        self._queue_lock = threading.Lock()
        self._pending_exchanges: List[Dict[str, str]] = []
        self._worker_running = False
        
        # Instrumentation
        self.stats = {
            "requested": 0,
            "merged": 0,
            "llm_calls": 0,
            "deterministic_updates": 0,
            "failed_extractions": 0
        }

    def _load_state(self):
        import copy
        if os.path.exists(self.file_path):
            try:
                with open(self.file_path, "r") as f:
                    loaded = json.load(f)
                self.state = copy.deepcopy(_STATE_DEFAULTS)
                self.state.update(loaded)
                stack = self.state.get("topic_stack")
                if not isinstance(stack, list):
                    stack = []
                # Backfill topic_stack cleanly from legacy state files
                if not stack:
                    now_ts = float(self.state.get("last_interaction_time") or 0.0)
                    for legacy_key in ("current_topic", "previous_topic"):
                        t_val = str(self.state.get(legacy_key) or "").strip()
                        if t_val and not any(str(item.get("topic", "")).lower() == t_val.lower() for item in stack if isinstance(item, dict)):
                            stack.append({
                                "topic": t_val[:50],
                                "context": "",
                                "keywords": self._topic_keywords(t_val),
                                "last_ts": now_ts,
                            })
                self.state["topic_stack"] = stack[:5]
            except Exception:
                self._default_state()
        else:
            self._default_state()

    def _default_state(self):
        import copy
        self.state = copy.deepcopy(_STATE_DEFAULTS)
        self._save_state()

    def _save_state(self):
        with open(self.file_path, "w") as f:
            json.dump(self.state, f, indent=4)

    def get_context(self) -> Dict[str, Any]:
        self._load_state()
        return self.state

    def get_snapshot(self) -> Dict[str, Any]:
        """Return a safe copy of active topics, thread state, decisions, and unresolved issues."""
        import copy
        self._load_state()
        return {
            "topic_stack": copy.deepcopy(self.state.get("topic_stack") or []),
            "current_topic": self.state.get("current_topic"),
            "previous_topic": self.state.get("previous_topic"),
            "recent_decisions": list(self.state.get("recent_decisions") or []),
            "unresolved_issues": list(self.state.get("unresolved_issues") or []),
        }

    def remove_topic(self, topic_name: str) -> bool:
        """Remove a single topic from topic_stack and synchronize current/previous topic."""
        target = " ".join(str(topic_name or "").strip().lower().split())
        if not target:
            return False
        self._load_state()
        stack = list(self.state.get("topic_stack") or [])
        kept = [
            item for item in stack
            if isinstance(item, dict) and " ".join(str(item.get("topic") or "").strip().lower().split()) != target
        ]
        changed = len(kept) != len(stack)
        self.state["topic_stack"] = kept
        if str(self.state.get("current_topic") or "").strip().lower() == target or changed:
            self.state["current_topic"] = kept[0]["topic"] if kept else None
            changed = True
        if str(self.state.get("previous_topic") or "").strip().lower() == target or changed:
            self.state["previous_topic"] = kept[1]["topic"] if len(kept) > 1 else None
            changed = True
        if changed:
            self._save_state()
        return changed

    def clear_topics(self) -> None:
        """Clear topic_stack, current_topic, and previous_topic cleanly."""
        self._load_state()
        self.state["topic_stack"] = []
        self.state["current_topic"] = None
        self.state["previous_topic"] = None
        self._save_state()

    # ------------------------------------------------------------------
    # Focus Summary — "where we left off" for returning users
    # ------------------------------------------------------------------

    MAX_TOPIC_STACK = 5

    _TOPIC_STOPWORDS = frozenset({
        "a", "an", "the", "to", "for", "of", "in", "on", "at", "by", "with",
        "is", "are", "was", "were", "be", "do", "does", "did", "how", "what",
        "why", "when", "where", "which", "who", "it", "that", "this", "they",
        "them", "back", "about", "explain", "tell", "run", "use", "using",
        "short", "brief", "sentences", "quick", "side", "question",
    })

    @classmethod
    def _topic_keywords(cls, topic: str, context_text: str = "") -> List[str]:
        tokens = re.findall(r"[a-z0-9_+#.-]{2,}", f"{topic or ''} {context_text or ''}".lower())
        seen = []
        for tok in tokens:
            clean = tok.strip(".,-_'\"")
            if len(clean) >= 2 and clean not in cls._TOPIC_STOPWORDS and clean not in seen:
                seen.append(clean)
                if len(seen) >= 10:
                    break
        return seen

    def _upsert_topic_stack(self, topic_name: str, user_msg: str, echo_reply: str, timestamp: float) -> None:
        """Insert or promote a topic on the multi-topic stack and sync current/previous topics."""
        clean_topic = " ".join(str(topic_name or "").strip().split())[:50]
        if not clean_topic:
            return
        stack = [
            dict(entry)
            for entry in (self.state.get("topic_stack") or [])
            if isinstance(entry, dict) and str(entry.get("topic") or "").strip()
        ]
        snippet = " ".join(str(echo_reply or user_msg or "").strip().split())[:160]
        new_kw = self._topic_keywords(clean_topic, f"{user_msg} {snippet}")

        match_idx = None
        clean_lower = clean_topic.lower()
        for idx, entry in enumerate(stack):
            existing = str(entry.get("topic") or "").strip().lower()
            if existing == clean_lower or clean_lower in existing or existing in clean_lower:
                match_idx = idx
                break
            existing_kw = set(entry.get("keywords") or [])
            if existing_kw and set(new_kw) & existing_kw:
                if clean_lower in existing_kw or any(t in clean_lower for t in existing_kw if len(t) >= 4):
                    match_idx = idx
                    break

        if match_idx is not None:
            entry = stack.pop(match_idx)
            merged_kw = list(dict.fromkeys([*(entry.get("keywords") or []), *new_kw]))[:10]
            updated_entry = {
                "topic": entry.get("topic") or clean_topic,
                "context": snippet or entry.get("context", ""),
                "keywords": merged_kw,
                "last_ts": float(timestamp),
            }
        else:
            updated_entry = {
                "topic": clean_topic,
                "context": snippet,
                "keywords": new_kw,
                "last_ts": float(timestamp),
            }

        stack.insert(0, updated_entry)
        self.state["topic_stack"] = stack[:self.MAX_TOPIC_STACK]
        self.state["current_topic"] = self.state["topic_stack"][0]["topic"]
        if len(self.state["topic_stack"]) > 1:
            self.state["previous_topic"] = self.state["topic_stack"][1]["topic"]

    def match_topic_in_stack(self, user_msg: str) -> Optional[Dict[str, Any]]:
        """Find whether user_msg resumes an earlier topic from topic_stack."""
        msg = " ".join(str(user_msg or "").strip().split())
        if not msg:
            return None
        lower = msg.lower()
        stack = [
            entry
            for entry in (self.state.get("topic_stack") or [])
            if isinstance(entry, dict) and str(entry.get("topic") or "").strip()
        ]
        if not stack:
            return None

        # Explicit return / resume phrases match topic_stack[1..] first, then all entries
        return_match = re.search(
            r"\b(?:back\s+to|return\s+to|resume|continue(?:\s+with)?|regarding)\s+(?:the\s+)?([a-z0-9_+# .-]{2,40}?)(?:\s*,|\s+how|\s+what|\s+why|\?|$)",
            lower,
        )
        probe_text = return_match.group(1).strip() if return_match else lower
        probe_tokens = {
            tok.strip(".,?!'\"")
            for tok in re.findall(r"[a-z0-9_+#.-]{3,}", probe_text)
            if tok.strip(".,?!'\"") not in self._TOPIC_STOPWORDS
        }

        best_entry = None
        best_score = 0
        # Prefer matching older paused entries when an explicit "back to" phrase is used
        ordered_candidates = (stack[1:] + stack[:1]) if return_match else stack
        for entry in ordered_candidates:
            t_name = str(entry.get("topic") or "").strip().lower()
            t_tokens = set(entry.get("keywords") or []) | set(self._topic_keywords(t_name))
            score = 0
            if t_name and re.search(rf"\b{re.escape(t_name)}\b", probe_text):
                score += 5
            overlap = probe_tokens & t_tokens
            score += len(overlap) * 2
            if score > best_score and (score >= 4 or (return_match and score >= 2)):
                best_score = score
                best_entry = entry
        return best_entry

    def get_active_topics(self, limit: int = 5) -> List[Dict[str, Any]]:
        """Return topic_stack entries ordered most-recent first."""
        stack = self.state.get("topic_stack") or []
        return [
            dict(entry)
            for entry in stack[:max(1, int(limit))]
            if isinstance(entry, dict) and str(entry.get("topic") or "").strip()
        ]

    def expand_query(self, user_msg: str) -> str:
        """Expand follow-ups or 'back to X' queries using matching topic_stack entries."""
        msg = str(user_msg or "").strip()
        if not msg:
            return msg
        extras: List[str] = []
        matched = self.match_topic_in_stack(msg)
        if matched:
            t_name = str(matched.get("topic") or "").strip()
            if t_name and t_name.lower() not in msg.lower():
                extras.append(t_name)
            for kw in (matched.get("keywords") or [])[:3]:
                if kw not in msg.lower() and kw not in " ".join(extras).lower():
                    extras.append(kw)
        if not extras:
            for key in ("current_topic", "previous_topic"):
                val = str(self.state.get(key) or "").strip()
                if val and val.lower() not in msg.lower():
                    extras.append(val)
                    break
        return f"{msg} {' '.join(extras)}".strip() if extras else msg

    def get_focus_summary(self) -> Optional[str]:
        """Returns a concise 'where we left off' string, or None if no meaningful context."""
        s = self.state
        parts = []
        if s.get("current_project"):
            parts.append(f"Project: {s['current_project']}")
        if s.get("current_topic"):
            parts.append(f"Topic: {s['current_topic']}")
        if s.get("current_task"):
            parts.append(f"Current task: {s['current_task']}")
        if s.get("last_action"):
            parts.append(f"Last action: {s['last_action']}")
        if s.get("last_result"):
            parts.append(f"Last result: {s['last_result']}")
        if s.get("unresolved_issues"):
            parts.append(f"Unresolved: {', '.join(s['unresolved_issues'])}")
        if s.get("recently_solved"):
            parts.append(f"Recently solved: {', '.join(s['recently_solved'])}")

        if not parts:
            return None
        return "\n".join(parts)

    # ------------------------------------------------------------------
    # Deterministic updates — main thread, <1ms
    # ------------------------------------------------------------------

    _FOLLOWUP_PRONOUN_RE = re.compile(
        r"\b(?:it|that|this|they|them|those|these|one)\b",
        re.IGNORECASE,
    )
    _NON_TOPIC_RE = re.compile(
        r"^(?:hi|hello|hey|thanks|thank\s+you|ok|okay|cool|great|nice|yes|no|sure|why|how|continue|go\s+on|tell\s+me\s+more)[!.? ]*$",
        re.IGNORECASE,
    )
    _EPHEMERAL_OR_SYSTEM_TOPIC_RE = re.compile(
        r"\b(?:volume|mute|unmute|brightness|battery|bluetooth|wi-?fi|ram|memory|cpu|gpu|"
        r"storage|disk|drive|specs?|specifications?|process(?:es)?|time|date|weather|"
        r"earlier|yesterday|last\s+time|previously|talking\s+about|discussing|discussed|"
        r"who\s+created\s+you|who\s+are\s+you|my\s+(?:name|favorite))\b",
        re.IGNORECASE,
    )

    @classmethod
    def _extract_topic_phrase(cls, user_msg: str) -> str | None:
        """Deterministically extract a substantive topic without overwriting on pronoun follow-ups."""
        msg = " ".join(str(user_msg or "").strip().split())
        if not msg or cls._NON_TOPIC_RE.match(msg):
            return None

        lower = msg.lower()
        if re.search(r"\d", msg) and re.search(r"[+\-*/%^=]|\b(?:plus|minus|times|divided|multiplied)\b", lower):
            return None
        if cls._EPHEMERAL_OR_SYSTEM_TOPIC_RE.search(lower):
            return None
        if re.match(r"^(?:what\s+about|how\s+about|and\s+what\s+about|tell\s+me\s+more|why\b|can\s+you\s+elaborate)\b", lower):
            return None
        if len(msg.split()) <= 8 and cls._FOLLOWUP_PRONOUN_RE.search(lower):
            return None

        work_patterns = [
            r"(?:i'?m|we'?re)\s+(?:working on|building|making|creating|fixing|debugging)\s+(?:a |the |an )?(.+?)(?:\.|,|\?|$)",
            r"(?:working on|building|fixing)\s+(?:a |the |an )?(.+?)(?:\.|,|\?|$)",
        ]
        for pattern in work_patterns:
            match = re.search(pattern, msg, re.IGNORECASE)
            if match:
                cand = match.group(1).strip(" ?!.,\"'")[:50]
                if cand and cand.lower() not in {"it", "that", "this", "them"}:
                    return cand

        substantive_patterns = [
            r"^(?:please\s+)?(?:explain|describe|summarize|discuss)\s+(?:how\s+)?(?:a\s+|an\s+|the\s+)?(.+?)(?:\s+works?|\s+in\s+\d+\s+.*|\?|\.|,|$)",
            r"^(?:what\s+(?:is|are)|tell\s+me\s+about)\s+(?:a\s+|an\s+|the\s+)?(.+?)(?:\?|\.|,|$)",
            r"^how\s+(?:does|do)\s+(?:a\s+|an\s+|the\s+)?(.+?)\s+work(?:\?|\.|,|$)",
            r"^how\s+(?:do\s+i|to)\s+(?:use|install|configure|setup|set\s+up|run|deploy|make|brew|build|write)\s+(?:a\s+|an\s+|the\s+)?(.+?)(?:\?|\.|,|$)",
        ]
        for pattern in substantive_patterns:
            match = re.search(pattern, msg, re.IGNORECASE)
            if match:
                cand = re.sub(
                    r"\s+(?:please|briefly|simply|in\s+detail|works?)$",
                    "",
                    match.group(1).strip(" ?!.,\"'"),
                    flags=re.IGNORECASE,
                ).strip()
                if (
                    cand
                    and len(cand) >= 2
                    and cand.lower() not in {"it", "that", "this", "they", "them", "something", "anything", "everything", "you", "echo"}
                    and not cls._FOLLOWUP_PRONOUN_RE.search(cand)
                ):
                    return cand[:50]
        return None

    def _apply_deterministic_updates(self, user_msg: str, echo_reply: str, active_project: str, timestamp: float):
        """Cheap, immediate, deterministic state updates to avoid LLM calls if possible."""
        self.state["last_interaction_time"] = timestamp
        
        if active_project:
            self.state["current_project"] = active_project
            
        msg_lower = user_msg.lower()
        
        # ── Resolution detection ──────────────────────────────────
        resolution_phrases = [
            "fixed it", "solved it", "it works", "that worked",
            "all good", "nvm", "never mind", "figured it out",
            "it's working", "works now", "i fixed", "done", "finished"
        ]
        if any(phrase in msg_lower for phrase in resolution_phrases):
            if self.state["unresolved_issues"]:
                resolved = self.state["unresolved_issues"].pop(0)
                self.state["recent_decisions"].append(f"Fixed: {resolved}")
                self.state["recent_decisions"] = self.state["recent_decisions"][-3:]
                # Track recently solved
                if resolved not in self.state.get("recently_solved", []):
                    self.state.setdefault("recently_solved", []).append(resolved)
                    self.state["recently_solved"] = self.state["recently_solved"][-3:]
                self.state["last_result"] = f"fixed: {resolved}"
                self.stats["deterministic_updates"] += 1
            if self.state["current_task"]:
                completed = self.state["current_task"]
                if completed not in self.state["completed_tasks"]:
                    self.state["completed_tasks"].append(completed)
                    self.state["completed_tasks"] = self.state["completed_tasks"][-3:]
                self.state["current_task"] = None
                self.stats["deterministic_updates"] += 1
                
        # ── Blocked/Failed detection (Phase G) ────────────────────
        blocked_phrases = ["stuck", "can't", "failed", "not working", "giving up", "error"]
        if any(phrase in msg_lower.split() or phrase in msg_lower for phrase in blocked_phrases):
            if self.state["current_task"] and not "fixed" in msg_lower and not "done" in msg_lower:
                blocked = self.state["current_task"]
                if blocked not in self.state["blocked_tasks"]:
                    self.state["blocked_tasks"].append(blocked)
                    self.state["blocked_tasks"] = self.state["blocked_tasks"][-3:]
                self.state["last_result"] = "blocked/failed"
                self.stats["deterministic_updates"] += 1
                
        # ── Issue detection ───────────────────────────────────────
        issue_patterns = [
            (r"(?:getting|getting a|got|got a|seeing|seeing a|there'?s a?n?)\s+(error|bug|crash|issue|problem)\b", 1),
            (r"gives?\s+(code \d+)", 1),
            (r"(code \d+)", 0),
            (r"(\w[\w\s]{0,20})\s+(?:is|keeps?)\s+(?:broken|crashing|failing|not working)", 0),
        ]
        for pattern, group in issue_patterns:
            match = re.search(pattern, msg_lower)
            if match:
                issue_text = match.group(group).strip() if group == 0 else match.group(0).strip()
                if issue_text and issue_text not in [i.lower() for i in self.state["unresolved_issues"]]:
                    if len(self.state["unresolved_issues"]) < 3:
                        self.state["unresolved_issues"].append(issue_text)
                        self.state["last_result"] = issue_text
                        self.stats["deterministic_updates"] += 1
                break
                
        # -- Topic stack update: resume paused topic on return cues, or push substantive new topic --
        resumed_entry = self.match_topic_in_stack(user_msg)
        new_topic = self._extract_topic_phrase(user_msg)
        if resumed_entry and (
            re.search(r"\b(?:back\s+to|return\s+to|resume|continue(?:\s+with)?|regarding)\b", msg_lower)
            or not new_topic
        ):
            self._upsert_topic_stack(resumed_entry["topic"], user_msg, echo_reply, timestamp)
            self.stats["deterministic_updates"] += 1
        elif new_topic:
            self._upsert_topic_stack(new_topic, user_msg, echo_reply, timestamp)
            self.stats["deterministic_updates"] += 1

        # ── Task detection ("I need to fix X" / "trying to X") ────
        task_patterns = [
            r"(?:i need to|i have to|let me|trying to|gotta|let's)\s+(.+?)(?:\.|,|$)",
            r"(?:i'?m|we'?re)\s+(?:trying to|attempting to)\s+(.+?)(?:\.|,|$)",
        ]
        for pattern in task_patterns:
            match = re.search(pattern, msg_lower)
            if match:
                new_task = match.group(1).strip()[:60]
                if new_task and len(new_task) > 3:
                    self.state["current_task"] = new_task
                    self.stats["deterministic_updates"] += 1
                break

        # ── Action detection ("I changed X" / "I tried X") ───────
        action_patterns = [
            r"(?:i|we)\s+(?:changed|updated|modified|edited|added|removed|deleted|tried|set|configured|installed|restarted)\s+(?:the |a |an )?(.+?)(?:\.|,|$)",
        ]
        for pattern in action_patterns:
            match = re.search(pattern, msg_lower)
            if match:
                action = match.group(1).strip()[:60]
                if action and len(action) > 2:
                    self.state["last_action"] = action
                    self.stats["deterministic_updates"] += 1
                break

        # ── Using-declaration ("I'm using X") ─────────────────────
        using_match = re.search(r"(?:i'?m|we'?re)\s+using\s+(.+?)(?:\s+(?:as|for)\s+.+)?(?:\.|,|$)", msg_lower)
        if using_match:
            tool_text = using_match.group(0).strip()[:60]
            if tool_text not in self.state["recent_decisions"]:
                self.state["recent_decisions"].append(tool_text)
                self.state["recent_decisions"] = self.state["recent_decisions"][-3:]
                self.stats["deterministic_updates"] += 1

        # ── Project switch detection ──────────────────────────────
        switch_patterns = [
            r"(?:let'?s?|i want to|i need to|gonna|going to)\s+(?:switch|move|go back)\s+(?:to|back to)\s+(.+?)(?:\.|,|$)",
            r"(?:let'?s?|i want to)\s+(?:work on|focus on)\s+(.+?)(?:\.|,|$)",
            r"(?:forget|drop|leave)\s+(?:about\s+)?(?:the\s+)?(\w[\w\s]+?)[\.,]\s*(?:i need to|let'?s|i want to)\s+(?:work on|focus on)\s+(.+?)(?:\.|,|$)",
        ]
        for i, pattern in enumerate(switch_patterns):
            match = re.search(pattern, msg_lower)
            if match:
                # For the compound pattern (forget X, work on Y), use the last group
                target = match.group(match.lastindex).strip()[:40]
                if target and len(target) > 2:
                    if self.state.get("current_topic"):
                        self.state["previous_topic"] = self.state["current_topic"]
                    self.state["current_topic"] = target
                    self.state["current_task"] = None
                    self.state["last_action"] = None
                    self.state["last_result"] = None
                    self.stats["deterministic_updates"] += 1
                break

        # ── Continuation detection ────────────────────────────────
        if re.search(r"\b(?:continue|resume)\b", msg_lower):
            if self.state["previous_topic"] and not self.state["current_topic"]:
                self.state["current_topic"] = self.state["previous_topic"]
                self.stats["deterministic_updates"] += 1

        self._save_state()

    # ------------------------------------------------------------------
    # Background / debounced memory update
    # ------------------------------------------------------------------

    def trigger_background_update(self, user_msg: str, echo_reply: str, active_project: str = None):
        """Enqueues an update. Spawns worker if not running."""
        timestamp = time.time()
        
        self.stats["requested"] += 1
        
        # 1. Apply deterministic updates immediately on the main thread
        self._apply_deterministic_updates(user_msg, echo_reply, active_project, timestamp)
        
        # 2. Enqueue for deep LLM extraction
        with self._queue_lock:
            if self._pending_exchanges:
                self.stats["merged"] += 1
            self._pending_exchanges.append({
                "user": user_msg,
                "echo": echo_reply,
                "project": active_project,
                "timestamp": timestamp
            })
            
            if not self._worker_running:
                self._worker_running = True
                thread = threading.Thread(
                    target=self._debounced_worker,
                    daemon=True
                )
                thread.start()

    def _debounced_worker(self):
        try:
            time.sleep(MEMORY_DEBOUNCE_SECONDS)
            
            with self._queue_lock:
                exchanges = list(self._pending_exchanges)
                self._pending_exchanges.clear()
                self._worker_running = False
                
            if not exchanges:
                return
                
            combined_user_text = " ".join([e["user"] for e in exchanges])
            if len(combined_user_text) < 15 and not any(w in combined_user_text.lower() for w in ["bug", "issue", "error", "problem", "fixed", "broken", "using", "app"]):
                return
                
            self._run_llm_extraction(exchanges)
            
        except Exception as e:
            self.stats["failed_extractions"] += 1
            print(f"[ConversationState] Worker error: {e}")
            with self._queue_lock:
                self._worker_running = False

    def _run_llm_extraction(self, exchanges: List[Dict[str, Any]]):
        try:
            self.stats["llm_calls"] += 1
            
            exchange_text = "\n".join([f"User: {e['user']}\nEcho: {e['echo']}" for e in exchanges])
            last_project = exchanges[-1]["project"]
            
            prompt = f"""
Extract the current conversation state based on these new exchanges.
Respond ONLY with a JSON object. No markdown formatting, no backticks, no extra text.

Recent State:
{json.dumps(self.state, indent=2)}

New Exchanges:
{exchange_text}

Rules:
1. Update "current_topic" to what is being discussed now.
2. Move the old "current_topic" to "previous_topic" if it changed significantly.
3. Add any new unresolved issues (bugs, errors, missing features) to "unresolved_issues". If an issue was just fixed, remove it.
4. Add any new technical decisions (e.g. 'using Firebase', 'music library is Google Drive') to "recent_decisions".
5. Update "current_task" with the specific thing the user is trying to accomplish right now.
6. Update "last_action" with the most recent thing the user did.
7. Update "last_result" with the outcome of that action.
8. Keep lists short (max 3 items). Keep text very concise (3-5 words).

Return valid JSON with exactly these keys:
{{"current_topic": "...", "previous_topic": "...", "current_task": "...", "last_action": "...", "last_result": "...", "unresolved_issues": ["..."], "recent_decisions": ["..."]}}
"""
            response = self.ai.generate("fast_response", prompt)
            
            if "I'm having trouble reaching" in response or "error" in response.lower():
                self.stats["failed_extractions"] += 1
                return
                
            if "```json" in response:
                response = response.split("```json")[1].split("```")[0].strip()
            elif "```" in response:
                response = response.split("```")[1].strip()
                
            new_data = json.loads(response)
            
            # Apply updates
            for key in ["current_topic", "previous_topic", "current_task", "last_action", "last_result"]:
                val = new_data.get(key)
                if val and val.lower() not in ["none", "null", ""]:
                    self.state[key] = val
            
            # Merge issues avoiding duplicates
            for issue in new_data.get("unresolved_issues", []):
                if issue and issue not in self.state["unresolved_issues"] and len(self.state["unresolved_issues"]) < 3:
                    self.state["unresolved_issues"].append(issue)
                    
            for decision in new_data.get("recent_decisions", []):
                if decision and decision not in self.state["recent_decisions"] and len(self.state["recent_decisions"]) < 3:
                    self.state["recent_decisions"].append(decision)
            
            if last_project:
                self.state["current_project"] = last_project
                if self.project_memory:
                    self.project_memory.update_focus(last_project, self.state["current_topic"])
                    for issue in self.state["unresolved_issues"]:
                        self.project_memory.add_problem(last_project, issue)
                    for decision in self.state["recent_decisions"]:
                        self.project_memory.add_decision(last_project, decision)
                        
            self._save_state()
            
        except json.JSONDecodeError:
            self.stats["failed_extractions"] += 1
        except Exception as e:
            self.stats["failed_extractions"] += 1
            print(f"[ConversationState] Extraction failed: {e}")
