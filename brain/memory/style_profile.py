"""Local adaptive user texting style profile and silent feedback detector."""

from __future__ import annotations

from datetime import datetime, timezone
import json
import os
import re
import tempfile
import threading
from typing import Any, Dict, List, Optional

import config.constants as _constants
from config.constants import DATABASE_DIR, STYLE_PROFILE_FILE


_SHORTHAND_TOKENS = frozenset({
    "lap", "lappy", "alr", "oki", "bro", "yt", "box",
    "tbh", "ngl", "idk", "rn", "pls", "plz", "u", "ur", "ig", "fr",
})

_FEEDBACK_RULES = (
    (
        re.compile(r"\b(?:too\s+long|be\s+shorter|shorter|keep\s+it\s+short|less\s+wordy|tl;?dr)\b", re.IGNORECASE),
        {"length_pref": "terse", "pinned_length": True, "note": "Keep replies extra short.", "ack": "Got it — keeping it tight."},
    ),
    (
        re.compile(r"\b(?:more\s+details?|be\s+(?:more\s+)?detailed|explain\s+more|elaborate\s+more|give\s+more\s+detail)\b", re.IGNORECASE),
        {"length_pref": "detailed", "pinned_length": True, "note": "Give fuller detail when asked.", "ack": "Got it — I'll unpack it more."},
    ),
    (
        re.compile(r"\b(?:be\s+straight|straight\s+up|just\s+tell\s+me|no\s+fluff|less\s+fluff|get\s+to\s+the\s+point)\b", re.IGNORECASE),
        {"tone_mode": "straight", "note": "Go straight to the answer, zero fluff.", "ack": "Fair — straight to the point."},
    ),
    (
        re.compile(r"\b(?:less\s+formal|be\s+chill|more\s+casual|talk\s+(?:normal|casual)|relax|chill)\b", re.IGNORECASE),
        {"tone_mode": "chill", "humor_affinity": "dry_light", "note": "Keep it casual and relaxed.", "ack": "Gotcha — keeping it chill."},
    ),
    (
        re.compile(r"\b(?:don'?t\s+be\s+clingy|stop\s+being\s+clingy|not\s+a\s+therapist|stop\s+apologizing|too\s+robotic)\b", re.IGNORECASE),
        {"anti_clingy": True, "note": "Zero clinginess, no fake empathy or bot apologies.", "ack": "Fair call — no bot-speak."},
    ),
)

_STYLE_PREFIX_STRIP = re.compile(
    r"^(?:(?:hey|hi|hello)\s+)?(?:echo\s+)?(?:please\s+|can\s+you\s+|could\s+you\s+)*",
    re.IGNORECASE,
)


def _default_profile() -> Dict[str, Any]:
    return {
        "version": 1,
        "turns_observed": 0,
        "avg_user_words": 0.0,
        "length_pref": "balanced",
        "pinned_length": False,
        "tone_mode": "chill",
        "uses_shorthand": False,
        "shorthand_examples": [],
        "lowercase_casual": True,
        "humor_affinity": "dry_light",
        "anti_clingy": True,
        "explicit_notes": [],
        "updated_at": "",
    }


def detect_style_feedback(user_message: str) -> Optional[Dict[str, Any]]:
    """Detect natural user vibe/length feedback without rigid commands."""
    raw = " ".join(str(user_message or "").strip().split())
    if not raw or "=== ATTACHMENTS ===" in raw:
        return None
    stripped = _STYLE_PREFIX_STRIP.sub("", raw).strip(" .!?,:;")
    if not stripped:
        return None

    word_count = len(stripped.split())
    matched: Optional[Dict[str, Any]] = None
    for pat, cfg in _FEEDBACK_RULES:
        if pat.search(stripped):
            matched = dict(cfg)
            break

    if matched is None:
        return None

    # Standalone only if the message itself is compact vibe feedback (never swallow a real question/task)
    is_question = "?" in raw and word_count > 5
    has_other_task = bool(re.search(r"\b(?:explain|open|scroll|click|search|create|delete|find|show|brightness|volume|wifi|battery)\b", stripped.lower()))
    matched["standalone"] = bool(word_count <= 7 and not is_question and not has_other_task)
    return matched


class StyleProfile:
    """Stores and updates the user's local communication style quietly on disk."""

    def __init__(self, filepath: Optional[str] = None):
        self._explicit_filepath = filepath
        self._lock = threading.Lock()
        self._lowercase_hits = 0

    def _resolve_path(self) -> str:
        if self._explicit_filepath:
            return self._explicit_filepath
        # Honor live monkeypatches on either this module or config.constants
        mod_path = STYLE_PROFILE_FILE
        const_path = getattr(_constants, "STYLE_PROFILE_FILE", mod_path)
        default_prod = os.path.normcase(os.path.abspath(os.path.join(DATABASE_DIR, "style_profile.json")))
        if os.path.normcase(os.path.abspath(mod_path)) != default_prod:
            return mod_path
        return const_path

    def _is_unisolated_prod_under_pytest(self, path: str) -> bool:
        if "PYTEST_CURRENT_TEST" not in os.environ or self._explicit_filepath is not None:
            return False
        default_prod = os.path.normcase(os.path.abspath(os.path.join(DATABASE_DIR, "style_profile.json")))
        return os.path.normcase(os.path.abspath(path)) == default_prod

    def load(self) -> Dict[str, Any]:
        path = self._resolve_path()
        base = _default_profile()
        if self._is_unisolated_prod_under_pytest(path) or not os.path.isfile(path):
            return base
        try:
            with open(path, "r", encoding="utf-8") as f:
                loaded = json.load(f)
            if isinstance(loaded, dict):
                base.update(loaded)
        except Exception:
            pass
        return base

    def _save(self, data: Dict[str, Any]) -> None:
        path = self._resolve_path()
        if self._is_unisolated_prod_under_pytest(path):
            return
        os.makedirs(os.path.dirname(path), exist_ok=True)
        fd, tmp_path = tempfile.mkstemp(prefix=".style_", suffix=".tmp", dir=os.path.dirname(path))
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as f:
                json.dump(data, f, indent=2, ensure_ascii=False)
            os.replace(tmp_path, path)
        finally:
            if os.path.exists(tmp_path):
                try:
                    os.remove(tmp_path)
                except Exception:
                    pass

    def observe_turn(self, user_message: str) -> Optional[str]:
        """Observe one user message quietly, updating local style stats and explicit feedback."""
        raw = " ".join(str(user_message or "").strip().split())
        if not raw or "=== ATTACHMENTS ===" in raw:
            return None

        feedback = detect_style_feedback(raw)
        with self._lock:
            data = self.load()
            turns = int(data.get("turns_observed") or 0) + 1
            words = re.findall(r"[A-Za-z0-9']+", raw)
            wc = len(words)
            prev_avg = float(data.get("avg_user_words") or 0.0)
            avg_words = float(wc) if turns == 1 else round((prev_avg * 0.75) + (wc * 0.25), 2)

            data["turns_observed"] = turns
            data["avg_user_words"] = avg_words
            if not bool(data.get("pinned_length")):
                if avg_words <= 7.0:
                    data["length_pref"] = "terse"
                elif avg_words >= 20.0:
                    data["length_pref"] = "detailed"
                else:
                    data["length_pref"] = "balanced"

            lower_words = [w.lower() for w in words]
            found_short = [tok for tok in lower_words if tok in _SHORTHAND_TOKENS]
            if found_short:
                existing_short = list(data.get("shorthand_examples") or [])
                for tok in found_short:
                    if tok not in existing_short:
                        existing_short.append(tok)
                data["shorthand_examples"] = existing_short[:8]
                data["uses_shorthand"] = True

            if raw == raw.lower() and any(ch.isalpha() for ch in raw):
                self._lowercase_hits += 1
                data["lowercase_casual"] = True
            elif turns >= 4 and self._lowercase_hits == 0 and raw[0].isupper():
                data["lowercase_casual"] = False

            ack: Optional[str] = None
            if feedback:
                for k in ("length_pref", "pinned_length", "tone_mode", "humor_affinity", "anti_clingy"):
                    if k in feedback:
                        data[k] = feedback[k]
                note = str(feedback.get("note") or "").strip()
                if note:
                    notes: List[str] = list(data.get("explicit_notes") or [])
                    if note in notes:
                        notes.remove(note)
                    notes.insert(0, note)
                    data["explicit_notes"] = notes[:4]
                if feedback.get("standalone"):
                    ack = str(feedback.get("ack") or "Got it.")

            data["updated_at"] = datetime.now(timezone.utc).isoformat()
            self._save(data)
            return ack

    def format_prompt_block(self) -> str:
        """Render a compact <= 4 line local style guide for LLM turns."""
        data = self.load()
        length_pref = str(data.get("length_pref") or "balanced")
        tone_mode = str(data.get("tone_mode") or "chill")
        casual_bits: List[str] = [f"{length_pref} replies"]
        if data.get("lowercase_casual"):
            casual_bits.append("relaxed lowercase rhythm")
        if data.get("uses_shorthand") and data.get("shorthand_examples"):
            tags = ", ".join(str(x) for x in list(data.get("shorthand_examples"))[:4])
            casual_bits.append(f"understands shorthand ({tags})")

        lines = [
            "=== USER STYLE PROFILE ===",
            f"- Rhythm: {'; '.join(casual_bits)}.",
            f"- Vibe: {tone_mode}, sharp, light dry wit when fitting; zero clinginess or customer-support clichés.",
        ]
        notes = [str(n).strip() for n in (data.get("explicit_notes") or []) if str(n).strip()]
        if notes:
            lines.append(f"- User feedback: {'; '.join(notes[:2])}")
        return "\n".join(lines[:4])
