import re
from typing import Tuple, Optional

class ProfileExtractor:
    """
    Extracts only clear, low-risk explicit preferences. No model-generated guesses.
    """
    def __init__(self, ai_router=None, memory=None):
        self.ai = ai_router
        self.memory = memory

    @staticmethod
    def preference_to_forget(text: str) -> Optional[str]:
        value = " ".join(str(text or "").lower().split())
        if not re.search(r"\bforget\b", value):
            return None
        if re.search(r"\b(?:short|concise|brief|detailed|long)\s+answers?\b", value) or re.search(r"\b(?:answer|response)\s*length\b", value):
            return "response_length"
        if re.search(r"\b(?:tone|style|response style)\b", value):
            return "response_tone"
        if re.search(r"\b(?:old tasks|previous tasks)\b", value):
            return "old_task_references"
        if re.search(r"\b(?:chatbox|chat box|normal task completion)\b", value):
            return "task_completion_chat"
        if re.search(r"\b(?:chrome|edge|firefox|notepad|vscode|visual studio code|preferred\s+(?:application|app)|browser)\b", value):
            return "preferred_application"
        if re.search(r"\b(?:topics?(?:\s+of)?\s+interest|interests?)\b", value):
            return "topics_of_interest"
        return None

    def extract(self, text: str) -> Optional[Tuple[str, str, str]]:
        """
        Returns (scope, key, value) if a preference is found.
        Scopes: "USER_PERSISTENT", "CURRENT_PROJECT", "TEMPORARY"
        """
        text = text.strip()
        text_lower = text.lower()

        # A correction of the current turn affects routing, but is not itself
        # a durable preference unless the user explicitly asks for persistence.
        if re.search(r"\bi meant (?:conversation|a conversation), not (?:a )?task\b", text_lower):
            return None

        if any(marker in text_lower for marker in ("forget my preference", "forget that preference", "don't remember that")):
            return None

        # Check explicit budget statements
        budget_match = re.search(r"\b(?:remember\s+that\s+)?(?:my\s+)?budget\s+for\s+(?:the\s+)?(.+?)\s+is\s+(\$?[0-9,]+(?:\s*[a-z]+)?)\b", text_lower)
        if budget_match:
            target = budget_match.group(1).strip()
            amount = budget_match.group(2).strip()
            key = "pc_budget" if "pc" in target else f"{target[:20].replace(' ', '_')}_budget"
            return ("USER_PERSISTENT", key, amount)

        # Check explicit multi-word favorite statements (preserve value case)
        fav_match = re.search(
            r"\b(?:remember\s+(?:that\s+)?)?(?:my\s+)?favou?rite\s+([a-z][a-z0-9 _-]{0,40}?)\s+is\s+([^.!?]+)[.!?]*$",
            text,
            re.IGNORECASE,
        )
        if fav_match:
            category = re.sub(r"[\s-]+", "_", fav_match.group(1).strip().lower()).strip("_")
            val = " ".join(fav_match.group(2).strip().split())
            if category and val and len(val) <= 80:
                return ("USER_PERSISTENT", f"favorite_{category}", val)

        # General explicit "Remember (that) my <attribute> is <value>" facts
        remember_attr = re.search(
            r"^\s*(?:please\s+)?remember\s+(?:that\s+)?my\s+([a-z][a-z0-9 _-]{0,40}?)\s+(?:is|are)\s+([^.!?]+)[.!?]*$",
            text,
            re.IGNORECASE,
        )
        if remember_attr:
            attr = re.sub(r"[\s-]+", "_", remember_attr.group(1).strip().lower()).strip("_")
            val = " ".join(remember_attr.group(2).strip().split())
            if attr and val and len(val) <= 120:
                return ("USER_PERSISTENT", attr, val)

        # General explicit "Remember (that) I <statement>" facts
        remember_self = re.search(
            r"^\s*(?:please\s+)?remember\s+(?:that\s+)?i\s+([^.!?]{2,120})[.!?]*$",
            text,
            re.IGNORECASE,
        )
        if remember_self:
            fact = " ".join(remember_self.group(1).strip().split())
            if fact:
                key_slug = re.sub(r"[^a-z0-9]+", "_", fact.lower()).strip("_")[:48]
                return ("USER_PERSISTENT", f"user_fact_{key_slug or 'note'}", f"User {fact}")

        rules = (
            (r"\b(?:keep|make) (?:your |the )?answers?\s+(short|concise|brief|detailed|long)\b", "response_length"),
            (r"\b(?:always )?(?:be|use a)\s+(friendly|warm|formal|casual|direct)\s+(?:tone|style)\b", "response_tone"),
            (r"\b(?:don't|do not|never) bring up old tasks unless i ask\b", "old_task_references"),
            (r"\b(?:don't|do not|never) open (?:the )?chatbox for normal task completion\b", "task_completion_chat"),
            (r"\b(?:i )?prefer\s+(?:using )?(chrome|edge|firefox|notepad|vscode|visual studio code)\b", "preferred_application"),
            (r"\bi (?:really )?like\s+(science|history|music|space|technology|coding|nature)\b", "topics_of_interest"),
        )
        for pattern, key in rules:
            match = re.search(pattern, text_lower)
            if match:
                value = (match.group(1) if match.lastindex else "do not bring up old tasks unless asked")
                if key == "task_completion_chat":
                    value = "notify without opening chat for normal task completion"
                if len(value.strip()) <= 120:
                    return ("USER_PERSISTENT", key, value.strip())
        return None
