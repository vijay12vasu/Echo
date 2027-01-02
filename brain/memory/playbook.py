"""Local Teachable Intern Playbook store for Echo.

Stores user-taught rules, corrections, and multi-step named workflows in
``database/playbook.json`` so Echo applies them consistently across chat,
tool execution, and Safe Pilot/Co-Pilot planning without ever overwriting
hard safety/security boundaries.
"""

from __future__ import annotations

import json
import os
import re
import time
import uuid
from typing import Any, Dict, List, Optional, Tuple

from config.constants import DATABASE_DIR, PLAYBOOK_FILE

_STOPWORDS = {
    "a", "an", "and", "about", "after", "all", "alright", "always", "am", "any", "are", "as", "ask",
    "at", "be", "before", "bro", "by", "can", "check", "could", "do", "does", "don", "dont", "echo",
    "first", "for", "from", "got", "how", "i", "if", "in", "instead", "into", "is", "it",
    "just", "like", "make", "me", "my", "need", "never", "next", "no", "not", "now", "of", "ok",
    "okay", "oki", "on", "open", "or", "please", "pls", "really", "remember", "right", "rule", "rules",
    "ryt", "say", "see", "should", "show", "so", "sure", "tell", "that", "the", "then", "there",
    "these", "this", "time", "tip", "to", "u", "up", "use", "using", "want", "well", "when",
    "whenever", "will", "with", "would", "ya", "yeah", "you", "your",
}

_ACTIVE_PLAYBOOK_STORE: Optional["PlaybookStore"] = None


def set_active_playbook_store(store: Optional["PlaybookStore"]) -> None:
    """Register the active PlaybookStore instance for runtime helpers like Pilot."""
    global _ACTIVE_PLAYBOOK_STORE
    _ACTIVE_PLAYBOOK_STORE = store


def get_active_playbook_store() -> Optional["PlaybookStore"]:
    """Return the active PlaybookStore or lazily create one backed by PLAYBOOK_FILE."""
    global _ACTIVE_PLAYBOOK_STORE
    if _ACTIVE_PLAYBOOK_STORE is not None:
        return _ACTIVE_PLAYBOOK_STORE
    try:
        _ACTIVE_PLAYBOOK_STORE = PlaybookStore()
    except Exception:
        return None
    return _ACTIVE_PLAYBOOK_STORE


def _is_sensitive_playbook_text(text: str) -> Tuple[bool, str]:
    """Enforce Echo's hard credential/UAC/banking boundary on taught entries."""
    raw = str(text or "").strip()
    if not raw:
        return False, ""
    try:
        from execution.pilot_mode import detect_sensitive_instruction
        blocked, reason = detect_sensitive_instruction(raw)
        if blocked:
            return True, reason or "Blocked sensitive credential, login, UAC, or banking instruction."
    except Exception:
        pass

    low = raw.lower()
    extra_patterns = (
        r"\b(?:fill|enter|type|save|store|bypass)\s+(?:my\s+|the\s+)?(?:password|passcode|pin|otp|2fa|cvv|login|credentials?)\b",
        r"\b(?:credential\s+manager|password\s+manager|1password|bitwarden|keepass)\b",
        r"\b(?:bank\s+login|banking|credit\s+card|debit\s+card|checkout\s+payment|uac)\b",
    )
    for pat in extra_patterns:
        if re.search(pat, low):
            return True, "I can't save or follow rules involving passwords, logins, UAC, or banking details."
    return False, ""


def _normalize_phrase(text: str) -> str:
    clean = re.sub(r"[^\w\s]", " ", str(text or "").lower())
    return " ".join(clean.split())


def _topic_tokens(text: str) -> List[str]:
    norm = _normalize_phrase(text)
    return [tok for tok in norm.split() if len(tok) >= 2 and tok not in _STOPWORDS]


def _extract_topic(raw_instruction: str, explicit_topic: Optional[str] = None) -> str:
    candidate = str(explicit_topic or "").strip()
    if candidate:
        tokens = _topic_tokens(candidate)
        if tokens:
            return " ".join(tokens[:4])
        norm = _normalize_phrase(candidate)
        if norm:
            return " ".join(norm.split()[:4])

    low = str(raw_instruction or "").strip()
    if re.search(r"\btaskbar\b", low, re.IGNORECASE) and re.search(r"\bapps?\b", low, re.IGNORECASE):
        return "taskbar apps"

    m_when_ask = re.search(
        r"\bwhen\s+i\s+(?:ask|talk|search|check|look)\s+(?:about|for|at)?\s*([^,.;:!?]+)",
        low,
        re.IGNORECASE,
    )
    if m_when_ask:
        tokens = _topic_tokens(m_when_ask.group(1))
        if tokens:
            return " ".join(tokens[:4])

    tokens = _topic_tokens(low)
    if tokens:
        return " ".join(tokens[:4])
    return "general"


def _strip_teaching_filler(raw_steps: str) -> str:
    """Strip trailing explanation/acknowledgement chatter from casual teaching steps."""
    text = str(raw_steps or "").strip()
    if not text:
        return ""
    # Strip trailing outcome explanations ("...then it will open youtube shortcut oki", ", so it opens yt")
    text = re.sub(
        r"(?:\s*\.{2,}|\s*,\s*|\s+-\s+|\s+)"
        r"(?:t+hen|so|which|that)\s+(?:it(?:\s+will|\s*'ll|\s*ll)?|that\s+will|this\s+will)\b.*$",
        "",
        text,
        flags=re.IGNORECASE,
    ).strip()
    # Strip parenthetical explanations at the end
    text = re.sub(r"\s*\([^)]*(?:will\s+open|shortcut)[^)]*\)\s*$", "", text, flags=re.IGNORECASE).strip()
    # Strip trailing conversational filler words
    text = re.sub(
        r"(?:\.{2,}|[,!?.]|\s)+\b(?:oki|okay|ok|bro|pls|please|thanks|thank\s+you|alright|got\s+it|ya|yeah)\b[.!?]*$",
        "",
        text,
        flags=re.IGNORECASE,
    ).strip()
    text = text.rstrip(" .,").strip()
    # Normalize "window +5" / "win+5" spacing cleanly while leaving URLs untouched
    if "://" not in text.lower():
        text = re.sub(
            r"\b(win(?:dows?)?|ctrl|control|alt|shift)\s*\+\s*([a-z0-9]+)\b",
            r"\1 + \2",
            text,
            flags=re.IGNORECASE,
        )
    return text


def _split_workflow_steps(raw_steps: str) -> List[str]:
    """Split a natural-language multi-step procedure into ordered step strings."""
    cleaned = _strip_teaching_filler(raw_steps).strip(".!")
    if not cleaned:
        return []
    parts = re.split(
        r"\s*(?:;\s*|\s*,\s*then\s+|\s*,\s*and\s+then\s+|\s*,\s*and\s+|\s*,\s*|\s+and\s+then\s+|\s+then\s+|\s+and\s+(?=(?:press|hit|click|tap|send|open|close|mute|unmute|set|scroll|run|start|go|type|search)\b))\s*",
        cleaned,
        flags=re.IGNORECASE,
    )
    steps: List[str] = []
    for part in parts:
        step = " ".join(part.strip().strip("\"'").split())
        if step:
            steps.append(step)
    return steps


_TRIGGER_ALIAS_GROUPS = (
    {"youtube", "yt", "you tube"},
    {"vscode", "vs code", "visual studio code"},
    {"chrome", "google chrome"},
)


def _expand_trigger_variants(phrase: str) -> set[str]:
    norm = _normalize_phrase(phrase)
    variants = {norm} if norm else set()
    for group in _TRIGGER_ALIAS_GROUPS:
        if norm in group:
            variants.update(group)
    return variants


def _is_pure_question_phrase(text: str) -> bool:
    try:
        from brain.ai.router import is_pure_question_not_action
        return bool(is_pure_question_not_action(text))
    except Exception:
        return False


class PlaybookStore:
    """Atomic local JSON store for Echo's taught rules and workflows."""

    def __init__(self, path: Optional[str] = None):
        self._explicit_path = path
        self.path = self._resolve_path()
        self._data: Dict[str, Any] = {"entries": []}
        self._load()

    def _resolve_path(self) -> str:
        if self._explicit_path:
            return self._explicit_path
        return PLAYBOOK_FILE

    def _is_unisolated_prod_under_pytest(self, target_path: str) -> bool:
        if "PYTEST_CURRENT_TEST" not in os.environ:
            return False
        if self._explicit_path:
            return False
        try:
            prod_default = os.path.abspath(os.path.join(DATABASE_DIR, "playbook.json"))
            return os.path.abspath(target_path) == prod_default
        except Exception:
            return False

    def _load(self) -> None:
        self.path = self._resolve_path()
        if self._is_unisolated_prod_under_pytest(self.path):
            self._data = {"entries": []}
            return
        try:
            if os.path.exists(self.path):
                with open(self.path, "r", encoding="utf-8") as fh:
                    parsed = json.load(fh)
                if isinstance(parsed, dict) and isinstance(parsed.get("entries"), list):
                    self._data = {"entries": list(parsed["entries"])}
                    return
                if isinstance(parsed, list):
                    self._data = {"entries": list(parsed)}
                    return
        except Exception:
            pass
        self._data = {"entries": []}

    def _save(self) -> None:
        self.path = self._resolve_path()
        if self._is_unisolated_prod_under_pytest(self.path):
            return
        parent = os.path.dirname(os.path.abspath(self.path))
        os.makedirs(parent, exist_ok=True)
        tmp_path = f"{self.path}.tmp.{os.getpid()}"
        with open(tmp_path, "w", encoding="utf-8") as fh:
            json.dump(self._data, fh, indent=2, ensure_ascii=False)
        os.replace(tmp_path, self.path)

    def _entries(self) -> List[Dict[str, Any]]:
        self._load()
        return list(self._data.get("entries") or [])

    def list_entries(self, kind: Optional[str] = None) -> List[Dict[str, Any]]:
        """Return taught entries sorted newest-first."""
        entries = self._entries()
        if kind:
            entries = [e for e in entries if e.get("kind") == kind]
        return sorted(entries, key=lambda item: float(item.get("updated_at") or 0.0), reverse=True)

    def add_or_update_rule(self, topic: str, instruction: str) -> Dict[str, Any]:
        """Store or update a learned rule/preference without duplicating the same topic."""
        clean_instruction = " ".join(str(instruction or "").strip().split())
        if not clean_instruction:
            raise ValueError("Rule instruction cannot be empty.")

        blocked, reason = _is_sensitive_playbook_text(f"{topic} {clean_instruction}")
        if blocked:
            raise PermissionError(reason)

        clean_topic = _extract_topic(clean_instruction, explicit_topic=topic)
        topic_words = set(_topic_tokens(clean_topic))

        entries = self._entries()
        now = time.time()
        matched_idx: Optional[int] = None
        for idx, entry in enumerate(entries):
            if entry.get("kind") != "rule":
                continue
            existing_topic = str(entry.get("topic") or "").strip().lower()
            if existing_topic == clean_topic.lower():
                matched_idx = idx
                break
            existing_words = set(_topic_tokens(existing_topic))
            if topic_words and existing_words:
                overlap = len(topic_words & existing_words) / float(max(len(topic_words), len(existing_words)))
                if overlap >= 0.55:
                    matched_idx = idx
                    break

        updated_entry = {
            "id": entries[matched_idx]["id"] if matched_idx is not None else f"rule_{uuid.uuid4().hex[:8]}",
            "kind": "rule",
            "topic": clean_topic,
            "instruction": clean_instruction,
            "updated_at": now,
        }
        if matched_idx is not None:
            entries[matched_idx] = updated_entry
            action = "updated"
        else:
            entries.append(updated_entry)
            action = "added"

        self._data["entries"] = entries
        self._save()
        return {**updated_entry, "action": action}

    def add_or_update_workflow(self, trigger: str, steps: List[str]) -> Dict[str, Any]:
        """Store or update a named multi-step workflow triggered by a user phrase."""
        clean_trigger = " ".join(str(trigger or "").strip().strip("\"'").split())
        clean_steps = [" ".join(str(s or "").strip().split()) for s in (steps or []) if str(s or "").strip()]
        if not clean_trigger or not clean_steps:
            raise ValueError("Workflow trigger and steps cannot be empty.")

        blocked, reason = _is_sensitive_playbook_text(clean_trigger + " ; " + " ; ".join(clean_steps))
        if blocked:
            raise PermissionError(reason)

        norm_trigger = _normalize_phrase(clean_trigger)
        entries = self._entries()
        now = time.time()
        matched_idx: Optional[int] = None
        for idx, entry in enumerate(entries):
            if entry.get("kind") != "workflow":
                continue
            if _normalize_phrase(entry.get("trigger") or "") == norm_trigger:
                matched_idx = idx
                break

        updated_entry = {
            "id": entries[matched_idx]["id"] if matched_idx is not None else f"wf_{uuid.uuid4().hex[:8]}",
            "kind": "workflow",
            "trigger": clean_trigger.lower(),
            "steps": clean_steps,
            "updated_at": now,
        }
        if matched_idx is not None:
            entries[matched_idx] = updated_entry
            action = "updated"
        else:
            entries.append(updated_entry)
            action = "added"

        self._data["entries"] = entries
        self._save()
        return {**updated_entry, "action": action}

    def find_matching_workflow(self, user_text: str) -> Optional[Dict[str, Any]]:
        """Match an explicit or natural imperative workflow invocation against saved workflows."""
        raw = str(user_text or "").strip()
        if not raw or _is_pure_question_phrase(raw):
            return None
        norm = _normalize_phrase(raw)
        if not norm:
            return None

        # Strip optional execution wrappers while never treating teach/forget/question phrases as runs
        if re.search(
            r"\b(?:when(?:ever)?\s+i\s+say|(?:remember\s+)?if\s+i\s+say|forget|delete|remove|what\s+have|show\s+my\s+playbook)\b",
            norm,
        ):
            return None
        stripped = re.sub(
            r"^(?:(?:hey|hi|hello)\s+)?(?:echo\s+)?(?:please\s+)?(?:open|launch|start|run|do|execute|go\s+to|trigger)\s+",
            "",
            norm,
        ).strip()
        stripped = re.sub(r"\s+(?:workflow|playbook|shortcut)$", "", stripped).strip()

        candidate_variants = _expand_trigger_variants(norm) | _expand_trigger_variants(stripped)
        for entry in self.list_entries(kind="workflow"):
            trig = _normalize_phrase(entry.get("trigger") or "")
            if not trig:
                continue
            if _expand_trigger_variants(trig) & candidate_variants:
                return entry
        return None

    def get_relevant_rules(self, query: str = "", max_items: int = 6) -> List[Dict[str, Any]]:
        """Return up to max_items rules ranked by query relevance and recency."""
        rules = self.list_entries(kind="rule")
        if not rules:
            return []
        q_tokens = set(_topic_tokens(query))
        if not q_tokens:
            return rules[:max_items]

        scored: List[Tuple[int, float, Dict[str, Any]]] = []
        for entry in rules:
            text_tokens = set(_topic_tokens(f"{entry.get('topic', '')} {entry.get('instruction', '')}"))
            overlap = len(q_tokens & text_tokens)
            scored.append((overlap, float(entry.get("updated_at") or 0.0), entry))

        scored.sort(key=lambda item: (item[0], item[1]), reverse=True)
        return [item[2] for item in scored[:max_items]]

    def format_prompt_block(self, query: str = "", max_items: int = 6, for_cloud: bool = False) -> str:
        """Render a compact prompt block of learned rules for LLM or Pilot planners."""
        selected = self.get_relevant_rules(query=query, max_items=max_items)
        if not selected:
            return ""
        lines: List[str] = ["=== LEARNED WORK PLAYBOOK (FOLLOW THESE) ==="]
        for entry in selected[:max_items]:
            topic = str(entry.get("topic") or "rule").strip()
            instr = str(entry.get("instruction") or "").strip()
            if not instr:
                continue
            line = f"- [{topic}] {instr}"
            if for_cloud:
                try:
                    from brain.ai.privacy_scrubber import scrub_text_for_cloud
                    line = scrub_text_for_cloud(line)
                except Exception:
                    pass
            lines.append(line)
        return "\n".join(lines) if len(lines) > 1 else ""

    def format_human_summary(self) -> str:
        """Render a readable list of all taught rules and workflows."""
        rules = self.list_entries(kind="rule")
        workflows = self.list_entries(kind="workflow")
        if not rules and not workflows:
            return (
                "You haven't taught me any Playbook rules or custom workflows yet. "
                "Try saying 'tip: when I ask about movies, check D drive first' or "
                "'whenever I say study mode, mute volume and set brightness to 45'."
            )
        lines: List[str] = []
        if rules:
            lines.append("Learned rules:")
            for r in rules:
                lines.append(f"- [{r.get('topic', 'general')}] {r.get('instruction', '')}")
        if workflows:
            if lines:
                lines.append("")
            lines.append("Learned workflows:")
            for wf in workflows:
                steps_str = " -> ".join(wf.get("steps") or [])
                lines.append(f"- '{wf.get('trigger', '')}': {steps_str}")
        return "\n".join(lines)

    def forget_entry(self, query: str) -> List[Dict[str, Any]]:
        """Delete any rules or workflows matching query by topic, trigger, or instruction words."""
        raw_q = str(query or "").strip().strip("\"'")
        norm_q = _normalize_phrase(raw_q)
        q_tokens = set(_topic_tokens(raw_q))
        if not norm_q and not q_tokens:
            return []

        entries = self._entries()
        kept: List[Dict[str, Any]] = []
        removed: List[Dict[str, Any]] = []
        for entry in entries:
            if entry.get("kind") == "workflow":
                hay = _normalize_phrase(f"{entry.get('trigger', '')} {' '.join(entry.get('steps') or [])}")
            else:
                hay = _normalize_phrase(f"{entry.get('topic', '')} {entry.get('instruction', '')}")
            hay_tokens = set(_topic_tokens(hay))
            matched = bool(
                (norm_q and norm_q in hay)
                or (q_tokens and q_tokens.issubset(hay_tokens))
                or (q_tokens and len(q_tokens & hay_tokens) >= 1 and len(q_tokens) == 1)
            )
            if matched:
                removed.append(entry)
            else:
                kept.append(entry)

        if removed:
            self._data["entries"] = kept
            self._save()
        return removed


def parse_playbook_command(text: str) -> Optional[Dict[str, Any]]:
    """Parse natural Playbook inspect, forget, workflow, or rule-teaching commands."""
    raw = " ".join(str(text or "").strip().split())
    if not raw:
        return None
    low = raw.lower()
    low_clean = _normalize_phrase(raw)

    # 1. Inspect playbook ("what have I taught you?", "show my playbook")
    if re.fullmatch(
        r"(?:please\s+)?(?:"
        r"what\s+(?:have\s+i|did\s+i)\s+taught\s+you|"
        r"what\s+do\s+you\s+(?:remember|know)\s+from\s+(?:my\s+)?(?:playbook|tips|rules)|"
        r"(?:show|list|view|open)\s+(?:my\s+)?(?:playbook|taught\s+(?:rules|workflows)|learned\s+(?:rules|workflows))"
        r")",
        low_clean,
    ):
        return {"action": "list"}

    # 2. Forget / delete a taught rule or workflow (never hijack "delete routine ...")
    m_forget = re.match(
        r"^(?:please\s+)?(?:"
        r"forget\s+(?:the\s+)?(?:rule|tip|workflow|procedure|playbook)\s+(?:about|for|on|named|called)?\s*|"
        r"(?:delete|remove)\s+(?:the\s+)?(?:rule|tip|workflow|procedure|playbook)\s+(?:about|for|on|named|called)?\s*"
        r")(.+?)[.!?]*$",
        raw,
        re.IGNORECASE,
    )
    if m_forget and "routine" not in low_clean:
        q = m_forget.group(1).strip().strip("\"'")
        if q and q.lower() not in {"me", "everything", "that"}:
            return {"action": "forget", "query": q}

    # 3. Teach workflow (supports casual phrasing like "remember if i say youtube u need to click window +5...oki")
    wf_patterns = (
        r"^(?:(?:hey|hi)\s+)?(?:echo\s+)?(?:remember|note|know)?\s*(?:that\s+)?if\s+i\s+say\s+[\"']?(.+?)[\"']?\s*(?:,\s*(?:(?:then\s+)?(?:u|you)\s+(?:need\s+to|should|have\s+to|must|gotta|can)\s+)?|:\s*|\b(?:u|you)\s+(?:need\s+to|should|have\s+to|must|gotta|can)\s+|\bdo\s+)\s*(.+)$",
        r"^whenever\s+i\s+say\s+[\"']?(.+?)[\"']?\s*(?:,|:\s*|\b(?:u|you)\s+(?:need\s+to|should|have\s+to|must)\s+|\bdo\b)\s*(.+)$",
        r"^whenever\s+i\s+say\s+[\"'](.+?)[\"']\s+(.+)$",
        r"^whenever\s+i\s+say\s+(\S+)\s+((?:press|hit|click|tap|send|open|mute|unmute|set|scroll|close|run|go|start)\b.+)$",
        r"^when\s+i\s+say\s+[\"']?(.+?)[\"']?\s*(?:\bdo\b|:\s*|\b(?:u|you)\s+(?:need\s+to|should|have\s+to|must)\s+)\s*(.+)$",
        r"^when\s+i\s+say\s+[\"']?(.+?)[\"']?\s*,\s*(.+)$",
        r"^(?:teach\s+you|how\s+to\s+do)\s+[\"']?(.+?)[\"']?\s*:\s*(.+)$",
    )
    for idx, pat in enumerate(wf_patterns):
        m_wf = re.match(pat, raw, re.IGNORECASE)
        if not m_wf:
            continue
        trigger = m_wf.group(1).strip().strip("\"'")
        raw_steps = m_wf.group(2).strip()
        steps = _split_workflow_steps(raw_steps)
        if not trigger or not steps:
            continue
        # Respect existing RoutineManager for plain "when i say <name>, <routine steps>"
        if idx == 5:
            try:
                from execution.routines import RoutineManager
                if RoutineManager().parse_command(raw) is not None:
                    return None
            except Exception:
                pass
        return {"action": "teach_workflow", "trigger": trigger, "steps": steps, "raw": raw}

    # Guard pure questions from accidentally being parsed as rule teaching
    if _is_pure_question_phrase(raw):
        return None

    # 4. Teach rules / tips / corrections
    m_tip = re.match(r"^(?:tip|rule|playbook)\s*[:\-]\s*(.+)$", raw, re.IGNORECASE)
    if m_tip:
        instr = m_tip.group(1).strip()
        return {"action": "teach_rule", "topic": _extract_topic(instr), "instruction": instr, "raw": raw}

    m_when_ask = re.match(
        r"^(?:(?:actually|correction)\s*[:,]?\s*)?when\s+i\s+ask\s+(?:about|for)\s+(.+?)\s*,\s*(.+)$",
        raw,
        re.IGNORECASE,
    )
    if m_when_ask:
        topic_part = m_when_ask.group(1).strip()
        action_part = m_when_ask.group(2).strip()
        return {
            "action": "teach_rule",
            "topic": _extract_topic(topic_part),
            "instruction": raw,
            "raw": raw,
        }

    m_rem = re.match(r"^(?:remember|note)\s+(?:how\s+to\s+|that\s+)(.+)$", raw, re.IGNORECASE)
    if m_rem:
        body = m_rem.group(1).strip()
        topic = _extract_topic(body.split(":", 1)[0] if ":" in body else body)
        return {"action": "teach_rule", "topic": topic, "instruction": body, "raw": raw}

    m_from_now = re.match(r"^(?:from\s+now\s+on|next\s+time)\s*,?\s*(.+)$", raw, re.IGNORECASE)
    if m_from_now and not raw.endswith("?"):
        body = m_from_now.group(1).strip()
        return {"action": "teach_rule", "topic": _extract_topic(body), "instruction": body, "raw": raw}

    m_always = re.match(
        r"^always\s+(?:(?:check|use|keep|show|open|search|ask|reply|confirm|prefer|prioritize|put|run)\b.+|.+\s+when\s+i\s+.+)$",
        raw,
        re.IGNORECASE,
    )
    if m_always and not raw.endswith("?"):
        return {"action": "teach_rule", "topic": _extract_topic(raw), "instruction": raw, "raw": raw}

    m_dont = re.match(
        r"^(?:don'?t|do\s+not|never)\s+(.+?)(?:,\s*|\s+instead\s+)(.+)$",
        raw,
        re.IGNORECASE,
    )
    if m_dont and not raw.endswith("?"):
        return {"action": "teach_rule", "topic": _extract_topic(raw), "instruction": raw, "raw": raw}

    # 5. Conversational strategy tips ("u can see taskbar ryt... so i say any apps from taskbar.. u can use window key shortcuts to open oki")
    if not raw.endswith("?") and re.search(
        r"(?:\bso\s+(?:if\s+)?i\s+(?:say|ask\s+(?:for|about))\b|\bwhen\s+i\s+(?:say|ask\s+(?:for|about))\b).+?"
        r"\b(?:u|you)\s+(?:can|could|should|need\s+to)\s+(?:use|check|open|run|press|hit|click|look|do)\b",
        raw,
        re.IGNORECASE,
    ):
        cleaned_tip = _strip_teaching_filler(raw)
        # Drop leading rhetorical warmup ("u can see taskbar ryt... ") before "so i say ..." if present
        m_so = re.search(r"\b(?:so\s+(?:if\s+)?i\s+(?:say|ask)|when\s+i\s+(?:say|ask))\b(.+)$", cleaned_tip, re.IGNORECASE)
        body = m_so.group(0).strip() if m_so else cleaned_tip
        body = re.sub(r"\.{2,}", ", ", body)
        body = " ".join(body.split())
        topic = _extract_topic(body)
        if body:
            return {
                "action": "teach_rule",
                "topic": topic,
                "instruction": body,
                "raw": raw,
                "strategy_tip": True,
            }

    return None
