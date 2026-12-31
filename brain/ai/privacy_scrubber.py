"""
brain/ai/privacy_scrubber.py

Pre-cloud secret, OTP, and payment card scrubber.
Adapted cleanly from OpenUltron's redaction guardrails (Apache License 2.0)
so API keys, OTPs, Luhn-valid card numbers, and explicit passwords are
masked before reaching external cloud providers or cloud-bound logs, while
keeping local inference untouched.
"""

from __future__ import annotations

import copy
import re
from typing import Any, Dict, List, Optional, Tuple


_PRIVATE_KEY_RE = re.compile(
    r"-----BEGIN [A-Z ]*PRIVATE KEY-----.*?(?:-----END [A-Z ]*PRIVATE KEY-----|$)",
    re.DOTALL,
)

# API keys, personal access tokens, Slack/AWS/Google/Groq/NVIDIA/OpenAI tokens, JWTs, Bearer headers
_API_KEY_PATTERNS: Tuple[re.Pattern[str], ...] = (
    _PRIVATE_KEY_RE,
    re.compile(r"\bnvapi-[A-Za-z0-9_-]{10,}"),
    re.compile(r"\bgsk_[A-Za-z0-9_-]{10,}"),
    re.compile(r"\bsk-[A-Za-z0-9_-]{10,}"),
    re.compile(r"\b(?:rk|pk)-[A-Za-z0-9_-]{10,}"),
    re.compile(r"\bAIza[0-9A-Za-z_-]{16,}"),
    re.compile(r"\b(?:ghp|gho|ghu|ghs|github_pat)_[A-Za-z0-9_]{12,}"),
    re.compile(r"\bxox[abpr]-[A-Za-z0-9-]{8,}"),
    re.compile(r"\bAKIA[0-9A-Z]{16}\b"),
    re.compile(r"\bya29\.[0-9A-Za-z_-]{12,}"),
    re.compile(r"\beyJ[A-Za-z0-9_-]{10,}\.[A-Za-z0-9_-]{10,}\.[A-Za-z0-9_-]{10,}"),
)

_BEARER_RE = re.compile(r"(?i)\b(Bearer\s+)[A-Za-z0-9._\-]{10,}")

# OTP / 2FA / verification / passcode / PIN in explicit verification context only
_OTP_FORWARD_RE = re.compile(
    r"(?i)(\b(?:otp|one[- ]time(?:\s+(?:code|passcode|password))?|verification(?:\s+code)?|"
    r"security\s+code|login\s+code|passcode|2fa(?:\s+code)?|pin(?:\s+code)?|code\s+is)\b"
    r"[^.\n\d]{0,30}?\b)\d{4,8}\b"
)
_OTP_REVERSE_RE = re.compile(
    r"(?i)\b\d{4,8}(\s+is\s+(?:my|your|the)\s+(?:otp|verification\s+code|passcode|2fa(?:\s+code)?|pin(?:\s+code)?)\b)"
)

# Explicit secret / password / CVV assignments
_EXPLICIT_SECRET_RE = re.compile(
    r"(?i)(\b(?:my\s+password|password|passwd|pwd|cvv|cvc)\b\s*(?:is|:|=)\s*)([^\s,;\"']+)"
)
_ASSIGNED_TOKEN_RE = re.compile(
    r"(?i)(\b(?:api[_ -]?key|access[_ -]?token|auth[_ -]?token|secret)\b\s*(?:is|:|=)\s*)([^\s,;\"']+)"
)

# Payment card candidates (13 to 19 digits, optionally grouped with spaces or hyphens)
_CARD_CANDIDATE_RE = re.compile(r"(?<!\d)(?:\d[ -]?){12,18}\d(?!\d)")


def luhn_check(digits: str) -> bool:
    """Return True when *digits* passes standard Luhn card validation."""
    if not digits or not digits.isdigit() or not (13 <= len(digits) <= 19):
        return False
    # Reject runs of identical digits (e.g. 0000000000000)
    if len(set(digits)) == 1:
        return False
    total = 0
    alt = False
    for ch in reversed(digits):
        d = int(ch)
        if alt:
            d *= 2
            if d > 9:
                d -= 9
        total += d
        alt = not alt
    return total % 10 == 0


def scrub_text_for_cloud(text: str) -> str:
    """Redact API keys, OTPs, Luhn-valid payment cards, and explicit passwords before cloud transit."""
    if not text:
        return "" if text == "" else str(text)
    out = str(text)

    for pattern in _API_KEY_PATTERNS:
        out = pattern.sub("[REDACTED_API_KEY]", out)

    out = _BEARER_RE.sub(r"\1[REDACTED_API_KEY]", out)
    out = _ASSIGNED_TOKEN_RE.sub(
        lambda m: f"{m.group(1)}{'[REDACTED_API_KEY]' if '[REDACTED_API_KEY]' not in m.group(2) else m.group(2)}",
        out,
    )
    out = _EXPLICIT_SECRET_RE.sub(r"\1[REDACTED_SECRET]", out)
    out = _OTP_FORWARD_RE.sub(r"\1[REDACTED_OTP]", out)
    out = _OTP_REVERSE_RE.sub(r"[REDACTED_OTP]\1", out)

    def _replace_card(match: re.Match[str]) -> str:
        raw = match.group(0)
        digits = re.sub(r"[ -]", "", raw)
        if luhn_check(digits):
            return "[REDACTED_CARD]"
        return raw

    out = _CARD_CANDIDATE_RE.sub(_replace_card, out)
    return out


def scrub_messages_for_cloud(messages: Optional[List[Dict[str, Any]]]) -> Optional[List[Dict[str, Any]]]:
    """Return a deep-safe copy of multi-turn chat messages with secrets scrubbed from string contents."""
    if messages is None:
        return None
    scrubbed: List[Dict[str, Any]] = []
    for msg in messages:
        if not isinstance(msg, dict):
            continue
        cloned = copy.deepcopy(msg)
        content = cloned.get("content")
        if isinstance(content, str):
            cloned["content"] = scrub_text_for_cloud(content)
        elif isinstance(content, list):
            for part in cloned["content"]:
                if isinstance(part, dict) and isinstance(part.get("text"), str):
                    part["text"] = scrub_text_for_cloud(part["text"])
        scrubbed.append(cloned)
    return scrubbed


def contains_sensitive_text(text: str) -> bool:
    """Return True when *text* contains a secret, key, OTP, or Luhn card pattern."""
    raw = str(text or "")
    if not raw:
        return False
    return scrub_text_for_cloud(raw) != raw
