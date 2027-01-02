"""
brain/ai/router.py

Intelligent AI Router with dynamic fallback and health awareness.
"""

import ast
import operator
import socket
import time
import re
import os
import threading
import json
import ntpath
from datetime import datetime
from typing import Optional, Callable, Dict, Tuple

from brain.ai.ollama import OllamaModel
from brain.ai.gemini import GeminiModel
from brain.ai.groq import GroqModel
from brain.ai.cerebras import CerebrasModel
from brain.ai.local_llm import LocalLLMProvider
from brain.ai.tools import CANONICAL_TOOL_SCHEMAS
from brain.ai.health import ProviderHealthManager, HealthState
from config.constants import AI_TIMING_LOG_FILE

_CLOUD_PROVIDERS = ("groq", "cerebras", "gemini")
_CLOUD_PROVIDER_SET = frozenset(_CLOUD_PROVIDERS)


def _redact_api_keys(text: str) -> str:
    from config.settings import GROQ_API_KEY, CEREBRAS_API_KEY, GEMINI_API_KEY
    from brain.ai.privacy_scrubber import scrub_text_for_cloud
    out = scrub_text_for_cloud(str(text or ""))
    for secret in (GROQ_API_KEY, CEREBRAS_API_KEY, GEMINI_API_KEY):
        if secret:
            out = out.replace(secret, "***")
    return out

_FAST_CONVERSATION_MESSAGES = frozenset({
    "hi", "hello", "hey", "yo", "hello echo", "hey echo", "hi echo",
    "good morning", "good afternoon", "good evening", "how are you",
    "how are you echo", "what's up", "whats up", "thanks", "thank you",
    "thanks echo", "thank you echo", "got it", "okay", "ok", "alright",
    "cool", "nice", "great", "are you there",
})


def is_fast_conversation(prompt: str) -> bool:
    """Recognize standalone greetings and acknowledgments that need no task memory."""
    normalized = re.sub(r"[.!?,]+$", "", prompt.lower().strip())
    return " ".join(normalized.split()) in _FAST_CONVERSATION_MESSAGES


def _extract_user_message_block(prompt: str) -> str:
    """Extract the === USER MESSAGE === section when given a structured prompt, else raw prompt."""
    text = str(prompt or "")
    match = re.search(
        r"===\s*USER MESSAGE\s*===\s*(.*?)(?=\n===\s*[A-Z][A-Z _-]*\s*===|\Z)",
        text,
        re.IGNORECASE | re.DOTALL,
    )
    return (match.group(1) if match else text).strip()


def requires_internet(prompt: str) -> bool:
    """Identify live-web intent from the user's request, not injected context."""
    raw_lower = " ".join(str(prompt or "").lower().split())
    if (
        raw_lower.startswith("extract the current conversation state based on these new exchanges")
        or raw_lower.startswith("summarize the following conversation session")
    ):
        return False

    text = " ".join(_extract_user_message_block(prompt).lower().split())
    if not text:
        return False

    # Transformations of supplied material remain local even when the supplied
    # text itself mentions web searches or current events.
    if re.match(
        r"^(?:summari[sz]e|rewrite|rephrase|translate|explain|review)\s+(?:this|the following|my)\s+(?:text|paragraph|passage|code|snippet|document)\b",
        text,
    ):
        return False

    remote_action = re.search(
        r"\b(?:search|browse|look\s+up|google)\b.{0,100}\b(?:google|web|online|internet|latest|news|weather|price|vulnerabilit(?:y|ies))\b"
        r"|\b(?:browse|surf)\s+(?:the\s+)?(?:web|internet)\b"
        r"|\b(?:open|visit|go\s+to|check)\s+(?:https?://|www\.|(?:youtube|google)(?:\.com)?\b)"
        r"|\bcheck\s+(?:this|the)\s+(?:website|webpage|web\s+page|site)\b"
        r"|\bhttps?://\S+|\bwww\.\S+",
        text,
    )
    if remote_action:
        return True

    # Current/latest phrasing asks for time-sensitive facts. Ordinary factual
    # questions and local OS/hardware queries stay eligible locally.
    local_system_markers = (
        r"\b(?:battery|charging|ram|memory|cpu|gpu|npu|disk|drive|storage|"
        r"process(?:es)?|apps?|programs?|services?|specs?|specifications?|"
        r"wi-?fi|network\s+adapter|windows|system|laptop|computer|pc|desktop|"
        r"downloads|documents|pictures|videos|folder|files?|screen|window|echo)\b"
    )
    web_topic_markers = (
        r"\b(?:news|weather|price|score|headlines|traffic|stock|bitcoin|"
        r"happened|happening|version|release|web|online|internet|google|youtube)\b"
    )
    if re.search(r"\b(?:latest|current(?:ly)?|most\s+recent|real[ -]time|live)\b", text):
        if re.search(local_system_markers, text) and not re.search(web_topic_markers, text):
            return False
        return True

    if re.search(r"\b(?:today|today's|todays|right\s+now)\b", text):
        return bool(
            re.search(
                r"\b(?:news|weather|price|score|headlines|traffic|stock|bitcoin|happened|happening|latest|version|release)\b",
                text,
            )
        )

    return False


_SELF_RESTART_PATTERN = re.compile(
    r"^(?:(?:please|can you|could you|would you)\s+)*"
    r"(?:"
    r"(?:restart|reboot|reload)\s+(?:echo|yourself|the assistant|the app|the application)"
    r"|(?:(?:hey|hi|hello)\s+)?echo\s+(?:(?:please|can you|could you)\s+)?(?:restart|reboot|reload)"
    r")"
    r"(?:\s+(?:please|now|right now))?$"
)


def _is_self_restart_command(prompt_clean: str) -> bool:
    """Match direct self-restart commands in either word order without false positives."""
    normalized = " ".join(str(prompt_clean or "").lower().split())
    return bool(normalized and _SELF_RESTART_PATTERN.fullmatch(normalized))


_CONCEPTUAL_EXPLANATION_PATTERN = re.compile(
    r"^(?:(?:please|can you|could you|would you)\s+)*"
    r"(?:"
    r"explain\b"
    r"|define\b"
    r"|compare\b"
    r"|difference(?:s)?\s+between\b"
    r"|tell\s+me\s+about\s+(?!my\b)"
    r"|how\s+(?:does|do)\s+(?!my\b).+"
    r"|what\s+(?:is|are)\s+an?\s+"
    r"|what\s+(?:is|are)\s+(?!my\b)(?:bluetooth|wi-?fi|wireless|ram|memory|cpu|gpu|battery|brightness|volume|storage|drives?|ssd|hdd|hardware|specs?)\b"
    r"(?!.*\b(?:status|level|percent(?:age)?|connected|usage|left|remaining|on\s+or\s+off|on\s+or\s+not)\b)"
    r")"
)


def _is_conceptual_explanation_query(prompt_clean: str) -> bool:
    """Detect conceptual/general-knowledge questions so OS/hardware shortcuts do not hijack them."""
    normalized = " ".join(str(prompt_clean or "").lower().split())
    return bool(normalized and _CONCEPTUAL_EXPLANATION_PATTERN.match(normalized))


_DEICTIC_SCREEN_OBJECT_RE = re.compile(
    r"\bthis\s+(?:mail|e-?mail|message|msg|page|site|website|link|url|error|bug|traceback|exception|"
    r"code|screen|tab|post|tweet|chat|dm|text|doc|pdf|alert|warning|popup|notification|offer|job)\b",
    re.IGNORECASE,
)
_DEICTIC_SCREEN_PREDICATE_RE = re.compile(
    r"\b(?:"
    r"is\s+this\s+(?:legit|real|fake|scam|a\s+scam|spam|phishing|safe|malicious|true)"
    r"|what\s+(?:do\s+i\s+do|should\s+i\s+do)\s+with\s+this"
    r"|(?:explain|summarize|check|verify|review|translate|fix|analyse|analyze)\s+this"
    r")\b",
    re.IGNORECASE,
)
_READONLY_LOOKUP_RE = re.compile(
    r"^(?:"
    r"how\s+(?:many|much)\b"
    r"|what(?:'s|s|\s+is|\s+are)\s+(?:on\s+(?:my|the)\s+(?:screen|taskbar)|in\s+(?:my\s+)?(?:clipboard|taskbar)|my\s+(?:battery|brightness|volume|ram|cpu|storage|specs?|ip|hostname|path|wifi|bluetooth))"
    r"|(?:list|show|what|which)\s+(?:all\s+|currently\s+open\s+)?(?:(?:chrome|edge|brave|firefox|browser)\s+tabs|apps?\s+(?:on|in)\s+(?:my\s+|the\s+)?taskbar|windows?\s+(?:are\s+)?open)\b"
    r"|is\s+(?:my\s+)?(?:wi-?fi|bluetooth|battery\s+saver|night\s+light|dark\s+mode|it)\s+(?:on|off|muted|charging|connected)"
    r"|which\s+(?:of\s+)?(?:those|these|them)\b"
    r")",
    re.IGNORECASE,
)


def needs_active_screen_context(text: str) -> bool:
    """Return True when the user asks about something currently visible on screen ('this mail', 'is this legit?', etc.)."""
    raw = " ".join(str(text or "").strip().split())
    if not raw or "=== ATTACHMENTS ===" in raw or raw.startswith("[Replying to "):
        return False
    low = raw.lower()
    low_cmd = re.sub(r"^(?:(?:co-?)?pilot\s*[:,-]\s*)", "", low).strip()
    if re.match(
        r"^(?:scroll|go\s+(?:down|up|back|forward)|move\s+(?:down|up)|page\s+(?:down|up)|"
        r"refresh|reload|click|type|open|delete|remove|close|save|remember|reply\s+to)\b",
        low_cmd,
    ):
        return False
    if _DEICTIC_SCREEN_OBJECT_RE.search(low) or _DEICTIC_SCREEN_PREDICATE_RE.search(low):
        return True
    low_clean = re.sub(r"[^\w\s]", "", low).strip()
    if re.fullmatch(r"(?:so\s+)?(?:what(?:'s|s|\s+is)\s+this|what\s+does\s+this\s+mean)", low_clean):
        return True
    return False


def is_pure_question_not_action(text: str) -> bool:
    """Return True for explanatory, capability, or advice questions that MUST NOT run mutating OS/Pilot actions."""
    raw = " ".join(str(text or "").strip().split())
    if not raw or "=== ATTACHMENTS ===" in raw:
        return False
    low = raw.lower()
    low_clean = re.sub(r"[^\w\s]", "", low).strip()
    if not low_clean:
        return False

    # Never suppress genuine read-only lookups or deictic/wingman Q&A
    if _READONLY_LOOKUP_RE.match(low_clean):
        return False
    if needs_active_screen_context(raw):
        return False

    if _is_conceptual_explanation_query(low_clean):
        return True

    # Explanatory / consequence / advice / 'how do I' questions
    if re.match(
        r"^(?:why|should\s+i|would\s+(?:it|that|this)|what\s+(?:happens|would\s+happen)\s+if|"
        r"is\s+it\s+safe\s+to|could\s+i|how\s+do\s+i|how\s+can\s+i|how\s+would\s+i|how\s+to)\b",
        low_clean,
    ):
        return True

    # Capability questions ("can you scroll in chrome?", "does echo support dark mode?")
    if re.match(r"^(?:does\s+(?:echo|windows|it)|do\s+you|are\s+you\s+able\s+to|can\s+echo)\b", low_clean):
        return True

    if (
        raw.endswith("?")
        and re.match(
            r"^can\s+(?:you|u)\s+(?:scroll|click|type|kill|close|mute|unmute|dim|brighten|restart|reboot|shut\s*down|lock|sleep|open|delete)\b",
            low_clean,
        )
        and "for me" not in low_clean
        and "right now" not in low_clean
    ):
        return True

    return False


def _is_echo_self_resource_query(prompt_clean: str) -> bool:
    """Detect questions about Echo's own RAM/CPU/memory/model usage rather than overall laptop specs."""
    normalized = " ".join(str(prompt_clean or "").lower().split())
    if not normalized:
        return False
    return bool(
        re.search(
            r"\b(?:how\s+much\s+(?:ram|memory|cpu|processor|resources?).*(?:\bu\b|\byou\b|\byour\b|\becho\b)|"
            r"(?:your|echo'?s?)\s+(?:ram|memory|cpu|processor|resource)\b|"
            r"(?:ram|memory|cpu|processor).*\b(?:do\s+(?:you|u)|you|u|echo)\s+use\b|"
            r"how\s+much.*\b(?:you|u|echo)\b.*\b(?:ram|memory|cpu|processor)\b)",
            normalized,
        )
    )


def _extract_create_folder_target(prompt: str) -> Optional[str]:
    """Parse natural-language folder-creation requests across user folders and local drives."""
    raw = str(prompt or "").strip().strip(".!?")
    if not raw:
        return None
    match = re.search(
        r"\b(?:create|make)\s+(?:a\s+)?(?:new\s+)?folder\s+"
        r"(?:(?:called|named)\s+)?[\"']?([\w .-]+?)[\"']?\s+"
        r"(?:on|in|inside|under)\s+(?:my\s+|the\s+)?(.+?)\s*$",
        raw,
        re.IGNORECASE,
    )
    if not match:
        direct_match = re.search(
            r"\b(?:create|make)\s+(?:a\s+)?(?:new\s+)?folder\s+(?:at|in)\s+[\"']?([a-zA-Z]:[\\/].+?)[\"']?\s*$",
            raw,
            re.IGNORECASE,
        )
        if not direct_match:
            return None
        candidate = direct_match.group(1).strip().strip('"').strip("'")
        if not candidate or ".." in re.split(r"[\\/]", candidate):
            return None
        return candidate

    folder_name = match.group(1).strip().strip('"').strip("'").rstrip(".")
    location = match.group(2).strip().strip('"').strip("'").rstrip(".")
    if (
        not folder_name
        or folder_name in (".", "..")
        or re.search(r'[\\/:*?"<>|]', folder_name)
    ):
        return None

    loc_lower = " ".join(location.lower().split())
    drive_only = re.fullmatch(r"(?:([a-z])(?:\s*:|\s+drive|\s*:\s*drive)|drive\s+([a-z]))", loc_lower)
    if drive_only:
        letter = (drive_only.group(1) or drive_only.group(2)).upper()
        return f"{letter}:\\{folder_name}"

    known_map = {
        "desktop": "Desktop",
        "downloads": "Downloads",
        "download": "Downloads",
        "documents": "Documents",
        "document": "Documents",
        "pictures": "Pictures",
        "videos": "Videos",
        "music": "Music",
        "home": "Home",
        "home folder": "Home",
    }
    if loc_lower in known_map:
        return f"{known_map[loc_lower]}\\{folder_name}"

    drive_sub = re.match(r"^(?:([a-z])\s+drive|([a-z]):)[\\/](.+)$", location, re.IGNORECASE)
    if drive_sub:
        letter = (drive_sub.group(1) or drive_sub.group(2)).upper()
        sub = drive_sub.group(3).strip().replace("/", "\\").strip("\\")
        if sub and ".." not in re.split(r"[\\/]", sub):
            return f"{letter}:\\{sub}\\{folder_name}"

    # Fallback: preserve subdirectory suffix cleanly when location starts with a known alias
    for alias, canonical in known_map.items():
        if loc_lower.startswith(alias + "\\") or loc_lower.startswith(alias + "/"):
            sub = location[len(alias) + 1:].replace("/", "\\").strip("\\")
            if sub and ".." not in re.split(r"[\\/]", sub):
                return f"{canonical}\\{sub}\\{folder_name}"
    return None


_SAFE_MATH_BINOPS = {
    ast.Add: operator.add,
    ast.Sub: operator.sub,
    ast.Mult: operator.mul,
    ast.Div: operator.truediv,
    ast.FloorDiv: operator.floordiv,
    ast.Mod: operator.mod,
    ast.Pow: operator.pow,
}
_SAFE_MATH_UNARYOPS = {
    ast.UAdd: operator.pos,
    ast.USub: operator.neg,
}


def _eval_math_ast(node):
    if isinstance(node, ast.Expression):
        return _eval_math_ast(node.body)
    if isinstance(node, ast.Constant) and isinstance(node.value, (int, float)) and not isinstance(node.value, bool):
        return node.value
    if isinstance(node, ast.UnaryOp) and type(node.op) in _SAFE_MATH_UNARYOPS:
        return _SAFE_MATH_UNARYOPS[type(node.op)](_eval_math_ast(node.operand))
    if isinstance(node, ast.BinOp) and type(node.op) in _SAFE_MATH_BINOPS:
        left = _eval_math_ast(node.left)
        right = _eval_math_ast(node.right)
        if isinstance(node.op, (ast.Div, ast.FloorDiv, ast.Mod)) and right == 0:
            raise ZeroDivisionError("division by zero")
        if isinstance(node.op, ast.Pow) and (abs(right) > 1000 or abs(left) > 1_000_000):
            raise ValueError("exponent out of bounds")
        return _SAFE_MATH_BINOPS[type(node.op)](left, right)
    raise ValueError("unsupported math expression")


def _evaluate_math_prompt(prompt: str) -> Optional[str]:
    """Safely evaluate raw or natural-language arithmetic expressions via AST."""
    if not prompt or not isinstance(prompt, str):
        return None
    text = " ".join(prompt.strip().split())
    prefix_match = re.match(
        r"^(?:(?:please|can you|could you)\s+)?(?:what is|what's|whats|calculate|compute|evaluate|solve|how much is)\s+(.+)$",
        text,
        re.IGNORECASE,
    )
    expr = prefix_match.group(1) if prefix_match else text
    expr = expr.strip().rstrip("?!.").strip()
    expr = expr.replace("×", "*").replace("÷", "/").replace("−", "-")
    expr = re.sub(r"\bmultiplied\s+by\b", "*", expr, flags=re.IGNORECASE)
    expr = re.sub(r"\bdivided\s+by\b", "/", expr, flags=re.IGNORECASE)
    expr = re.sub(r"\btimes\b", "*", expr, flags=re.IGNORECASE)
    expr = re.sub(r"\bplus\b", "+", expr, flags=re.IGNORECASE)
    expr = re.sub(r"\bminus\b", "-", expr, flags=re.IGNORECASE)
    # Require either an explicit operator on a raw/question expression and avoid
    # treating plain single numbers or dates like "2026-12-02" as arithmetic.
    if not re.fullmatch(r"[\d\s+\-*/%().]+", expr):
        return None
    if re.search(r"\b\d{4}-\d{1,2}-\d{1,2}\b", expr):
        return None
    if not any(op in expr for op in ("+", "-", "*", "/", "%")) and not prefix_match:
        return None
    if not any(ch.isdigit() for ch in expr):
        return None
    try:
        value = _eval_math_ast(ast.parse(expr, mode="eval"))
    except Exception:
        return None
    if isinstance(value, float) and value.is_integer():
        return str(int(value))
    return str(value)


_POPOUT_TARGET_RE = re.compile(
    r"\b(?:in|into)\s+(?:a\s+)?(?:new|separate)\s+(?:chat\s*box|box|window)\b",
    re.IGNORECASE,
)


def parse_popout_box_request(prompt: str) -> tuple:
    """Detect whether the user wants output shown in a separate TempChatWindow.

    Returns ``(is_popout, inner_query)`` with the pop-out suffix stripped cleanly.
    """
    raw = " ".join(str(prompt or "").strip().split())
    if not raw:
        return False, ""
    if not _POPOUT_TARGET_RE.search(raw):
        return False, raw
    lowered = raw.lower()
    # Ignore general coding/CSS questions like "how do i put a div in a new box in css?"
    if re.match(r"^(?:how\s+(?:do|can)\s+i|why\s+does|explain\s+how\s+to|write\s+(?:html|css|code))\b", lowered):
        if "chatbox" not in lowered and "chat box" not in lowered:
            return False, raw

    inner = _POPOUT_TARGET_RE.sub("", raw)
    inner = re.sub(r"\s+", " ", inner).strip(" ,.-!?")
    return True, inner


def parse_casual_box_request(prompt: str) -> int:
    """Detect casual blank Temp box creation requests across flexible word orders and common typos."""
    raw = " ".join(str(prompt or "").lower().strip().rstrip(".!?").split())
    if not raw:
        return 0
    raw = re.sub(
        r"^(?:(?:hey|hi|hello)\s+)?(?:echo\s+)?(?:please\s+|can you\s+|could you\s+|would you\s+)+",
        "",
        raw,
    ).strip()
    tokens = raw.split()
    if not tokens or len(tokens) > 8:
        return 0

    blocked = {
        "chrome", "browser", "url", "website", "google", "youtube", "firefox", "edge",
        "settings", "explorer", "folder", "folders", "file", "files", "drive", "drives",
        "in", "into", "from", "of", "about", "for", "with", "close", "list",
    }
    if any(tok in blocked for tok in tokens):
        return 0

    verbs = {"create", "open", "make", "launch", "spawn", "start", "add", "give", "show"}
    fillers = {"me", "us", "up", "a", "an", "another", "one"}
    modifiers = {"new", "extra", "separate", "blank", "empty", "temp", "temporary", "echo", "chat"}
    counts = {
        "one": 1, "two": 2, "three": 3, "four": 4, "five": 5, "six": 6,
        "1": 1, "2": 2, "3": 3, "4": 4, "5": 5, "6": 6,
    }
    strict_nouns = {
        "box", "boxes", "boox", "booxes", "boxx", "boxxes",
        "chatbox", "chatboxes", "chatboox", "chatbooxes", "chatboxx", "chatboxxes",
    }
    qualified_nouns = {"tab", "tabs", "window", "windows"}
    allowed = verbs | fillers | modifiers | set(counts.keys()) | strict_nouns | qualified_nouns

    if not all(tok in allowed for tok in tokens):
        return 0

    has_strict = any(tok in strict_nouns for tok in tokens)
    has_qualified = any(tok in qualified_nouns for tok in tokens)
    if not (has_strict or has_qualified):
        return 0

    has_verb = any(tok in verbs for tok in tokens)
    has_new_or_temp = any(tok in {"new", "another", "temp", "temporary", "echo"} for tok in tokens)
    if not (has_verb or has_new_or_temp):
        return 0

    if has_qualified and not has_strict:
        has_qualifier = any(tok in {"temp", "temporary", "echo", "chat"} for tok in tokens)
        if not has_qualifier and not (
            has_verb and "new" in tokens and any(t in {"tab", "tabs"} for t in tokens)
        ):
            return 0

    # Treat "one" as count 1 cleanly; digits/words 2..6 override count
    count = 1
    for tok in tokens:
        if tok in counts:
            count = counts[tok]
            if count > 1:
                break
    return max(1, min(6, count))


def parse_temp_box_leader_command(prompt: str) -> Optional[dict]:
    """Parse Main Echo leader commands for listing or closing TempChatWindows safely (Chrome & disk safe)."""
    raw = " ".join(str(prompt or "").lower().strip().rstrip(".!?").split())
    if not raw:
        return None
    if any(b in raw for b in ("chrome", "edge", "firefox", "browser")):
        return None
    # Never hijack real disk file/folder delete requests (e.g., "delete folder unused_notes", "delete report.pdf")
    if re.search(r"\b(?:folder|folders|directory|directories|file|files|pdf|txt|docx?|xlsx?|csv|zip)\b", raw) or "\\" in raw or "/" in raw:
        return None

    echo_box_noun_pat = (
        r"(?:"
        r"echo\s*chat\s*box(?:e?s|x(?:e?s)?)?"
        r"|echo\s*chats?"
        r"|echo\s*box(?:e?s|x(?:e?s)?)?"
        r"|temp\s*box(?:e?s|x(?:e?s)?)?"
        r"|chat\s*box(?:e?s|x(?:e?s)?)?"
        r"|chat\s*boox(?:e?s)?"
        r"|box(?:e?s|x(?:e?s)?)?"
        r"|boox(?:e?s)?"
        r")"
    )
    tab_noun_pat = r"(?:tabs?)"

    if re.fullmatch(
        rf"(?:list|show|what(?:'s|s|\s+are)?)\s+(?:all\s+|currently\s+)?(?:open\s+)?(?:temp(?:orary)?\s+|extra\s+|echo\s+)?{echo_box_noun_pat}(?:\s+(?:are\s+)?open)?",
        raw,
    ) or raw in {"what boxes are open", "which boxes are open"}:
        return {"action": "list"}

    if re.fullmatch(
        rf"(?:list|show|what(?:'s|s|\s+are)?)\s+(?:all\s+|currently\s+)?(?:open\s+)?(?:temp(?:orary)?\s+|extra\s+)?{tab_noun_pat}(?:\s+(?:are\s+)?open)?",
        raw,
    ) or raw == "what tabs are open":
        return {"action": "list", "requires_open_boxes": True}

    # Hard-lock ANY removal verb + Echo box/chatbox/echochat noun with ZERO confirmation
    close_verb = r"(?:please\s+)?(?:close|remove|delete|clear|dismiss|kill|shut)"
    if re.search(rf"^{close_verb}\b.*\b{echo_box_noun_pat}\b", raw):
        if re.search(r"\b(?:unused|empty|blank|idle)\b", raw):
            return {"action": "close_unused"}
        if re.search(r"\b(?:all|every)\b", raw):
            return {"action": "close_all"}
        m_num = re.search(rf"\b(?:box|chatbox|boox|echochat|tab)\s+#?(\d+)\b", raw) or re.search(rf"\b(\d+)\s+{echo_box_noun_pat}\b", raw)
        if m_num:
            num = int(m_num.group(1))
            if re.search(rf"\b\d+\s+(?:boxes|boxs|booxes|booxs|boxxes|chatboxes|chatboxs|echochats)\b", raw):
                return {"action": "close_many", "count": num}
            return {"action": "close_one", "box_number": num}
        tail_box_pat = r"(?:echo\s*chats?|chat\s*box(?:e?s|x(?:e?s)?)?|chat\s*boox(?:e?s)?|box(?:e?s|x(?:e?s)?)?|boox(?:e?s)?)"
        m_named = re.fullmatch(
            rf"{close_verb}\s+(?:the\s+|my\s+)?(.+?)\s+{tail_box_pat}",
            raw,
        )
        if m_named:
            q = m_named.group(1).strip()
            if q.endswith((" temporary", " temp")) and not q.endswith(("user temp", "windows temp")):
                q = re.sub(r"\s+(?:temporary|temp)$", "", q).strip()
            if not q or q in {
                "this", "that", "the", "a", "an", "extra", "last", "latest",
                "newest", "temp", "temporary", "echo", "other", "chat",
            }:
                return {"action": "close_one", "selector": "last"}
            return {"action": "close_one", "query": q}
        return {"action": "close_one", "selector": "last"}

    # Non-box "tabs" leader commands (never matched if chrome/browser present; controller checks active boxes > 0)
    if re.fullmatch(
        rf"{close_verb}\s+(?:all\s+|every\s+)(?:the\s+|open\s+)?(?:extra\s+|temp(?:orary)?\s+)?{tab_noun_pat}",
        raw,
    ):
        return {"action": "close_all", "requires_open_boxes": True}

    m_tab_num = re.fullmatch(
        rf"{close_verb}\s+(?:the\s+)?(?:temp(?:orary)?\s+)?tab\s+#?(\d+)",
        raw,
    )
    if m_tab_num:
        return {"action": "close_one", "box_number": int(m_tab_num.group(1)), "requires_open_boxes": True}

    return None


def parse_memory_viewer_command(prompt: str) -> Optional[str]:
    """Detect direct UI commands to open or close Echo's Memory Viewer without hijacking memory Q&A."""
    raw = " ".join(str(prompt or "").lower().strip().rstrip(".!?").split())
    if not raw:
        return None
    raw = re.sub(r"^(?:(?:hey|hi|hello)\s+)?(?:echo\s+)?(?:please\s+|can you\s+|could you\s+)+", "", raw).strip()

    if re.fullmatch(
        r"(?:open|show|launch|view|edit|manage|inspect)\s+(?:my\s+|echo(?:'s|s)?\s+)?(?:memor(?:y|ies)|saved\s+memor(?:y|ies)|memory\s+(?:viewer|editor|manager|panel|window))|"
        r"memory\s+(?:viewer|editor)",
        raw,
    ):
        return "open"

    if re.fullmatch(
        r"(?:close|hide|dismiss|exit)\s+(?:the\s+)?(?:my\s+)?(?:memor(?:y|ies)\s+(?:viewer|editor|manager|panel|window)|memory)",
        raw,
    ):
        return "close"

    return None


_CHROME_SITE_URLS = {
    "google": "https://www.google.com",
    "github": "https://github.com",
    "youtube": "https://www.youtube.com",
    "reddit": "https://www.reddit.com",
    "gmail": "https://mail.google.com",
    "chatgpt": "https://chatgpt.com",
    "wikipedia": "https://www.wikipedia.org",
    "stackoverflow": "https://stackoverflow.com",
    "stack overflow": "https://stackoverflow.com",
    "linkedin": "https://www.linkedin.com",
    "twitter": "https://x.com",
    "x": "https://x.com",
    "claude": "https://claude.ai",
    "gemini": "https://gemini.google.com",
    "amazon": "https://www.amazon.com",
}


def _normalize_chrome_target_url(target: str) -> Optional[str]:
    raw = str(target or "").strip().strip('"\'`<>').rstrip(".!?")
    raw = re.sub(r"^(?:the\s+|a\s+|an\s+|website\s+|site\s+|page\s+|url\s+)+", "", raw, flags=re.I).strip()
    if not raw:
        return None
    low = raw.lower()
    if low in _CHROME_SITE_URLS:
        return _CHROME_SITE_URLS[low]
    if re.match(r"^[a-zA-Z][a-zA-Z0-9+.-]*:", raw):
        return raw
    if "." in raw and " " not in raw:
        return f"https://{raw}"
    return None


_BROWSER_NAMES_PAT = r"(?:chrome|edge|brave|firefox|opera|vivaldi|browser)"


def _browser_filter_args(browser_word: Optional[str]) -> dict:
    b = str(browser_word or "").strip().lower()
    if b in {"edge", "brave", "firefox", "opera", "vivaldi"}:
        return {"browser_filter": b}
    return {}


def parse_chrome_intent(prompt: str) -> Optional[dict]:
    """Parse explicit browser tab/page intents across all browsers while keeping Echo box commands isolated."""
    raw_text = str(prompt or "").strip()
    if not raw_text or "=== ATTACHMENTS ===" in raw_text:
        return None
    if parse_casual_box_request(raw_text) > 0:
        return None
    leader_cmd = parse_temp_box_leader_command(raw_text)
    if leader_cmd is not None and not leader_cmd.get("requires_open_boxes"):
        return None
    if parse_memory_viewer_command(raw_text) is not None:
        return None
    if re.search(r"\band\s+(?:type|search|click)\b", raw_text, re.I):
        return None

    cleaned = " ".join(raw_text.rstrip(".!?").split())
    low = cleaned.lower()
    low_clean = re.sub(r"[^\w\s]", "", low).strip()
    if _is_conceptual_explanation_query(low_clean):
        return None

    low_norm = re.sub(r"^(?:(?:hey|hi|hello)\s+)?(?:echo\s+)?(?:please\s+|can you\s+|could you\s+)+", "", low).strip()
    cleaned_norm = re.sub(r"^(?:(?:hey|hi|hello)\s+)?(?:echo\s+)?(?:please\s+|can you\s+|could you\s+)+", "", cleaned, flags=re.I).strip()

    # 1. List tabs across all browsers or a specific browser
    m_list = (
        re.fullmatch(
            rf"(?:list|show|what(?:'s|s|\s+are)?|tell\s+me)\s+(?:all\s+|currently\s+|currently\s+open\s+)?(?:the\s+)?(?:open\s+)?({_BROWSER_NAMES_PAT})\s+tabs(?:\s+are\s+open)?",
            low_norm,
        )
        or re.fullmatch(
            rf"(?:what|which)\s+(?:all\s+)?tabs\s+are\s+open(?:\s+in\s+(?:the\s+)?({_BROWSER_NAMES_PAT}))?",
            low_norm,
        )
        or re.fullmatch(
            rf"(?:list|show)\s+(?:all\s+)?(?:open\s+)?tabs(?:\s+in\s+(?:the\s+)?({_BROWSER_NAMES_PAT}))?",
            low_norm,
        )
    )
    if m_list:
        b = m_list.group(1) if m_list.lastindex else None
        return {"action": "chrome_list_tabs", "args": _browser_filter_args(b)}

    # 1b. Browser account / profile / Gmail account queries ("which gmail", "say which gmail too", etc.)
    if (
        re.fullmatch(
            rf"(?:say\s+)?which\s+(?:gmail|google\s+account|email|account|profile|{_BROWSER_NAMES_PAT}\s+account|{_BROWSER_NAMES_PAT}\s+profile)"
            rf"(?:\s+is\s+(?:open|active|signed\s+in|each\s+tab\s+in)|\s+too)?",
            low_norm,
        )
        or re.fullmatch(
            rf"(?:what|which)\s+(?:{_BROWSER_NAMES_PAT}\s+)?(?:profile|account|gmail)\s+(?:is\s+(?:this|open|active|signed\s+in)|(?:is|are)\s+each\s+tab\s+in|am\s+i\s+(?:using|on))",
            low_norm,
        )
        or re.fullmatch(
            rf"(?:show|list|tell\s+me)\s+(?:the\s+|my\s+)?(?:open\s+)?(?:{_BROWSER_NAMES_PAT}\s+)?(?:accounts|profiles)",
            low_norm,
        )
    ):
        bm = re.search(rf"\b({_BROWSER_NAMES_PAT})\b", low_norm)
        b_word = bm.group(1) if bm else None
        return {"action": "chrome_list_tabs", "args": _browser_filter_args(b_word)}

    # 2. Active browser page metadata (title + URL + account only)
    m_state = (
        re.fullmatch(
            rf"(?:what|which)\s+(?:page|website|webpage|site|url|(?:{_BROWSER_NAMES_PAT}\s+)?tab)\s+(?:am\s+i\s+on|is\s+open|is\s+active)(?:\s+in\s+(?:the\s+)?({_BROWSER_NAMES_PAT}))?",
            low_norm,
        )
        or re.fullmatch(
            rf"(?:what(?:'s|s|\s+is)|show|tell\s+me)\s+(?:the\s+|my\s+)?(?:current|active)\s+(?:({_BROWSER_NAMES_PAT})\s+)?(?:tab|page|website|webpage|url)",
            low_norm,
        )
    )
    if m_state:
        b = None
        for g in (m_state.groups() or ()):
            if g and g.lower() in {"chrome", "edge", "brave", "firefox", "opera", "vivaldi", "browser"}:
                b = g
        # Catch prefix like "what edge tab is open"
        if not b:
            bm = re.search(rf"\b({_BROWSER_NAMES_PAT})\b", low_norm)
            if bm:
                b = bm.group(1)
        args = {"include_content": False}
        args.update(_browser_filter_args(b))
        return {"action": "chrome_get_active_page", "args": args}

    # 3. Switch browser tab (before open_tab so "go to <site> tab in browser" doesn't open a new tab)
    m_switch = (
        re.fullmatch(rf"(?:switch|go|focus|activate)\s+(?:to\s+)?(?:the\s+)?({_BROWSER_NAMES_PAT})\s+tab\s+(.+)", cleaned_norm, re.I)
        or re.fullmatch(rf"switch\s+({_BROWSER_NAMES_PAT})\s+tab\s+to\s+(.+)", cleaned_norm, re.I)
        or re.fullmatch(rf"(?:switch|go)\s+to\s+(?:the\s+)?(.+?)\s+({_BROWSER_NAMES_PAT})\s+tab", cleaned_norm, re.I)
        or re.fullmatch(rf"(?:switch\s+to|go\s+to|focus|activate|open)\s+(?:the\s+)?(.+?)\s+tab\s+in\s+(?:the\s+)?({_BROWSER_NAMES_PAT})", cleaned_norm, re.I)
        or re.fullmatch(r"(?:switch\s+to|go\s+to|focus|activate)\s+(?:the\s+)?(.+?)\s+tab", cleaned_norm, re.I)
    )
    if m_switch:
        groups = [g for g in m_switch.groups() if g is not None]
        b = None
        q = ""
        if len(groups) == 2:
            if groups[0].lower() in {"chrome", "edge", "brave", "firefox", "opera", "vivaldi", "browser"}:
                b, q = groups[0], groups[1]
            else:
                q, b = groups[0], groups[1]
        elif len(groups) == 1:
            q = groups[0]
        q = q.strip().strip('"\'`')
        args = {}
        m_id = re.fullmatch(r"(?:id\s*|#)(\d+)", q, re.I)
        if m_id:
            args["tab_id"] = int(m_id.group(1))
        else:
            args["query"] = q
        args.update(_browser_filter_args(b))
        return {"action": "chrome_switch_tab", "args": args}

    # 4. Close single browser tab (never matches generic box commands)
    m_close_cur = re.fullmatch(
        rf"close\s+(?:the\s+)?(?:current|active|this)\s+(?:({_BROWSER_NAMES_PAT})\s+tab|tab\s+in\s+(?:the\s+)?({_BROWSER_NAMES_PAT}))|close\s+({_BROWSER_NAMES_PAT})\s+tab",
        low_norm,
    )
    if m_close_cur:
        b = next((g for g in m_close_cur.groups() if g), None)
        return {"action": "chrome_close_tab", "args": _browser_filter_args(b)}

    m_close = (
        re.fullmatch(rf"close\s+(?:the\s+)?({_BROWSER_NAMES_PAT})\s+tab\s+(?:for\s+|matching\s+)?(.+)", cleaned_norm, re.I)
        or re.fullmatch(rf"close\s+(?:the\s+)?(.+?)\s+({_BROWSER_NAMES_PAT})\s+tab", cleaned_norm, re.I)
        or re.fullmatch(rf"close\s+(?:the\s+)?(.+?)\s+tab\s+in\s+(?:the\s+)?({_BROWSER_NAMES_PAT})", cleaned_norm, re.I)
    )
    if m_close:
        g1, g2 = m_close.group(1).strip(), m_close.group(2).strip()
        if g1.lower() in {"chrome", "edge", "brave", "firefox", "opera", "vivaldi", "browser"}:
            b, q = g1, g2
        else:
            q, b = g1, g2
        q = q.strip('"\'`')
        args = {}
        m_id = re.fullmatch(r"(?:id\s*|#)(\d+)", q, re.I)
        if m_id:
            args["tab_id"] = int(m_id.group(1))
        else:
            args["query"] = q
        args.update(_browser_filter_args(b))
        return {"action": "chrome_close_tab", "args": args}

    # 5. Open URL/site in browser tab (normalize casual 'yt' -> 'youtube')
    target_cleaned = re.sub(r"\byt\b", "youtube", cleaned_norm, flags=re.I)
    m_open = (
        re.fullmatch(rf"(?:open|visit|launch|load|go\s+to)\s+(?:a\s+new\s+{_BROWSER_NAMES_PAT}\s+tab\s+(?:for|to|at|with)?\s*)?(.+?)\s+in\s+(?:a\s+new\s+)?({_BROWSER_NAMES_PAT})(?:\s+tab)?", target_cleaned, re.I)
        or re.fullmatch(rf"open\s+(?:a\s+)?(?:new\s+)?({_BROWSER_NAMES_PAT})\s+tab\s+(?:for|to|at|with\s+)?(.+)", target_cleaned, re.I)
    )
    if m_open:
        g1, g2 = m_open.group(1).strip(), m_open.group(2).strip()
        if g1.lower() in {"chrome", "edge", "brave", "firefox", "opera", "vivaldi", "browser"}:
            b, target = g1, g2
        else:
            target, b = g1, g2
        if not re.search(r"\btab\s*$", target, re.I):
            normalized_url = _normalize_chrome_target_url(target)
            if normalized_url:
                args = {"url": normalized_url}
                args.update(_browser_filter_args(b))
                return {"action": "chrome_open_tab", "args": args}

    return None


def parse_chrome_page_qa_intent(prompt: str) -> bool:
    """Return True when the user asks Echo to read, explain, or summarize the active browser page."""
    raw_text = str(prompt or "").strip()
    if not raw_text or "=== ATTACHMENTS ===" in raw_text:
        return False
    if parse_casual_box_request(raw_text) > 0 or parse_temp_box_leader_command(raw_text) is not None:
        return False
    low = " ".join(raw_text.lower().rstrip(".!?").split())
    if any(tok in low for tok in ("attached", "attachment", ".pdf", ".docx", ".txt", "word doc", "this file", "that file")):
        return False
    low = re.sub(r"^(?:(?:hey|hi|hello)\s+)?(?:echo\s+)?(?:please\s+|can you\s+|could you\s+)+", "", low).strip()
    return bool(
        re.match(
            rf"^(?:summarize|explain|read|review|describe)\s+(?:the\s+|this\s+|my\s+)?(?:active\s+|current\s+)?(?:{_BROWSER_NAMES_PAT}\s+(?:tab|page)|(?:web)?page|website|site)(?:\b|$)",
            low,
        )
        or re.match(
            rf"^(?:what(?:'s|s|\s+is)\s+(?:written\s+)?on\s+(?:this|the)\s+(?:{_BROWSER_NAMES_PAT}\s+)?(?:page|tab|website)|"
            rf"what\s+does\s+(?:this|the)\s+(?:{_BROWSER_NAMES_PAT}\s+)?(?:page|tab|website)\s+say|"
            rf"what\s+is\s+(?:this|the)\s+(?:{_BROWSER_NAMES_PAT}\s+)?(?:page|tab|website)\s+about)\b",
            low,
        )
    )


_EXISTING_RESULT_FOLLOWUP_RE = re.compile(
    r"\b(?:"
    r"(?:which|what|any|how\s+many|only|filter|sort|show|list|pick|find)\s+(?:ones?\s+)?(?:of|from|in)\s+(?:those|them|these|that\s+list|the\s+list|the\s+results?|above)"
    r"|from\s+(?:that|the)\s+(?:list|results?|scan)"
    r"|(?:those|these|them)\s+(?:movies|films|videos|songs|files|apps|programs|folders|pdfs|items)\b"
    r"|which\s+(?:ones?|items?)\s+(?:are|were|have|had|above|under|from|in)\b"
    r"|which\s+(?:of\s+(?:those|these|them)\s+)?(?:startup\s+apps|apps|movies|films|videos|songs|pdfs|files)\s+(?:are|were|have|had|from|by)\b"
    r"|only\s+(?:the\s+)?(?:\d{4}|[a-z]+)\s+(?:movies|films|videos|songs|files|pdfs|apps)\s+(?:from|in)\b"
    r"|how\s+many\s+(?:of\s+)?(?:those|them|these)\b"
    r"|(?:above|over|under|below|larger\s+than|bigger\s+than|smaller\s+than)\s+\d+(?:\.\d+)?\s*(?:gb|mb|kb)\b"
    r")\b",
    re.IGNORECASE,
)


def _is_existing_result_filter_followup(prompt: str) -> bool:
    """Detect analytical/filter follow-ups over previously listed items so disk/registry scans do not re-run."""
    text = " ".join(str(prompt or "").lower().strip().split())
    if not text:
        return False
    # Explicit rescan/refresh phrases or new target scans must still execute normally.
    if re.search(
        r"\b(?:scan\s+again|re-?scan|refresh|deep(?:er)?\s+scan|thorough\s+scan|check\s+all\s+drives|search\s+all\s+drives)\b",
        text,
    ):
        return False
    if re.search(r"\b[a-z]\s*(?::|drive)\b", text):
        return False
    return bool(_EXISTING_RESULT_FOLLOWUP_RE.search(text))


def parse_file_category_query(prompt: str) -> Optional[dict]:
    """Detect conversational file-category count/listing queries without hijacking deletes or conceptual questions."""
    raw = " ".join(str(prompt or "").strip().rstrip(".!?").split())
    if not raw or "=== ATTACHMENTS ===" in raw:
        return None
    if _is_existing_result_filter_followup(raw):
        return None
    low = raw.lower()
    low_clean = re.sub(r"\blappy?\b", "laptop", re.sub(r"[^\w\s]", "", low)).strip()
    if _is_conceptual_explanation_query(low_clean):
        return None
    if re.search(r"\b(?:delete|remove|erase|rename|move|copy|create|make)\b", low_clean):
        return None
    # Do not hijack folder-open commands ("open downloads folder") or movie streaming/web searches
    if re.search(r"\b(?:watch|stream|download|trailer|imdb|netflix|prime|youtube|online)\b", low_clean):
        return None

    cat_pat = (
        r"(screen\s+recordings?|movies?|films?|videos?|music|songs?|audio|photos?|images?|pictures?|screenshots?|"
        r"pdfs?(?:\s+files?)?|documents?|docs|installers?|setups?)"
    )
    has_cue = bool(
        re.search(r"\b(?:how\s+many|do\s+i\s+have|have\s+i\s+got|are\s+there\s+any|find|search|rescan|re\s*scan|scan|refresh|deep\s+scan|deeper\s+scan|show|list|check|count)\b", low_clean)
    )
    if not has_cue:
        return None
    m_cat = re.search(rf"\b{cat_pat}\b", low_clean)
    if not m_cat:
        return None
    # For generic "how many X do i have", ensure local laptop/drive/my/show/find ownership cues exist for non-PC-specific words
    ownership_or_scope = bool(
        re.search(r"\b(?:lap(?:top)?|pc|computer|all\s+drives|drive|desktop|downloads|documents|pictures|videos|music|my|i\s+have|find\s+all|list\s+my|show\s+my|deep(?:er)?\s+scan|again|rescan|re\s*scan|refresh|on\s+[a-z]|in\s+[a-z])\b", low_clean)
    )
    if not ownership_or_scope:
        return None

    cat_raw = m_cat.group(1).replace(" files", "").replace(" file", "").strip()
    scope = "all"
    m_scope = re.search(
        r"\b(?:on|in|from)\s+(?:my\s+)?([a-z]\s+drive|[a-z]:|desktop|downloads|documents|pictures|videos|music)\b",
        low,
    )
    if m_scope:
        scope_tok = m_scope.group(1).strip().lower()
        drv_m = re.fullmatch(r"([a-z])(?:\s+drive|:)", scope_tok)
        scope = f"{drv_m.group(1).upper()}:" if drv_m else scope_tok.title()

    is_deep = bool(re.search(r"\b(?:deep\s+scan|deeper\s+scan|thorough\s+scan|search\s+all\s+drives)\b", low_clean))
    args = {"category": cat_raw, "scope": scope}
    if is_deep:
        args["deep"] = True
    return args


def _extract_drive_analysis_target(prompt_clean: str, raw_prompt: str = "") -> Optional[str]:
    """Detect read-only drive/junk storage analysis queries without hijacking single deletes or capacity-only checks."""
    clean = " ".join(str(prompt_clean or "").lower().split())
    raw = " ".join(str(raw_prompt or prompt_clean or "").lower().split())
    if not clean:
        return None

    # Do not hijack explicit single file/folder delete commands (e.g. "delete EchoTest folder on Desktop")
    if re.match(r"^(?:please\s+)?delete\s+(?:the\s+|my\s+)?(?!.*(?:useless|junk|unnecessary|bloat|cleanup|clean\s*up))", raw):
        if not re.search(r"\b(?:c|d|e|f)\s*(?::|drive)\b", raw):
            return None

    has_target = bool(
        re.search(r"\b(?:[a-z]\s+drive|my\s+drive|hard\s+drive|disk|storage)\b", clean)
        or re.search(r"\b[a-z]:", raw)
        or re.search(r"\b(?:analy[sz]e|scan|inspect|audit|clean\s*up)\s+(?:my\s+)?[a-z]\b", clean)
    )
    if not has_target:
        return None

    has_analysis_cue = bool(
        re.search(
            r"\b(?:analy[sz]e|scan|inspect|audit|useless|junk|need\s+to\s+delete|what\b.{0,40}\bdelete|"
            r"filling\s+up|taking\b.{0,20}\bspace|free\s+up|clean\s*up|bloat|reclaim)\b",
            clean,
        )
    )
    if not has_analysis_cue:
        return None

    drive_match = (
        re.search(r"\b([a-z])\s*:", raw, re.IGNORECASE)
        or re.search(r"\b([a-z])\s+drive\b", clean, re.IGNORECASE)
        or re.search(r"\b(?:analy[sz]e|scan|inspect|audit|clean\s*up)\s+(?:my\s+)?([a-z])\b", clean, re.IGNORECASE)
    )
    return drive_match.group(1).upper() if drive_match else "C"


def _extract_delete_target(prompt: str) -> Optional[str]:
    """Parse explicit or natural-language deletion targets while preserving exact paths."""
    delete_match = re.fullmatch(r"\s*(?:please\s+)?delete\s+(.+?)\s*[.!]?\s*", str(prompt or ""), re.I)
    if not delete_match:
        return None
    target = delete_match.group(1).strip().strip('"').strip("'")
    if not target or target.lower() in {"it", "that", "this", "the file", "the folder"}:
        return None
    if target in (".", ".."):
        return None

    # Natural-language user-folder phrases like "the EchoTest folder on my Desktop"
    # or "folder EchoTest in Downloads".
    known_roots = {
        "desktop": "Desktop",
        "downloads": "Downloads",
        "documents": "Documents",
        "pictures": "Pictures",
        "videos": "Videos",
    }
    nl_loc = re.fullmatch(
        r"(?:the\s+)?(?:(?:folder|directory|file)\s+)?(.+?)\s*(?:\s+(?:folder|directory|file))?\s+(?:on|in|from)\s+(?:my\s+|the\s+)?(desktop|downloads|documents|pictures|videos)(?:\s+(?:folder|directory))?",
        target,
        re.I,
    )
    if nl_loc:
        item = re.sub(r"^(?:the|my)\s+", "", nl_loc.group(1).strip().strip('"'), flags=re.I)
        item = re.sub(r"\s+(?:folder|directory|file)$", "", item, flags=re.I).strip()
        root = known_roots[nl_loc.group(2).lower()]
        if item and item not in (".", "..") and not re.search(r'[\\/:*?"<>|]', item):
            return f"{root}\\{item}"

    # Explicit drive/relative paths stay exact
    if re.search(r"[\\/:]", target):
        return target

    # Strip leading "the folder" / trailing "folder" only for single bare items
    bare = re.sub(r"^(?:the\s+)?(?:folder|directory)\s+", "", target, flags=re.I).strip()
    bare = re.sub(r"\s+(?:folder|directory)$", "", bare, flags=re.I).strip()
    if bare.lower().startswith("the "):
        bare = bare[4:].strip()
    if bare and bare not in (".", "..") and not re.search(r'[\\/:*?"<>|]', bare):
        return "Desktop\\" + bare
    return target


_LOCAL_ONLY_PROVIDERS = frozenset({"ollama", "local_qwen", "phi4_mini"})
_ATTACHMENT_MARKER_RE = re.compile(r"^\s*\[Attachment:\s+.+\]", re.MULTILINE)

_HARDWARE_OR_OS_POSSESSIVE_RE = re.compile(
    r"\bmy\s+(?:(?:current|actual|remaining|total|available|free|live|laptop|computer|pc|desktop|system)\s+){0,2}"
    r"(?:laptop|computer|pc|desktop|system|battery|volume|audio|sound|brightness|"
    r"bluetooth|wi-?fi|network|cpu|processor|gpu|npu|ram|memory|disk|drive|storage|"
    r"screen|windows|files?|folders?|downloads|documents|pictures|videos|microphone|camera|specs?)\b",
    re.IGNORECASE,
)
_EXPLICIT_PERSONAL_RECALL_RE = re.compile(
    r"\b(?:what\s+do\s+you\s+know\s+about\s+me|tell\s+me\s+(?:what|everything)\s+you\s+know\s+about\s+me|"
    r"who\s+am\s+i|what(?:'s|\s+is|\s+are)\s+my\s+name|do\s+you\s+(?:remember|recall)\s+(?:me|my)|"
    r"what\s+did\s+i\s+(?:tell|say\s+to)\s+you|remind\s+me\s+(?:what|about)\s+(?:my|i)\b|"
    r"based\s+on\s+(?:me|my\s+(?:profile|memory|goals?|projects?|preferences?|background|history))|"
    r"personalized\s+for\s+me)\b",
    re.IGNORECASE,
)
_PERSONAL_DOMAIN_RE = re.compile(
    r"\bmy\s+(?:favou?rite|goals?|projects?|college|university|school|degree|major|"
    r"schedule|routine|habits?|job|career|work|budget|skills?|hobb(?:y|ies)|background|"
    r"preferences?|notes?|resume|echo|life|health|family|birthday|age|city|home|"
    r"primary\s+language|tech\s+stack|interests?)\b",
    re.IGNORECASE,
)
_SELF_STATE_QUESTION_RE = re.compile(
    r"^(?:what(?:'s|\s+is|\s+are)\s+my\s+[a-z0-9 _-]{2,40}|"
    r"what\s+(?:language|tool|app|stack|project|role|job|hobby)\s+(?:do|did)\s+i\s+(?:use|prefer|like|pick|choose|work\s+on|build)|"
    r"which\s+(?:language|tool|app|framework)\s+(?:is\s+my\s+favou?rite|do\s+i\s+prefer))\b",
    re.IGNORECASE,
)


def is_personal_or_private_query(prompt: str, profile_memory=None) -> bool:
    """
    Detect queries asking about the user, their saved memories, preferences, identity,
    private life, personal projects/goals, or personalized advice so they stay strictly local.
    """
    raw_lower = " ".join(str(prompt or "").lower().split())
    if (
        raw_lower.startswith("extract the current conversation state based on these new exchanges")
        or raw_lower.startswith("summarize the following conversation session")
    ):
        return False

    text = " ".join(_extract_user_message_block(prompt).lower().split())
    if not text:
        return False

    if "=== echo personal" in raw_lower and "local-only" in raw_lower:
        return True

    # Exclude deterministic hardware/OS state queries ("what is my battery/volume/wifi/cpu/ram")
    if _HARDWARE_OR_OS_POSSESSIVE_RE.search(text) and not _EXPLICIT_PERSONAL_RECALL_RE.search(text) and not _PERSONAL_DOMAIN_RE.search(text):
        return False

    # Exclude explicit live web lookup queries unless explicitly asking about stored personal profile/memory
    if requires_internet(text) and not _EXPLICIT_PERSONAL_RECALL_RE.search(text) and not _PERSONAL_DOMAIN_RE.search(text):
        return False

    if _EXPLICIT_PERSONAL_RECALL_RE.search(text) or _PERSONAL_DOMAIN_RE.search(text) or _SELF_STATE_QUESTION_RE.search(text):
        return True

    # Check references against keys/terms actually present in ProfileMemory / memory_summary
    if profile_memory is not None and re.search(r"\b(?:i|me|my|mine)\b", text):
        query_words = {
            tok for tok in re.findall(r"[a-z0-9]{3,}", text)
            if tok not in {"what", "are", "was", "were", "the", "for", "and", "you", "your", "have", "about", "tell", "know", "did", "does"}
        }
        if query_words:
            try:
                prefs = profile_memory.preferences() or []
            except Exception:
                prefs = []
            for item in prefs:
                if not isinstance(item, dict):
                    continue
                key_tokens = {
                    tok for tok in re.findall(r"[a-z0-9]{3,}", str(item.get("key") or "").lower())
                    if tok not in {"user", "fact"}
                }
                if key_tokens & query_words:
                    return True
            try:
                load_fn = getattr(profile_memory, "load", None)
                pdata = load_fn() if callable(load_fn) else {}
                if isinstance(pdata, dict):
                    for k in pdata.keys():
                        if k in ("_meta", "preferences"):
                            continue
                        k_tokens = set(re.findall(r"[a-z0-9]{3,}", str(k).lower()))
                        if k_tokens & query_words:
                            return True
            except Exception:
                pass

    return False


def _contains_private_attachments(prompt: str) -> bool:
    """Detect ChatComposer attachment blocks or markers that must remain local-only."""
    if not prompt or not isinstance(prompt, str):
        return False
    return "=== ATTACHMENTS ===" in prompt or bool(_ATTACHMENT_MARKER_RE.search(prompt))


def _log_timing(line: str):
    try:
        timestamp = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
        safe_line = _redact_api_keys(str(line or ""))
        with open(AI_TIMING_LOG_FILE, "a") as f:
            f.write(f"[{timestamp}] {safe_line}\n")
    except Exception:
        pass


def _provider_error_summary(name: str, error: Exception) -> str:
    """Return useful, credential-free provider diagnostics for router logs."""
    error_type = type(error).__name__
    detail = str(error)
    category = "provider exception"

    if name in ("ollama", "phi4_mini"):
        lowered_type = error_type.lower()
        lowered_detail = detail.lower()
        status_code = getattr(error, "status_code", None)
        if "timeout" in lowered_type or "timed out" in lowered_detail or "timeout" in lowered_detail:
            category = "generation timeout"
        elif "connection refused" in lowered_detail:
            category = "connection refused"
        elif error_type in ("ConnectError", "ConnectionError", "OSError"):
            category = "Ollama unreachable"
        elif status_code == 404 or "model" in lowered_detail and "not found" in lowered_detail:
            category = "model unavailable"
        elif status_code is not None or "status code" in lowered_detail or "http error" in lowered_detail:
            category = "HTTP error"
        elif error_type in ("JSONDecodeError", "DecodeError"):
            category = "malformed response"

    return f"{category} ({error_type}): {detail}"


def _has_internet(timeout: float = 1.5) -> bool:
    try:
        socket.create_connection(("1.1.1.1", 443), timeout=timeout).close()
        return True
    except OSError:
        return False


def has_action_intent(prompt: str) -> bool:
    """Detects if the user is explicitly requesting a computer action (open, close, create, etc.)."""
    prompt = prompt.lower().strip()

    # Common action verbs that require tools
    action_verbs = [
        "open", "launch", "start", "close", "kill", "create", "make",
        "write", "run", "search", "find", "read", "delete", "remove",
        "send", "click", "type", "move", "copy", "paste", "rename", "execute",
        "save", "list", "add", "change", "edit"
    ]

    # 1. Imperative mood: starts with an action verb (e.g. "Open Chrome", "Find the file")
    first_word = prompt.split()[0] if prompt.split() else ""
    if first_word in action_verbs:
        return True

    # 2. Polite imperative (e.g. "Can you open Chrome?", "Please open Chrome")
    if prompt.startswith("can you ") or prompt.startswith("could you ") or prompt.startswith("please ") or prompt.startswith("could we "):
        for verb in action_verbs:
            if f" {verb} " in f" {prompt} ":
                return True

    # 3. Explicit task phrasing
    task_phrases = ["fix the bug", "set up", "configure", "install", "download", "remind me"]
    if any(phrase in prompt for phrase in task_phrases):
        return True

    # Prevent false positives like "I'm using Google Drive"
    if prompt.startswith("i'm using ") or prompt.startswith("we're using "):
        return False

    return False

def is_multi_step(prompt: str) -> bool:
    """Lightweight deterministic check if a prompt contains multiple sequential actions or complex tasks."""
    prompt = prompt.lower()

    if not has_action_intent(prompt):
        return False

    # Explicit sequential markers
    sequential_markers = [" and then ", " next ", " finally ", " after that ", " step 1 ", " first ", " second "]
    if any(marker in prompt for marker in sequential_markers):
        return True

    action_words = [
        "create", "open", "write", "run", "search", "find", "read", "delete", "send",
        "click", "type", "move", "copy", "paste", "rename", "execute", "launch", "close",
        "add", "change", "edit"
    ]
    found_actions = sum(1 for w in action_words if w in prompt.split())
    if found_actions >= 2 and (" and " in prompt or "," in prompt):
        return True

    return False


class AIRouter:

    def __init__(self, tool_executor):
        self.ollama = OllamaModel()
        self.gemini = GeminiModel()
        self.groq = GroqModel()
        self.cerebras = CerebrasModel()
        self.local_qwen = LocalLLMProvider()

        self.providers = {
            "gemini": self.gemini,
            "groq": self.groq,
            "cerebras": self.cerebras,
            "local_qwen": self.local_qwen,
        }

        # Add Ollama only if it's online
        if not self.ollama.is_offline:
            self.providers["ollama"] = self.ollama

        self.phi4_mini = OllamaModel(model="phi4-mini")
        if not self.phi4_mini.is_offline:
            self.phi4_mini.CAPABILITIES = self.phi4_mini.CAPABILITIES.copy()
            self.phi4_mini.CAPABILITIES["tools"] = False  # Phi-4-mini is unreliable for tools
            self.providers["phi4_mini"] = self.phi4_mini
        self.local_ollama_available = bool(
            getattr(self.ollama, "available_models", ())
            or getattr(self.phi4_mini, "available_models", ())
        )
        if str(getattr(self.ollama, "model", "")).lower().startswith("phi4-mini"):
            self.ollama.CAPABILITIES = self.ollama.CAPABILITIES.copy()
            self.ollama.CAPABILITIES["tools"] = False

        self.health = ProviderHealthManager()
        for name, provider in self.providers.items():
            self.health.register_provider(name, provider.CAPABILITIES)

        # Optional: check if API keys are set. We can mock this for now or check imported keys.
        from config.settings import GROQ_API_KEY, CEREBRAS_API_KEY, GEMINI_API_KEY, FORCE_LOCAL_MODE
        if not GROQ_API_KEY:
            self.health.get_health("groq").state = HealthState.UNAVAILABLE
        if not CEREBRAS_API_KEY:
            self.health.get_health("cerebras").state = HealthState.UNAVAILABLE
        if not GEMINI_API_KEY:
            self.health.get_health("gemini").state = HealthState.UNAVAILABLE

        self.tool_executor = tool_executor
        self.orchestrator = None # Injected by Brain
        self.memory = None       # Injected by Brain

        self.on_status = None
        self.on_progress = None
        self.override_provider = None
        self.force_local_mode = FORCE_LOCAL_MODE
        self.last_used_provider = None
        self.last_used_status = None
        self.consecutive_failures = 0
        # Connectivity is sampled off the request/UI thread. Unknown is treated
        # optimistically until the first sample completes; local routes never
        # depend on this state.
        self.online_provider_available = None
        self._network_probe_done = threading.Event()

        self._network_thread = threading.Thread(target=self._network_monitor_loop, daemon=True)
        self._network_thread.start()
        self._recovery_thread = threading.Thread(target=self._recovery_loop, daemon=True)
        self._recovery_thread.start()

    def _network_monitor_loop(self):
        probe_done = getattr(self, "_network_probe_done", None)
        while True:
            try:
                self._sample_network_availability()
            except Exception as exc:
                # A failed probe leaves the last known state intact; it never
                # interrupts local inference or kills the monitor thread.
                print(f"[Router] Network availability sample failed: {type(exc).__name__}")
            finally:
                if probe_done is not None:
                    probe_done.set()
            time.sleep(3.0)

    def _has_configured_cloud_providers(self) -> bool:
        providers = getattr(self, "providers", None) or {}
        for name, provider in providers.items():
            if name not in _CLOUD_PROVIDER_SET or provider is None:
                continue
            has_creds = (
                (hasattr(provider, "client") and getattr(provider, "client", None) is not None)
                or bool(getattr(provider, "api_key", None))
                or (not hasattr(provider, "client") and not hasattr(provider, "api_key"))
            )
            if has_creds:
                return True
        return False

    def _ensure_network_sampled(self, wait_timeout: float = 0.4):
        """Ensure initial connectivity state is resolved before the first turn routes."""
        if "online_provider_available" not in getattr(self, "__dict__", {}):
            return None
        current = getattr(self, "online_provider_available", None)
        if current is not None or getattr(self, "force_local_mode", False):
            return current
        if not self._has_configured_cloud_providers():
            return None
        probe_done = getattr(self, "_network_probe_done", None)
        if probe_done is not None and not probe_done.is_set():
            probe_done.wait(timeout=wait_timeout)
        if getattr(self, "online_provider_available", None) is None:
            try:
                return self._sample_network_availability()
            except Exception:
                return getattr(self, "online_provider_available", None)
        return getattr(self, "online_provider_available", None)

    def _sample_network_availability(self):
        previous = self.online_provider_available
        current = _has_internet()
        self.online_provider_available = current
        if current and previous is not True:
            self._recover_online_providers()
        if previous is not None and current != previous:
            try:
                from brain.presence.event_bus import PresenceEventBus, PresenceEvent
                from brain.presence.proactive_policy import EventType
                PresenceEventBus().emit(PresenceEvent(
                    type=EventType.NETWORK_CHANGED.value,
                    source="connectivity_monitor",
                    priority=2,
                    data={
                        "online": bool(current),
                        "previous_online": bool(previous),
                        "internet_task_active": self._has_active_internet_task(),
                    },
                    deduplication_key=f"network:{'online' if current else 'offline'}",
                    deduplication_seconds=60,
                    expires_at=time.time() + 3600,
                ))
            except Exception:
                pass
        return self.online_provider_available

    def _has_active_internet_task(self):
        """Inspect current task descriptions only; use the cached network sample."""
        orchestrator = getattr(self, "orchestrator", None)
        active_runs = getattr(orchestrator, "active_runs", {}) or {}
        try:
            for run in tuple(active_runs.values()):
                if getattr(run, "is_terminal", lambda: False)():
                    continue
                if requires_internet(getattr(run, "original_task", "")):
                    return True
        except Exception:
            return False
        return False

    def availability_state(self):
        """Expose coarse provider reachability without credentials or secrets."""
        return {
            "local_ollama": "LOCAL_OLLAMA_AVAILABLE" if self.local_ollama_available else "LOCAL_OLLAMA_UNAVAILABLE",
            "online_provider": (
                "ONLINE_PROVIDER_UNKNOWN" if self.online_provider_available is None else
                "ONLINE_PROVIDER_AVAILABLE" if self.online_provider_available else
                "ONLINE_PROVIDER_UNAVAILABLE"
            ),
        }

    def _recover_online_providers(self) -> list:
        """Clear transient offline cooldowns on configured cloud providers when internet returns."""
        recovered = []
        providers = getattr(self, "providers", None) or {}
        health_mgr = getattr(self, "health", None)
        if not providers or not health_mgr:
            return recovered
        for name, provider in providers.items():
            if name not in _CLOUD_PROVIDER_SET or provider is None:
                continue
            has_client = hasattr(provider, "client") and getattr(provider, "client", None) is not None
            has_key = bool(getattr(provider, "api_key", None))
            if not (has_client or has_key):
                continue
            health = health_mgr.get_health(name)
            if not health or health.state == HealthState.HEALTHY:
                continue
            if health.state in (HealthState.UNAVAILABLE, HealthState.DEGRADED, HealthState.OFFLINE, HealthState.UNKNOWN):
                health.state = HealthState.HEALTHY
                health.cooldown_until = 0.0
                health.consecutive_failures = 0
                recovered.append(name)
        return recovered

    def _recovery_loop(self):
        while True:
            time.sleep(10)
            for name, provider in self.providers.items():
                health = self.health.get_health(name)
                if not health or health.state == HealthState.HEALTHY:
                    continue

                is_configured_cloud = (
                    name in _CLOUD_PROVIDER_SET
                    and (
                        (hasattr(provider, "client") and getattr(provider, "client", None) is not None)
                        or bool(getattr(provider, "api_key", None))
                    )
                )
                # Check if cooldown has expired or configured cloud provider is ready again
                should_probe = (
                    (health.cooldown_until > 0 and time.time() >= health.cooldown_until)
                    or (
                        self.online_provider_available is True
                        and is_configured_cloud
                        and health.state in (HealthState.UNAVAILABLE, HealthState.DEGRADED, HealthState.OFFLINE)
                    )
                )
                if should_probe:
                    try:
                        # Attempt lightweight ping
                        if provider.is_healthy():
                            health.state = HealthState.HEALTHY
                            health.cooldown_until = 0.0
                            health.consecutive_failures = 0
                            print(f"[Router] Background Recovery: {name.upper()} is healthy again!")
                        else:
                            # Still failing, extend cooldown using adaptive logic via record_failure
                            print(f"[Router] Background Recovery: {name.upper()} ping failed, extending cooldown.")
                            self.health.record_failure(name, "background_ping", Exception("Ping failed"))
                    except Exception as e:
                        print(f"[Router] Background Recovery: {name.upper()} ping error: {e}")
                        self.health.record_failure(name, "background_ping", e)

    def is_failing(self) -> bool:
        # Local providers can answer with no internet. Do not make connectivity
        # a hard gate for thinking; individual routes handle provider fallback.
        return not any(
            not getattr(provider, "is_offline", False)
            for name, provider in self.providers.items()
            if name in ("ollama", "phi4_mini", "local_qwen")
        )

    def _get_local_context_summary(self) -> str:
        if hasattr(self, 'conversation_state'):
            state = self.conversation_state.get_context()
            task = state.get("current_task")
            topic = state.get("current_topic")
            issues = state.get("unresolved_issues", [])
            decisions = state.get("recent_decisions", [])

            parts = []
            if task or topic:
                desc = task if task else topic
                parts.append(f"We were working on {desc}")

            if decisions:
                decs = [d.replace("Fixed: ", "") for d in decisions if d]
                if decs:
                    parts.append(f"mainly focusing on {' and '.join(decs[:2])}")

            if issues:
                parts.append(f"specifically looking at the {' and '.join(issues[:2])} issue")

            if parts:
                return ", ".join(parts) + "."

        return "I don't have enough recent context to determine that."

    def _get_failure_message(self, prompt: str = "") -> str:
        prompt_clean = "".join(c for c in prompt.lower() if c.isalnum() or c.isspace()).strip()

        # 1. Conversational acknowledgments
        if prompt_clean in ["ok", "okay", "got it", "alright", "cool", "understood", "fine"]:
            return "👍"

        # 2. Return greetings
        if prompt_clean in ["im back", "back", "hello again", "i returned", "im here", "hello", "hi", "are you back", "are you working"]:
            return "Welcome back 😄 (Cloud providers are still unavailable though 🔌)"

        # 3. Explanations for why it's failing
        if "why" in prompt_clean and ("answer" in prompt_clean or "fail" in prompt_clean or "work" in prompt_clean):
            return "Because my AI providers aren't responding right now. I'm still here though."

        if "what happened" in prompt_clean or "what is wrong" in prompt_clean:
            return "The cloud providers are timing out right now. I can still handle local tasks while they recover."

        if prompt_clean in ["what were we doing", "what was i doing", "where were we", "continue", "remind me what we were doing"]:
            return self._get_local_context_summary()

        # Look at the end of the prompt for the actual user message
        if prompt:
            prompt_lower = prompt.lower()
            if "why" in prompt_lower.split()[-10:]:
                if self.force_local_mode:
                    return "Because the local models failed to respond or timed out, and cloud fallback is disabled in Local Mode."
                return "Because my connection to the AI provider failed. All backup servers also timed out."

        if self.force_local_mode:
            return "Local inference engines are unavailable. (Cloud fallback is disabled in Local Mode)"

        failures = [
            "I'm sorry, but all my AI providers are currently unavailable. Please check your internet connection or try again later.",
            "I couldn't reach any of my language models (Groq, Gemini, or Ollama).",
            "Network timeout. All AI providers failed to respond."
        ]
        import random
        return random.choice(failures)

    def _local_model_failure(self) -> str:
        return "Local models are unavailable right now. Please check that Ollama is running and a local model is installed."

    def _attachment_local_failure(self) -> str:
        return (
            "Your attached files are kept strictly local-only for privacy and were not sent to any cloud AI provider, "
            "but no local AI model responded right now. Please check that Ollama or the local Qwen model is running."
        )

    @staticmethod
    def _enforce_local_chain(chain: list, local_only: bool) -> list:
        if not local_only:
            return chain
        return [(name, provider) for name, provider in chain if name in _LOCAL_ONLY_PROVIDERS]

    def _notify(self, text: str, run_id: str = None):
        on_status = getattr(self, "on_status", None)
        if on_status:
            try:
                on_status(text)
            except Exception:
                pass

        # Emit to Presence Event Bus
        try:
            from brain.presence.event_bus import PresenceEventBus, PresenceEvent
            bus = PresenceEventBus()
            bus.emit(PresenceEvent(
                type="status_thinking",
                source="router",
                priority=3,  # Low — just status text
                data={"text": text, "provider": text},
            ))
        except Exception:
            pass

    @staticmethod
    def _route_label(name: str, provider) -> str:
        raw_model = str(getattr(provider, "model", "") or "")
        model = raw_model.lower()
        if name in _CLOUD_PROVIDER_SET:
            return f"Online • {name.capitalize()}"
        if name == "phi4_mini" or model.startswith("phi4-mini"):
            return "Local • Phi-4-mini"
        if name == "local_qwen" or "qwen" in model:
            return "Local • Qwen"
        if name == "ollama":
            local_model_name = raw_model.split(":", 1)[0].replace("-", " ").replace("_", " ").title()
            return f"Local • {local_model_name or 'Local model'}"
        return f"Online • {name.capitalize()}"

    def _used_route_label(self, name: str, provider, *, personal: bool = False) -> str:
        label = self._route_label(name, provider)
        if personal and label.startswith("Local • "):
            label = "Local • Personal • " + label[len("Local • "):]
        if getattr(self, "online_provider_available", None) is False and label.startswith("Local •"):
            return f"Offline • {label}"
        return label

    def _notify_event(self, event_data: dict):
        if self.on_progress:
            try:
                self.on_progress(event_data)
            except Exception:
                pass

        # Emit to Presence Event Bus
        try:
            from brain.presence.event_bus import PresenceEventBus, PresenceEvent
            bus = PresenceEventBus()

            task_event = event_data.get("event", "")
            if task_event in ("task_completed", "task_failed", "task_cancelled"):
                priority = 1  # High — completion events
            else:
                priority = 2  # Normal — progress updates

            bus.emit(PresenceEvent(
                type="task_progress",
                source="orchestrator",
                priority=priority,
                data=event_data,
                coalesce_key=f"task_progress_{event_data.get('run_id', '')}" if priority == 2 else "",
            ))
        except Exception:
            pass

    def _classify(self, task: str, prompt: str, has_tools: bool) -> str:
        if has_tools:
            return "TOOL_USE"

        routing_prompt = prompt
        user_message = re.search(
            r"===\s*USER MESSAGE\s*===\s*(.*?)(?=\n===\s*[A-Z][A-Z _-]*\s*===|\Z)",
            prompt,
            re.IGNORECASE | re.DOTALL,
        )
        if user_message:
            routing_prompt = user_message.group(1)
        if is_fast_conversation(routing_prompt):
            return "FAST_RESPONSE"
        prompt_text = routing_prompt.lower().strip()
        compact_prompt = " ".join(prompt_text.strip(" .,!?").split())
        strong_request_markers = (
            "complex", "step by step", "multi-step", "trade-off", "tradeoff",
            "compare", "analyze", "analyse", "reason through", "plan the",
            "design a plan", "evaluate options",
        )
        if any(marker in prompt_text for marker in strong_request_markers):
            return "REASONING"
        greeting = compact_prompt in {
            "hi", "hello", "hey", "hello echo", "hey echo", "hi echo",
            "good morning", "good afternoon", "good evening", "how are you",
            "how are you echo", "what's up", "whats up",
        }
        short_math = (
            len(prompt_text.split()) <= 24
            and ("how many" in prompt_text or "if i have" in prompt_text)
            and any(character.isdigit() for character in prompt_text)
        )
        structured_json = "json" in prompt_text and len(prompt_text.split()) <= 40
        if greeting or short_math or structured_json:
            return "FAST_RESPONSE"

        task = task.lower()

        if "code" in task or "coding" in task:
            return "CODING"

        if "reason" in task or "plan" in task or "complex" in task:
            return "REASONING"

        fact_match = re.match(
            r"^(?:what is|what's|define)\s+(?:a |an |the )?[\w-]+",
            compact_prompt,
        )
        is_personal_recall = bool(re.match(r"^(?:what is|what's|whats)\s+my\b", compact_prompt))
        time_sensitive_terms = ("latest", "current", "recent", "today", "news", "weather", "stock", "price")
        if (
            fact_match
            and not is_personal_recall
            and len(prompt_text.split()) <= 12
            and not any(term in prompt_text for term in time_sensitive_terms)
        ):
            return "LOCAL_FACT"

        cloud_tasks = {"vision", "image", "ocr", "web", "search"}
        if any(t in task for t in cloud_tasks):
            return "RESEARCH"

        if "fast" in task:
            return "FAST_RESPONSE"

        return "SIMPLE_CHAT"

    def _reference_followup(self, prompt: str) -> bool:
        text = " ".join(prompt.lower().strip().rstrip(".!?").split())
        ordinal = r"(?:first|second|third|fourth|fifth|largest|last|[1-9](?:st|nd|rd|th)?)"
        return bool(re.fullmatch(
            rf"(?:say those names|show those again|how many(?: are there| were there)?|"
            rf"(?:show(?:\s+me)?|repeat|display|open)\s+(?:that|the)\s+list(?:\s+(?:of|for)\s+[a-z](?:\s+drive|:))?(?:\s+again)?|"
            rf"(?:list|show)\s+(?:those|them|their\s+names)|(?:what(?:'s|s|\s+are)|tell\s+me)\s+their\s+names|where\s+are\s+they|"
            rf"(?:show(?:\s+me)?|repeat|display)\s+(?:the\s+)?[a-z](?:\s+drive|:)\s+list(?:\s+again)?|"
            rf"i\s+meant\s+(?:the\s+)?[a-z](?:\s+drive|:)|"
            rf"what(?:'s|s|\s+was)\s+(?:in\s+)?(?:that|the)\s+list|"
            rf"run that again|show me the full output|"
            rf"(?:what|which) (?:[\w.-]+ )?process (?:was|is) using (?:it|that|the port)|"
            rf"what was the size|how big is it|what about the {ordinal} one|"
            rf"(?:the )?{ordinal} one|"
            rf"(?:activate|switch to|open) (?:it|that tab|the first tab|the second tab)|"
            rf"(?:terminate|kill|stop) (?:it|that|that process|the first process|the second process)|"
            rf"open (?:it|that|this|the first|the second|the third|the last|the largest|the {ordinal} one|that file|that folder|this folder|that path|the path|this path|that path in (?:file )?explorer|(?:it|that|this) in (?:file )?explorer|the first (?:file|pdf)|the second (?:file|pdf)|the largest one)|"
            rf"show (?:me )?(?:that folder|this folder|those files|(?:the )?{ordinal} one|(?:the )?first(?: \d+| two| three| four| five| six| seven| eight| nine| ten)?)|"
            rf"go there|open the path|delete it|delete that|move it(?: to (?:desktop|downloads|documents))?|"
            rf"copy (?:it|that one|this file)(?: to (?:desktop|downloads|documents))?|"
            rf"move (?:it|this file)(?: to (?:desktop|downloads|documents))?|"
            rf"rename (?:it|this file)(?: to .+)?)", text
        ))

    def _resolve_simplify_followup(self, prompt: str):
        """Instant Local • Tools formatter when simplifying/shortening an immediate list tool output."""
        text = " ".join(str(prompt or "").lower().strip().rstrip(".!?").split())
        if not text:
            return None
        simplify_match = re.fullmatch(
            r"(?:say\s+(?:it\s+|that\s+|those\s+)?simply|simply|simplify(?:\s+(?:it|that|this|those))?|"
            r"shorter|make\s+(?:it|that|this)\s+shorter|short\s+list|"
            r"just\s+(?:the\s+)?names?|only\s+names?|list\s+names\s+only|names\s+only|"
            r"briefly|be\s+brief|tldr|tl\s*dr)",
            text,
        )
        if not simplify_match:
            return None

        mem = getattr(self, "memory", None)
        conv = getattr(mem, "conversation", None) if mem else None
        if not conv:
            return None
        latest = conv.latest_tool_result(list_result=None)
        if not latest or not isinstance(latest.get("result"), dict):
            return None

        # Only intercept when the IMMEDIATELY PRECEDING turn was this tool result (not buried under chat turns)
        try:
            history = conv.load()
            if history and isinstance(history[-1], dict):
                last_ex = history[-1]
                lat_ex = latest.get("exchange") or {}
                same_turn = (
                    last_ex.get("time") == lat_ex.get("time")
                    and last_ex.get("user") == lat_ex.get("user")
                )
                if not same_turn:
                    return None
        except Exception:
            pass

        snapshot = latest["result"]
        if not snapshot.get("success", True):
            return None
        op = str(snapshot.get("operation") or "")
        eligible_ops = {
            "scan_user_files_by_category",
            "chrome_list_tabs",
            "list_tabs",
            "get_startup_apps",
            "list_startup_programs",
            "analyze_drive_storage",
            "browse_folder",
            "search_files_anywhere",
        }
        if op not in eligible_ops:
            return None

        entities = snapshot.get("entities") or []
        names_only = bool(re.search(r"\bnames?\b", text))

        def _fmt_bytes(num) -> str:
            if num is None:
                return ""
            val = float(num)
            for unit in ("B", "KB", "MB", "GB", "TB"):
                if val < 1024 or unit == "TB":
                    return f"{val:.1f} {unit}"
                val /= 1024
            return ""

        if op in {"get_startup_apps", "list_startup_programs"}:
            if not entities:
                return "No startup apps listed.", [op]
            lines = [f"{i}. {e.get('name', '')}" for i, e in enumerate(entities[:25], 1)]
            return "\n".join(lines), [op]

        if op in {"chrome_list_tabs", "list_tabs"}:
            if not entities:
                return "No browser tabs listed.", [op]
            lines = []
            for i, e in enumerate(entities[:25], 1):
                meta = e.get("metadata") or {}
                browser = str(meta.get("browser") or "Browser").strip()
                acct = str(meta.get("account") or "").strip()
                tag = f"[{browser} • {acct}]" if acct else f"[{browser}]"
                lines.append(f"{i}. {tag} {e.get('name', '')}")
            return "\n".join(lines), [op]

        if op == "analyze_drive_storage":
            if not entities:
                structured = snapshot.get("structured_data") or {}
                return str(structured.get("summary") or snapshot.get("result") or "No items."), [op]
            lines = []
            for i, e in enumerate(entities[:20], 1):
                meta = e.get("metadata") or {}
                sz = meta.get("size_bytes")
                sz_str = f" ({_fmt_bytes(sz)})" if sz is not None else ""
                lines.append(f"{i}. {e.get('name', '')}{sz_str}")
            return "\n".join(lines), [op]

        # File lists (scan_user_files_by_category, browse_folder, search_files_anywhere)
        if not entities:
            return "No files listed.", [op]
        lines = []
        for i, e in enumerate(entities[:25], 1):
            meta = e.get("metadata") or {}
            sz = meta.get("size_bytes")
            if sz is None and meta.get("size_mb") is not None:
                sz = float(meta["size_mb"]) * 1024 * 1024
            sz_str = f" ({_fmt_bytes(sz)})" if (sz is not None and not names_only) else ""
            lines.append(f"{i}. {e.get('name', '')}{sz_str}")
        return "\n".join(lines), [op]

    def _resolve_result_reference(self, prompt: str):
        """Resolve a short follow-up against a compact, unexpired tool result."""
        if not self._reference_followup(prompt):
            return None
        mem = getattr(self, "memory", None)
        if not mem or not getattr(mem, "conversation", None):
            return "The previous result is no longer available. Please repeat the search or listing.", []

        text = " ".join(prompt.lower().strip().split())

        # Drive-specific list recall ("show that list of c drive", "i meant c drive", "show c drive list")
        drive_ref = re.search(
            r"(?:\b(?:of|for)\s+|i\s+meant\s+(?:the\s+)?|(?:show(?:\s+me)?|repeat|display)\s+(?:the\s+)?)([a-z])(?:\s+drive|:)\b",
            text,
        )
        if drive_ref and (
            "list" in text
            or text.startswith("i meant")
            or re.search(r"\b[a-z](?:\s+drive|:)\s+list\b", text)
        ):
            target_drive = drive_ref.group(1).upper()
            find_fn = getattr(mem.conversation, "find_tool_result", None)
            matched = find_fn(operation="analyze_drive_storage", drive=target_drive) if callable(find_fn) else None
            if matched and isinstance(matched.get("result"), dict):
                snap = matched["result"]
                structured = snap.get("structured_data")
                if isinstance(structured, dict) and structured.get("summary"):
                    return str(structured["summary"]), []
                if snap.get("result"):
                    return str(snap["result"]), []
            return self._run_windows_tool("analyze_drive_storage", {"drive": target_drive}), ["analyze_drive_storage"]

        conversational = any(phrase in text for phrase in (
            "say those names", "show those again", "list those", "list them",
            "show them", "show their names", "what are their names", "where are they",
            "how many", "show me the first", "what about", "the first", "the second", "largest one",
        ))
        list_result = mem.conversation.latest_tool_result(list_result=True) if conversational else None
        latest = list_result or mem.conversation.latest_tool_result(list_result=None)
        if not latest:
            if re.fullmatch(r"(?:please\s+)?(?:open|launch|start|use)\s+(?:it|that|this)[.!?]*", text):
                return None
            return "The previous result is no longer available. Please repeat the search or listing.", []

        snapshot = latest["result"]
        entities = snapshot.get("entities", [])
        if (
            not entities
            and not snapshot.get("folder_path")
            and not snapshot.get("primary_path")
            and not snapshot.get("path")
            and re.fullmatch(r"(?:please\s+)?(?:open|launch|start|use)\s+(?:it|that|this)[.!?]*", text)
        ):
            return None
        if not snapshot.get("success", True):
            return "The previous local operation did not complete successfully, so there is no verified result to use.", []

        if text in {"run that again", "run that again please"}:
            if snapshot.get("operation") != "execute_command":
                return "The previous result was not a terminal command. Please repeat the request you want to run.", []
            terminal_result = snapshot.get("result", {})
            command = str(terminal_result.get("command", ""))
            if not command or "[REDACTED]" in command:
                return "The previous command cannot be safely repeated from its redacted record.", []
            return self._run_windows_tool("execute_command", {
                "command": command, "shell": terminal_result.get("shell", "powershell"),
                "session_id": terminal_result.get("task_id", "default"),
            }), ["execute_command"]
        if text == "show me the full output":
            if snapshot.get("operation") != "execute_command":
                return "The latest result is not a terminal command output.", []
            terminal_result = snapshot.get("result", {})
            output = terminal_result.get("stdout", "") or "The command returned no standard output."
            if terminal_result.get("stderr"):
                output += "\nStandard error:\n" + terminal_result["stderr"]
            if terminal_result.get("truncated"):
                output += "\nOnly the bounded saved output is available; the command output was truncated."
            return output, []

        if "how many" in text:
            return str(snapshot.get("count", len(entities))), []
        if (
            "say those names" in text
            or "show those again" in text
            or "list those" in text
            or "list them" in text
            or "show them" in text
            or "show their names" in text
            or "their names" in text
            or text.rstrip(".!?") == "where are they"
            or re.search(r"\b(?:that|the)\s+list\b", text)
        ):
            if "say those names" in text:
                if not entities:
                    return "The previous result contained no items.", []
                return "\n".join(f"{i}. {entity.get('name', '')}" for i, entity in enumerate(entities, 1)), []
            structured = snapshot.get("structured_data")
            if (
                snapshot.get("operation") in {"analyze_drive_storage", "inspect_storage_category"}
                and isinstance(structured, dict)
                and structured.get("summary")
            ):
                return str(structured["summary"]), []
            if not entities:
                return "The previous result contained no items.", []
            return "\n".join(
                f"{i}. {entity.get('name', '')}"
                + (f" — {entity['path']}" if entity.get("path") else "")
                for i, entity in enumerate(entities, 1)
            ), []
        show_match = re.search(r"\bfirst\s+(\d+|two|three|four|five|six|seven|eight|nine|ten)\b", text)
        if show_match and text.startswith("show"):
            count_value = show_match.group(1)
            count_value = {"two": 2, "three": 3, "four": 4, "five": 5, "six": 6,
                           "seven": 7, "eight": 8, "nine": 9, "ten": 10}.get(count_value, count_value)
            count = max(1, min(int(count_value), 20))
            return "\n".join(f"{i}. {entity.get('name', '')} — {entity.get('path', '')}"
                             for i, entity in enumerate(entities[:count], 1)), []

        selected = snapshot.get("selected_entity")
        ordinal = re.search(r"\b(first|second|third|fourth|fifth|last|largest|[1-9](?:st|nd|rd|th)?)\b", text)
        entity = None
        if ordinal:
            label = ordinal.group(1)
            index = {"first": 0, "1": 0, "1st": 0, "second": 1, "2": 1, "2nd": 1,
                     "third": 2, "3": 2, "3rd": 2, "fourth": 3, "4": 3, "4th": 3,
                     "fifth": 4, "5": 4, "5th": 4}.get(label)
            if label == "last" and entities:
                index = len(entities) - 1
            if label == "largest" and entities:
                index = max(range(len(entities)), key=lambda i: entities[i].get("metadata", {}).get("size_bytes", -1))
            if index is not None and 0 <= index < len(entities):
                entity = entities[index]
        if entity is None:
            entity = selected or (entities[0] if len(entities) == 1 else None)

        if re.search(r"\b(?:what|which)\s+(?:[\w.-]+\s+)?process\s+(?:was|is)\s+using\b", text):
            process_entities = [item for item in entities if item.get("type") == "process"]
            if len(process_entities) == 1:
                process = process_entities[0]
                pid = process.get("metadata", {}).get("pid")
                port = process.get("metadata", {}).get("local_port")
                return f"{process.get('name', 'The process')} (PID {pid}) was using local port {port}.", []
            if not process_entities and snapshot.get("operation") == "get_port_usage":
                return f"No process was using local port {snapshot.get('port')} in the saved result.", []
            return "The saved result contains more than one process; specify which result you mean.", []

        open_requested = bool(re.search(r"\bopen\b|\bgo there\b", text))
        delete_requested = bool(re.search(r"\bdelete\b", text))
        activate_requested = bool(re.search(r"\b(?:activate|switch to)\b", text))
        stop_process_requested = bool(re.search(r"\b(?:terminate|kill|stop)\b", text))
        rename_requested = bool(re.search(r"\brename\b", text))

        if "what was the size" in text:
            entity = entity or (entities[0] if entities else None)
            size = (entity or {}).get("metadata", {}).get("size_bytes")
            if size is None:
                return "The previous result did not include a file size for that item.", []
            return f"{entity.get('name')}: {size:,} bytes ({size / (1024 ** 2):.2f} MB).", []

        if "how big is it" in text:
            entity = entity or (entities[0] if len(entities) == 1 else None)
            size = (entity or {}).get("metadata", {}).get("size_bytes")
            if size is None:
                return "The previous result did not include a file size for that item.", []
            return f"{entity.get('name')}: {size:,} bytes ({size / (1024 ** 2):.2f} MB).", []

        if "what about" in text:
            if entity:
                self.memory.conversation.annotate_latest_selection(entity.get("id"))
                metadata = entity.get("metadata", {})
                size = metadata.get("size_bytes", metadata.get("memory_bytes"))
                detail = f" — {size:,} bytes" if size is not None else ""
                if entity.get("type") == "process" and metadata.get("pid"):
                    detail = f" — PID {metadata['pid']}" + detail
                return f"{entity.get('name')}{detail}\n{entity.get('path', '')}", []
            return "I couldn't resolve that item in the previous result.", []

        if re.search(r"\b(?:move|copy)\b", text) and entity:
            self.memory.conversation.annotate_latest_selection(entity.get("id"))
            verb = "move" if "move" in text else "copy"
            destination = re.search(r"\b(?:to|into)\s+(.+?)[.!?]*$", text)
            if destination:
                target_path = entity.get("path")
                folder = destination.group(1).strip().strip('"')
                if folder.casefold() in {"desktop", "downloads", "documents", "pictures", "videos"}:
                    tool = "move_file" if verb == "move" else "copy_file"
                    return self.tool_executor.execute(tool, {"source": target_path, "destination": folder}), [tool]
            return f"I found {entity.get('path')}. Where should I {verb} it?", []

        if rename_requested and entity:
            new_name_match = re.search(r"\brename\s+(?:it|this file)\s+to\s+(.+?)[.!?]*$", prompt, re.I)
            if not new_name_match:
                return f"I found {entity.get('path')}. What should I rename it to?", []
            old_path = entity.get("path", "")
            new_name = new_name_match.group(1).strip().strip('"')
            if not old_path or re.search(r'[\\/:*?"<>|]', new_name) or new_name in {".", ".."}:
                return "That new filename is not valid. Nothing was renamed.", []
            old_extension = ntpath.splitext(ntpath.basename(old_path))[1]
            if old_extension and not ntpath.splitext(new_name)[1]:
                new_name += old_extension
            new_path = ntpath.join(ntpath.dirname(old_path), new_name)
            tool = "rename_file"
            return self.tool_executor.execute(tool, {"old_path": old_path, "new_path": new_path}), [tool]

        clean_ref = text.rstrip(".!?")
        folder_reference = any(
            phrase in clean_ref
            for phrase in ("folder", "go there", "the path", "that path", "this path", "in explorer", "in file explorer")
        )
        if folder_reference:
            target = (
                snapshot.get("folder_path")
                or snapshot.get("primary_path")
                or snapshot.get("path")
                or (entity or {}).get("path")
            )
            if not target:
                return "The previous result did not contain a path to open.", []
            if clean_ref in {"open that folder", "show that folder"} and snapshot.get("operation") == "list_directory":
                return self._run_windows_tool("open_folder", {"path": target}), ["open_folder"]
            if "in file explorer" in clean_ref:
                return self._run_windows_tool("open_path_in_explorer", {"path": target}), ["open_path_in_explorer"]
            return self._run_windows_tool("open_in_explorer", {"path": target}), ["open_in_explorer"]

        if (not open_requested and not delete_requested and not activate_requested
                and not stop_process_requested and not rename_requested
                and not re.search(r"\b(?:move|copy)\b", text) and entity):
            mem.conversation.annotate_latest_selection(entity.get("id"))
            size = entity.get("metadata", {}).get("size_bytes")
            detail = f" — {size:,} bytes" if size is not None else ""
            return f"{entity.get('name')}{detail}\n{entity.get('path', '')}", []

        if entity:
            self.memory.conversation.annotate_latest_selection(entity.get("id"))
            target = entity.get("path")
            kind = entity.get("type")
            metadata = entity.get("metadata", {})
            if kind == "chrome_tab" and (activate_requested or open_requested):
                tab_id = metadata.get("tab_id")
                if tab_id is None:
                    return "The selected tab did not include a usable tab ID.", []
                tool = "activate_tab"
                return self._run_windows_tool(tool, {"tab_id": tab_id}), [tool]
            if kind == "process" and stop_process_requested:
                pid = metadata.get("pid")
                if pid is None:
                    return "The selected process did not include a usable PID. Nothing was stopped.", []
                tool = "terminate_process"
                return self.tool_executor.execute(tool, {"identifier": str(pid)}), [tool]
            if delete_requested:
                tool = "delete_folder" if kind == "folder" else "delete_file"
                return self.tool_executor.execute(tool, {"path": target}), [tool]
            if open_requested:
                tool = "open_folder" if kind == "folder" else "open_file"
                return self._run_windows_tool(tool, {"path": target}), [tool]

        if delete_requested:
            return "I couldn't resolve a verified file or folder in the previous result. Nothing was deleted.", []
        if open_requested:
            if not entities and snapshot.get("operation") in {"list_taskbar_apps", "open_taskbar_app", "run_pilot_task", "look_at_screen"}:
                return None
            return "I couldn't resolve a unique item from the previous result. Ask for the first, second, or largest item.", []
        return "I couldn't resolve that reference in the previous result.", []

    def _run_wifi_status(self) -> str:
        """Return a concise one-line Wi-Fi status answer via ToolExecutor."""
        raw = self.tool_executor.execute("get_wifi_info", {})
        try:
            data = json.loads(raw)
        except (TypeError, ValueError):
            return raw
        if not isinstance(data, dict):
            return raw
        if not data.get("success", False):
            return data.get("summary") or data.get("error") or data.get("message") or raw
        if data.get("radio_enabled") is False:
            return "Wi-Fi is OFF."
        ssid = data.get("ssid")
        state = str(data.get("state") or "").lower()
        adapters = data.get("adapters") or []
        any_connected = any(item.get("connected") for item in adapters if isinstance(item, dict))
        if ssid and ("connected" in state or any_connected):
            signal = data.get("signal")
            return f"Wi-Fi is ON — connected to {ssid}" + (f" ({signal})." if signal else ".")
        if state == "disconnected" or not any_connected:
            return "Wi-Fi is ON (disconnected)."
        return "Wi-Fi is ON."

    def _run_windows_tool(self, name: str, arguments: dict) -> str:
        """Execute through the shared gateway and format structured local results."""
        raw = self.tool_executor.execute(name, arguments)
        try:
            data = json.loads(raw)
        except (TypeError, ValueError):
            return raw
        if not isinstance(data, dict):
            return raw
        if name == "execute_command":
            status = data.get("status", "FAILED")
            if status != "SUCCEEDED":
                detail = data.get("stderr") or f"Terminal command status: {status}."
                return f"{status}: {detail}"
            output = data.get("stdout") or "The command completed with no output."
            if data.get("truncated") and "Output was truncated." not in output:
                output += "\nOutput was truncated."
            return output
        if not data.get("success", False):
            return data.get("summary") or data.get("error") or data.get("message") or raw

        def size(value):
            value = float(value or 0)
            for unit in ("B", "KB", "MB", "GB", "TB"):
                if value < 1024 or unit == "TB":
                    return f"{value:.1f} {unit}"
                value /= 1024

        if name == "get_drive_info":
            return (f"{data['drive']} storage — Total: {size(data['total_bytes'])}; "
                    f"Used: {size(data['used_bytes'])}; Free: {size(data['free_bytes'])}; "
                    f"Usage: {data['usage_percent']:.1f}%.")
        if name in {
            "analyze_drive_storage", "inspect_storage_category", "clear_storage_category",
            "list_drives", "browse_folder", "search_files_anywhere", "scan_user_files_by_category",
            "zip_path", "unzip_archive",
            "get_power_and_battery_settings", "get_display_settings", "get_startup_apps",
            "get_connected_bluetooth_devices", "set_power_mode", "set_battery_saver",
            "set_night_light", "set_taskbar_autohide", "set_screen_timeout",
            "read_clipboard_text", "describe_screen_locally", "run_pilot_task", "stop_pilot_task",
        }:
            return data.get("summary") or data.get("message") or raw
        if name == "open_in_explorer":
            return f"Opened in File Explorer: {data.get('path', '')}"
        if name in {"shutdown_pc", "restart_pc", "cancel_scheduled_power", "sleep_pc", "hibernate_pc",
                    "lock_screen", "turn_off_display", "set_dark_mode", "media_control", "empty_recycle_bin"}:
            return data.get("message") or raw
        if name == "find_largest_files":
            lines = [f"Largest files in {data['path']}:"]
            lines.extend(f"{i}. {item['name']} — {size(item['size_bytes'])} — {item['path']}"
                         for i, item in enumerate(data.get("files", []), 1))
            if not data.get("files"):
                lines.append("No files were found in the directory that was searched.")
            if data.get("truncated"):
                lines.append(f"Search was bounded; {data['files_examined']} entries were inspected and some may remain.")
            if data.get("inaccessible_entries"):
                lines.append(f"{data['inaccessible_entries']} entries could not be accessed.")
            return "\n".join(lines)
        if name == "search_files_by_extension":
            matches = data.get("matches", [])
            lines = [f"Found {data.get('match_count', len(matches))} {data['extension']} file(s) in {data['path']}:"]
            lines.extend(f"- {path}" for path in matches)
            if data.get("truncated"):
                lines.append("Search reached its safety bound; more matches may remain.")
            if data.get("inaccessible_entries"):
                lines.append(f"{data['inaccessible_entries']} entries could not be accessed.")
            if not data.get("match_count") and data.get("inaccessible_entries"):
                lines.append("The search was incomplete because some entries could not be accessed.")
            return "\n".join(lines)
        if name == "get_top_memory_processes":
            lines = ["Top processes by RAM:"]
            lines.extend(f"{i}. {item['name']} — PID {item['pid']} — {size(item['memory_bytes'])}"
                         for i, item in enumerate(data.get("processes", []), 1))
            return "\n".join(lines)
        if name == "get_port_usage":
            connections = data.get("connections", [])
            if not connections:
                return f"Nothing is using local port {data.get('port')}."
            lines = [f"Local port {data.get('port')} is in use:"]
            lines.extend(
                f"{item.get('protocol')} {item.get('status') or 'active'} — "
                f"{item.get('name')} (PID {item.get('pid') or 'unknown'}) at "
                f"{item.get('local_address')}:{item.get('local_port')}"
                for item in connections
            )
            if data.get("inaccessible_processes"):
                lines.append(f"Process names were unavailable for {data['inaccessible_processes']} connection(s).")
            return "\n".join(lines)
        if name == "get_wifi_info":
            fields = [("Adapter", ", ".join(item['adapter'] + (" (connected)" if item['connected'] else " (disconnected)") for item in data.get("adapters", []))),
                      ("SSID", data.get("ssid")), ("State", data.get("state")), ("Signal", data.get("signal")),
                      ("IPv4", ", ".join(a for item in data.get("adapters", []) for a in item.get("ipv4", []))),
                      ("IPv6", ", ".join(a for item in data.get("adapters", []) for a in item.get("ipv6", []))),
                      ("Gateway", ", ".join(data.get("gateway", []))), ("DNS", ", ".join(data.get("dns", []))),
                      ("MAC", ", ".join(item["mac"] for item in data.get("adapters", []) if item.get("mac")))]
            populated = [f"{label}: {value}" for label, value in fields if value]
            if data.get("local_command_error"):
                populated.append(f"Some local Wi-Fi details were unavailable: {data['local_command_error']}")
            return "Wi-Fi configuration:\n" + ("\n".join(populated) if populated else "No Wi-Fi adapter details were available.")
        if name == "get_bluetooth_status":
            enabled = data.get("enabled")
            state = str(data.get("state") or "Unknown")
            devices = data.get("connected_devices") or []
            if enabled is False or state.lower() == "off":
                return "Bluetooth is OFF."
            if enabled:
                if devices:
                    return f"Bluetooth is ON (connected: {', '.join(devices)})."
                return "Bluetooth is ON (no connected devices)."
            return f"Bluetooth status: {state}."
        if name == "get_audio_status":
            vol = data.get("volume_percent")
            muted = bool(data.get("muted"))
            return f"Volume: {vol}% ({'Muted' if muted else 'Unmuted'})"
        if name == "get_brightness_status":
            pct = data.get("brightness_percent")
            return f"Screen brightness: {pct}%"
        if name == "get_storage_overview":
            drives = data.get("drives") or []
            if not drives:
                return "No local storage drives were detected."
            summary = "; ".join(
                f"{d['drive']} {size(d['free_bytes'])} free / {size(d['total_bytes'])} total ({d['usage_percent']:.1f}% used)"
                for d in drives
            )
            return f"Storage: {summary}"
        if name in {"open_file"}:
            return f"Opened {data.get('path')} in the requested application." if data.get("success") else data.get("message", "The path could not be opened.")
        if name in {"open_folder", "open_path_in_explorer"}:
            return f"Opened in File Explorer: {data.get('path')}" if data.get("success") else data.get("message", "The path could not be opened.")
        if name == "get_system_information":
            lines = [f"Device: {data.get('device_model') or 'Unavailable'}",
                     f"Windows: {data.get('windows_release')} {data.get('windows_version')}",
                     f"CPU: {data.get('cpu')} ({data.get('physical_cores')} physical / {data.get('logical_cores')} logical cores)",
                     f"RAM: {data.get('ram_total_bytes', 0) / (1024 ** 3):.1f} GB total",
                     f"GPU: {', '.join(data['gpus']) if data.get('gpus') else 'Unavailable'}",
                     f"Screen: {' × '.join(map(str, data['screen_resolution'])) if data.get('screen_resolution') else 'Unavailable'}"]
            if data.get("local_drives"):
                lines.append("Storage: " + "; ".join(f"{drive.get('drive')} {size(drive.get('total_bytes'))} total / {size(drive.get('free_bytes'))} free" for drive in data["local_drives"]))
            elif data.get("primary_storage"):
                lines.append(f"C: storage: {size(data['primary_storage'].get('total_bytes'))} total, {size(data['primary_storage'].get('free_bytes'))} free")
            lines.append(f"Battery: {data.get('battery_percent')}% ({'charging' if data.get('battery_charging') else 'not charging'})" if data.get("battery_detected") else "Battery: not detected")
            return "\n".join(lines)
        list_fields = {
            "get_port_usage": ("connections", lambda item: f"{item.get('protocol')} {item.get('status')} — {item.get('name')} (PID {item.get('pid')}) at {item.get('local_address')}:{item.get('local_port')}"),
            "get_processes": ("processes", lambda item: f"{item.get('name')} — PID {item.get('pid')} — {item.get('memory_bytes', 0) / (1024 ** 2):.1f} MB RAM — {item.get('cpu_percent', 0):.1f}% CPU"),
            "list_windows_services": ("services", lambda item: f"{item.get('DisplayName', item.get('Name'))} ({item.get('Name')}) — {item.get('Status')}"),
            "list_installed_applications": ("applications", lambda item: f"{item.get('name')} {item.get('version', '')}".strip()),
            "list_startup_programs": ("programs", lambda item: f"{item.get('name')} — {item.get('command')}"),
            "get_recent_windows_events": ("events", lambda item: f"{item.get('timestamp')} — {item.get('source')} event {item.get('event_id')} ({item.get('level')}): {item.get('message', '')}"),
            "list_scheduled_tasks": ("tasks", lambda item: f"{item.get('TaskPath')}{item.get('TaskName')} — {item.get('State')}"),
            "get_network_adapters": ("adapters", lambda item: f"{item.get('name')} — {'Up' if item.get('is_up') else 'Down'} — {', '.join(addr.get('address', '') for addr in item.get('addresses', []))}"),
            "get_dns_configuration": ("dns_servers", lambda item: f"{item.get('adapter')}: {item.get('server')}"),
            "find_largest_folders": ("folders", lambda item: f"{item.get('path')} — {size(item.get('size_bytes'))}"),
            "find_large_files": ("files", lambda item: f"{item.get('path')} — {size(item.get('size_bytes'))}"),
        }
        if name in list_fields:
            key, render = list_fields[name]
            items = data.get(key, [])
            if not items:
                return "No matching items were found."
            heading = f"Matching processes use {size(data.get('total_memory_bytes'))} RAM in total.\n" if name == "get_processes" and data.get("name_query") else ""
            formatted = heading + f"{data.get('count', len(items))} result(s):\n" + "\n".join(f"{i}. {render(item)}" for i, item in enumerate(items, 1))
            return formatted + ("\nThe scan was bounded and may be incomplete." if data.get("truncated") else "")
        if name == "inspect_environment_variables":
            return "Environment variables:\n" + "\n".join(f"{item['name']}={item['value']}" for item in data.get("variables", []))
        if name == "inspect_application_installation":
            return f"{data.get('application')}: {'installed' if data.get('installed') else 'not installed'}" + (f" — {data['version']}" if data.get("version") else "")
        if name == "get_folder_size":
            return f"{data.get('path')} uses {size(data.get('size_bytes'))}" + (" (scan was bounded and may be incomplete)." if data.get("truncated") else ".")
        if name == "compare_text_files":
            return "The files are identical." if data.get("identical") else data.get("diff", "The files differ, but no concise diff was available.")
        if name == "test_network_reachability":
            if not data.get("attempted"):
                return data.get("reason", "No network reachability test was attempted.")
            return f"{data.get('target')} is {'reachable' if data.get('reachable') else 'not reachable'} ({data.get('dependency')} test)."
        if name == "open_windows_settings":
            return f"Opened Windows Settings: {data.get('page')}." if data.get("success") else data.get("message", raw)
        if name == "set_brightness":
            return f"Screen brightness set to {data.get('brightness_percent')}%."
        if name == "set_volume":
            return f"Volume set to {data.get('volume_percent')}% ({'Muted' if data.get('muted') else 'Unmuted'})."
        if name == "set_mute":
            return f"Audio {'muted' if data.get('muted') else 'unmuted'} (Volume: {data.get('volume_percent')}%)."
        if name == "set_bluetooth_state":
            return f"Bluetooth is now {'ON' if data.get('enabled') else 'OFF'}."
        if name == "set_wifi_state":
            return f"Wi-Fi is now {'ON' if data.get('enabled') else 'OFF'}."
        if name == "get_echo_self_status":
            echo_ram = size(data.get("echo_ram_bytes", 0))
            echo_cpu = data.get("echo_cpu_percent", 0.0)
            lines = [f"Echo process (PID {data.get('echo_pid')}): {echo_ram} RAM, {echo_cpu:.1f}% CPU"]
            if data.get("llama_running"):
                lines.append(
                    f"Local AI server (llama-server): {size(data.get('llama_ram_bytes', 0))} RAM, "
                    f"{float(data.get('llama_cpu_percent', 0.0)):.1f}% CPU"
                )
            else:
                lines.append("Local AI server (llama-server): not running")
            mode = (
                self.last_used_status
                or ("Offline • Local mode" if (self.force_local_mode or getattr(self, "online_provider_available", None) is False) else "Online • Automatic routing")
            )
            lines.append(
                f"Active route: {mode} | Memory: {data.get('saved_preferences', 0)} preferences, "
                f"{data.get('saved_conversations', 0)} saved exchanges"
            )
            return "\n".join(lines)
        return data.get("summary") or data.get("message") or raw

    @staticmethod
    def _format_focused_system_result(prompt: str, raw: str, tool_name: str) -> str:
        """Trim multi-metric system outputs down to the metric actually asked for."""
        text = str(raw or "")
        lines = [line.strip() for line in text.splitlines() if line.strip()]
        if len(lines) <= 1:
            return text

        q = " ".join(str(prompt or "").lower().split())
        if any(term in q for term in ("laptop spec", "computer spec", "system spec", "pc spec", "hardware spec", "my spec", "system status", "system state")):
            return text

        wants_battery = bool(re.search(r"\b(?:battery|charging)\b", q))
        wants_cpu = bool(re.search(r"\b(?:cpu|processor)\b", q))
        wants_ram = bool(re.search(r"\b(?:ram|memory)\b", q))
        wants_storage = bool(re.search(r"\b(?:storage|disk|drive|space)\b", q))
        wants_gpu = bool(re.search(r"\bgpu\b", q))
        wants_windows = bool(re.search(r"\bwindows\b", q))
        wants_screen = bool(re.search(r"\b(?:screen|resolution)\b", q))

        flag_count = sum((wants_battery, wants_cpu, wants_ram, wants_storage, wants_gpu, wants_windows, wants_screen))
        if flag_count != 1:
            return text

        prefixes = ()
        if wants_battery:
            prefixes = ("Battery:",)
        elif wants_cpu:
            prefixes = ("CPU Usage:", "CPU:")
        elif wants_ram:
            prefixes = ("RAM Usage:", "RAM:")
        elif wants_storage:
            prefixes = ("Storage", "C: storage:")
        elif wants_gpu:
            prefixes = ("GPU:",)
        elif wants_windows:
            prefixes = ("Windows:",)
        elif wants_screen:
            prefixes = ("Screen:",)

        matched = [line for line in lines if any(line.startswith(prefix) for prefix in prefixes)]
        return "\n".join(matched) if matched else text

    def _try_settings_route(self, prompt: str, p: str, p_clean: str):
        """Route Windows 11 live settings reads & direct local toggles deterministically."""
        norm = " ".join(p_clean.split())

        # Direct toggles first (so "turn on battery saver" doesn't hit "battery saver" read)
        m_power = re.search(
            r"\b(?:set|switch|change)\s+(?:my\s+)?power\s+(?:mode|plan)\s+(?:to\s+)?(power\s*saver|battery\s*saver|balanced|performance|high\s*performance|best\s*performance)\b",
            norm,
        )
        if m_power:
            raw_m = m_power.group(1).strip().replace(" ", "_")
            mode_val = "power_saver" if ("saver" in raw_m) else ("performance" if "performance" in raw_m else "balanced")
            return self._run_windows_tool("set_power_mode", {"mode": mode_val}), ["set_power_mode"]

        if re.search(r"\b(?:turn|switch)\s+(on|off)\s+(?:the\s+|my\s+)?battery\s*saver\b", norm) or re.search(
            r"\b(enable|disable)\s+(?:the\s+|my\s+)?battery\s*saver\b", norm
        ):
            enabled = bool(re.search(r"\b(?:turn\s+on|switch\s+on|enable)\b", norm))
            return self._run_windows_tool("set_battery_saver", {"enabled": enabled}), ["set_battery_saver"]

        if re.search(r"\b(?:turn|switch)\s+(on|off)\s+(?:the\s+|my\s+)?night\s*light\b", norm) or re.search(
            r"\b(enable|disable)\s+(?:the\s+|my\s+)?night\s*light\b", norm
        ):
            enabled = bool(re.search(r"\b(?:turn\s+on|switch\s+on|enable)\b", norm))
            return self._run_windows_tool("set_night_light", {"enabled": enabled}), ["set_night_light"]

        if re.search(r"\b(?:auto\s*-?\s*hide\s+taskbar|taskbar\s+auto\s*-?\s*hide)\b", norm) and not re.search(r"\bopen\b.*\bsettings\b", norm):
            enabled = not bool(re.search(r"\b(?:off|disable|stop|unhide|show)\b", norm))
            return self._run_windows_tool("set_taskbar_autohide", {"enabled": enabled}), ["set_taskbar_autohide"]

        m_timeout = re.search(
            r"\b(?:set|change)\s+(?:the\s+|my\s+)?(?:screen|display|monitor)\s+timeout\s+(?:to\s+)?(\d+)\s*(?:minutes?|mins?|m)?\b",
            norm,
        )
        if m_timeout:
            mins = int(m_timeout.group(1))
            return self._run_windows_tool("set_screen_timeout", {"minutes": mins}), ["set_screen_timeout"]

        # Live settings inspections
        if re.search(r"\bbattery\s*saver\b|\bpower\s+(?:mode|plan|settings)\b|\bscreen\s+timeout\b", norm) and not re.search(
            r"\bopen\b.*\bsettings\b", norm
        ):
            return self._run_windows_tool("get_power_and_battery_settings", {}), ["get_power_and_battery_settings"]

        if re.search(r"\b(?:refresh\s+rate|screen\s+resolution|display\s+settings|scale\s+factor|dark\s+or\s+light\s+mode)\b", norm) and not re.search(
            r"\bopen\b.*\bsettings\b", norm
        ):
            return self._run_windows_tool("get_display_settings", {}), ["get_display_settings"]

        if re.search(r"\b(?:what|which)\s+apps\s+run\s+(?:at|on)\s+startup\b|\bstartup\s+apps\b|\bwhat\s+runs\s+(?:at|on)\s+startup\b", norm) and not re.search(
            r"\bopen\b.*\bsettings\b", norm
        ):
            if _is_existing_result_filter_followup(prompt):
                return None
            return self._run_windows_tool("get_startup_apps", {}), ["get_startup_apps"]

        if re.search(r"\b(?:bluetooth\s+devices|devices\s+(?:are\s+)?connected\s+(?:to|via)\s+bluetooth|paired\s+bluetooth)\b", norm):
            return self._run_windows_tool("get_connected_bluetooth_devices", {}), ["get_connected_bluetooth_devices"]

        return None

    def _try_hardware_control_route(self, prompt: str, p: str, p_clean: str):
        """Route explicit or natural casual brightness, volume/mute, Bluetooth, and Wi-Fi control commands."""
        if is_pure_question_not_action(prompt):
            return None
        norm = " ".join(p_clean.split())
        norm_casual = re.sub(r"^(?:alr|alright|oki|ok|okay|yo|hey|bro)\s+", "", norm).strip()

        # Casual human-sense brightness phrases ("too bright bro", "my eyes hurt", "dim it a bit", "too dark")
        casual_dim = bool(
            re.fullmatch(
                r"(?:way\s+)?(?:too\s+bright(?:\s+bro)?|screen(?:'s|\s+is)?\s+(?:way\s+)?(?:too\s+bright|blinding)|"
                r"my\s+eyes\s+hurt(?:\s+too\s+bright)?|dim\s+it(?:\s+a\s+bit)?|lower\s+(?:the\s+)?brightness(?:\s+a\s+bit)?)",
                norm_casual,
            )
        )
        casual_brighten = bool(
            re.fullmatch(
                r"(?:way\s+)?(?:too\s+dark(?:\s+bro)?|screen(?:'s|\s+is)?\s+(?:way\s+)?too\s+dark|"
                r"brighten\s+it(?:\s+up)?(?:\s+a\s+bit)?|make\s+it\s+brighter)",
                norm_casual,
            )
        )
        if casual_dim or casual_brighten:
            delta = -15 if casual_dim else 15
            cur_raw = self.tool_executor.execute("get_brightness_status", {})
            try:
                cur = int(json.loads(cur_raw).get("brightness_percent", 50))
            except Exception:
                cur = 50
            target = max(0, min(100, cur + delta))
            return self._run_windows_tool("set_brightness", {"level": target}), ["set_brightness"]

        # Casual human-sense mute / volume phrases ("make it quiet", "shh", "shut the sound", "too loud")
        if re.fullmatch(r"(?:make\s+it\s+quiet|shh+|shut\s+(?:the\s+)?(?:sound|volume|audio)(?:\s+up)?|mute\s+it|quiet\s+it)", norm_casual):
            return self._run_windows_tool("set_mute", {"muted": True}), ["set_mute"]
        casual_vol_down = bool(
            re.fullmatch(
                r"(?:way\s+)?(?:too\s+loud(?:\s+bro)?|lower\s+(?:the\s+)?(?:sound|volume|audio)(?:\s+a\s+bit)?|"
                r"turn\s+it\s+down(?:\s+a\s+bit)?|make\s+it\s+(?:quieter|softer))",
                norm_casual,
            )
        )
        casual_vol_up = bool(
            re.fullmatch(
                r"(?:make\s+it\s+)?louder|turn\s+it\s+up(?:\s+a\s+bit)?|turn\s+up\s+(?:the\s+)?(?:sound|volume|audio)",
                norm_casual,
            )
        )
        if casual_vol_down or casual_vol_up:
            delta = -15 if casual_vol_down else 15
            cur_raw = self.tool_executor.execute("get_audio_status", {})
            try:
                cur = int(json.loads(cur_raw).get("volume_percent", 50))
            except Exception:
                cur = 50
            target = max(0, min(100, cur + delta))
            return self._run_windows_tool("set_volume", {"level": target}), ["set_volume"]

        # Brightness controls
        brightness_mention = bool(re.search(r"\b(?:brightness|brighness|briteness)\b", norm)) or bool(
            re.search(r"\b(?:dim|brighten)\b.*\b(?:screen|display)\b", norm)
        )
        brightness_action = bool(
            re.search(r"\b(?:set|change|adjust|reduce|lower|decrease|dim|increase|raise|brighten|turn\s+up|turn\s+down|make|max|maximum|full|min|minimum)\b", norm)
            or re.search(r"\bbrightness\s+(?:up|down|to)\b", norm)
        )
        if brightness_mention and brightness_action:
            if re.search(r"\b(?:max|maximum|full)\b", norm):
                return self._run_windows_tool("set_brightness", {"level": 100}), ["set_brightness"]
            if re.search(r"\b(?:min|minimum)\b", norm):
                return self._run_windows_tool("set_brightness", {"level": 0}), ["set_brightness"]
            to_match = re.search(r"\b(?:to|at)\s+(\d{1,3})\s*(?:percent|pct)?\b", norm) or re.search(r"(\d{1,3})\s*%", p)
            by_match = re.search(r"\bby\s+(\d{1,3})\s*(?:percent|pct)?\b", norm)
            is_increase = bool(re.search(r"\b(?:increase|raise|brighten|up|higher)\b", norm))
            is_decrease = bool(re.search(r"\b(?:reduce|lower|decrease|dim|down)\b", norm))
            if to_match and not by_match:
                target = max(0, min(100, int(to_match.group(1))))
                return self._run_windows_tool("set_brightness", {"level": target}), ["set_brightness"]
            if by_match or is_increase or is_decrease:
                step = int(by_match.group(1)) if by_match else 10
                delta = step if (is_increase and not is_decrease) else -step
                cur_raw = self.tool_executor.execute("get_brightness_status", {})
                try:
                    cur = int(json.loads(cur_raw).get("brightness_percent", 50))
                except Exception:
                    cur = 50
                target = max(0, min(100, cur + delta))
                return self._run_windows_tool("set_brightness", {"level": target}), ["set_brightness"]

        # Mute / Unmute controls (avoid read-only status questions)
        is_status_question = bool(re.search(r"\b(?:is|am|are|check|what|status|or not)\b", norm)) and "?" in prompt
        if not is_status_question and not re.search(r"\b(?:is\s+(?:it|my|the)?\s*muted|muted\s+or\s+not|mute\s+status)\b", norm):
            if re.match(r"^(?:please\s+)?unmute(?:\s+(?:the\s+)?(?:volume|sound|audio|speakers?|laptop|pc|system))?$", norm) or re.search(r"\bunmute\s+(?:the\s+)?(?:volume|sound|audio|speakers?)\b", norm):
                return self._run_windows_tool("set_mute", {"muted": False}), ["set_mute"]
            if re.match(r"^(?:please\s+)?mute(?:\s+(?:the\s+)?(?:volume|sound|audio|speakers?|laptop|pc|system))?$", norm) or re.search(r"\bmute\s+(?:the\s+)?(?:volume|sound|audio|speakers?|laptop|pc|system)\b", norm):
                return self._run_windows_tool("set_mute", {"muted": True}), ["set_mute"]

        # Volume level controls
        vol_mention = bool(re.search(r"\b(?:volum[e]?|volmue|sound\s+level|audio\s+level|sound)\b", norm))
        vol_action = bool(
            re.search(r"\b(?:set|change|adjust|reduce|lower|decrease|turn\s+down|increase|raise|turn\s+up|make|max|maximum|full|min|minimum)\b", norm)
            or re.search(r"\bvolume\s+(?:up|down|to)\b", norm)
        )
        if vol_mention and vol_action:
            if re.search(r"\b(?:max|maximum|full)\b", norm):
                return self._run_windows_tool("set_volume", {"level": 100}), ["set_volume"]
            if re.search(r"\b(?:min|minimum)\b", norm):
                return self._run_windows_tool("set_volume", {"level": 0}), ["set_volume"]
            to_match = re.search(r"\b(?:to|at)\s+(\d{1,3})\s*(?:percent|pct)?\b", norm) or re.search(r"(\d{1,3})\s*%", p)
            by_match = re.search(r"\bby\s+(\d{1,3})\s*(?:percent|pct)?\b", norm)
            is_increase = bool(re.search(r"\b(?:increase|raise|up|higher|louder)\b", norm))
            is_decrease = bool(re.search(r"\b(?:reduce|lower|decrease|down|quieter|softer)\b", norm))
            if to_match and not by_match:
                target = max(0, min(100, int(to_match.group(1))))
                return self._run_windows_tool("set_volume", {"level": target}), ["set_volume"]
            if by_match or is_increase or is_decrease:
                step = int(by_match.group(1)) if by_match else 10
                delta = step if (is_increase and not is_decrease) else -step
                cur_raw = self.tool_executor.execute("get_audio_status", {})
                try:
                    cur = int(json.loads(cur_raw).get("volume_percent", 50))
                except Exception:
                    cur = 50
                target = max(0, min(100, cur + delta))
                return self._run_windows_tool("set_volume", {"level": target}), ["set_volume"]

        # Bluetooth radio toggle (requires explicit toggle verb so status checks stay read-only)
        if re.search(r"\b(?:bluetooth|bluethooth|blutooth|bleutooth|bluetooh)\b", norm) and not re.search(r"\b(?:open|settings)\b", norm):
            has_toggle_verb = bool(re.search(r"\b(?:turn|switch|power|enable|disable)\b", norm))
            if has_toggle_verb and re.search(r"\b(?:turn\s+on|enable|switch\s+on|power\s+on)\b|\b(?:turn|switch|power)\s+(?:the\s+)?(?:bluetooth|bluethooth|blutooth|bleutooth|bluetooh)\s+on\b", norm):
                return self._run_windows_tool("set_bluetooth_state", {"enabled": True}), ["set_bluetooth_state"]
            if has_toggle_verb and re.search(r"\b(?:turn\s+off|disable|switch\s+off|power\s+off)\b|\b(?:turn|switch|power)\s+(?:the\s+)?(?:bluetooth|bluethooth|blutooth|bleutooth|bluetooh)\s+off\b", norm):
                return self._run_windows_tool("set_bluetooth_state", {"enabled": False}), ["set_bluetooth_state"]

        # Wi-Fi radio toggle (requires explicit toggle verb)
        if re.search(r"\b(?:wi-?fi|wifii?|wfi|wireless)\b", p) and not re.search(r"\b(?:open|settings)\b", norm):
            has_toggle_verb = bool(re.search(r"\b(?:turn|switch|power|enable|disable)\b", norm))
            if has_toggle_verb and re.search(r"\b(?:turn\s+on|enable|switch\s+on|power\s+on)\b|\b(?:turn|switch|power)\s+(?:the\s+)?(?:wi-?fi|wifi|wireless)\s+on\b", norm):
                return self._run_windows_tool("set_wifi_state", {"enabled": True}), ["set_wifi_state"]
            if has_toggle_verb and re.search(r"\b(?:turn\s+off|disable|switch\s+off|power\s+off)\b|\b(?:turn|switch|power)\s+(?:the\s+)?(?:wi-?fi|wifi|wireless)\s+off\b", norm):
                return self._run_windows_tool("set_wifi_state", {"enabled": False}), ["set_wifi_state"]

        # Windows Dark / Light theme toggle
        if re.search(r"\b(?:dark\s+mode|dark\s+theme|light\s+mode|light\s+theme)\b", norm) and not re.search(r"\b(?:open|settings|what\s+is|explain)\b", norm):
            if "dark" in norm and re.search(r"\b(?:enable|turn\s+on|switch\s+to|set|activate)\b", norm):
                return self._run_windows_tool("set_dark_mode", {"enabled": True}), ["set_dark_mode"]
            if "dark" in norm and re.search(r"\b(?:disable|turn\s+off)\b", norm):
                return self._run_windows_tool("set_dark_mode", {"enabled": False}), ["set_dark_mode"]
            if "light" in norm and re.search(r"\b(?:enable|turn\s+on|switch\s+to|set|activate)\b", norm):
                return self._run_windows_tool("set_dark_mode", {"enabled": False}), ["set_dark_mode"]

        # Media playback keys
        if re.fullmatch(r"(?:please\s+)?(?:play\s*pause|pause\s+(?:music|media|audio|song|track|video)|resume\s+(?:music|media|audio|song|track)|play\s+music)", norm):
            return self._run_windows_tool("media_control", {"action": "play_pause"}), ["media_control"]
        if re.fullmatch(r"(?:please\s+)?(?:next\s+(?:track|song)|skip\s+(?:track|song|this\s+song))", norm):
            return self._run_windows_tool("media_control", {"action": "next"}), ["media_control"]
        if re.fullmatch(r"(?:please\s+)?(?:prev(?:ious)?\s+(?:track|song)|go\s+back\s+a\s+song)", norm):
            return self._run_windows_tool("media_control", {"action": "previous"}), ["media_control"]
        if re.fullmatch(r"(?:please\s+)?stop\s+(?:music|playback|song|track)", norm):
            return self._run_windows_tool("media_control", {"action": "stop"}), ["media_control"]

        return None

    def _try_power_control_route(self, prompt: str, p: str, p_clean: str):
        """Route Windows PC power/session controls (distinct from Echo self-restart!)."""
        if is_pure_question_not_action(prompt):
            return None
        norm = re.sub(r"\blappy?\b", "laptop", " ".join(p_clean.split()))
        if _is_self_restart_command(norm):
            return None

        # Cancel scheduled power action first
        if re.search(r"\b(?:cancel|abort|stop)\s+(?:scheduled\s+)?(?:shutdown|shut\s+down|restart|reboot)\b", norm):
            return self._run_windows_tool("cancel_scheduled_power", {}), ["cancel_scheduled_power"]

        # Lock screen / turn off monitor / sleep / hibernate
        if re.fullmatch(r"(?:please\s+)?(?:lock\s+(?:the\s+|my\s+)?(?:screen|laptop|pc|computer|windows)|lock\s+workstation)", norm):
            return self._run_windows_tool("lock_screen", {}), ["lock_screen"]
        if re.fullmatch(r"(?:please\s+)?(?:turn\s+off|shut\s+off)\s+(?:the\s+|my\s+)?(?:display|monitor|screen)|screen\s+off", norm):
            return self._run_windows_tool("turn_off_display", {}), ["turn_off_display"]
        if re.fullmatch(r"(?:please\s+)?(?:(?:put\s+(?:my\s+|the\s+)?(?:laptop|pc|computer)\s+to\s+sleep)|sleep\s+(?:my\s+|the\s+)?(?:laptop|pc|computer))", norm):
            return self._run_windows_tool("sleep_pc", {}), ["sleep_pc"]
        if re.fullmatch(r"(?:please\s+)?hibernate\s+(?:the\s+|my\s+)?(?:laptop|pc|computer)", norm):
            return self._run_windows_tool("hibernate_pc", {}), ["hibernate_pc"]

        # Parse optional delay ("in 60 seconds", "in 5 minutes")
        delay = 0
        delay_m = re.search(r"\bin\s+(\d+)\s*(seconds?|secs?|s|minutes?|mins?|m)\b", norm)
        if delay_m:
            qty = int(delay_m.group(1))
            delay = qty * 60 if delay_m.group(2).startswith("m") else qty

        if re.search(r"\b(?:shut\s*down|power\s*off|turn\s*off)\s+(?:the\s+|my\s+)?(?:laptop|pc|computer|system|machine)\b", norm) or norm in {"shutdown pc", "shut down pc", "shutdown laptop", "shut down laptop"}:
            return self.tool_executor.execute("shutdown_pc", {"delay_seconds": delay}), ["shutdown_pc"]

        if re.search(r"\b(?:restart|reboot)\s+(?:the\s+|my\s+)?(?:laptop|pc|computer|system|machine|windows)\b", norm) or norm in {"restart pc", "reboot pc", "restart laptop", "reboot laptop"}:
            return self.tool_executor.execute("restart_pc", {"delay_seconds": delay}), ["restart_pc"]

        if re.search(r"\b(?:empty|clear)\s+(?:the\s+)?recycle\s+bin\b", norm):
            drv_m = re.search(r"\b(?:on|for)\s+([a-z])(?:\s+drive|:)\b", norm)
            args = {"drive": drv_m.group(1).upper()} if drv_m else {}
            return self.tool_executor.execute("empty_recycle_bin", args), ["empty_recycle_bin"]

        return None

    def _has_recent_storage_context(self) -> tuple:
        """Check whether recent tool or conversation state relates to a local drive storage scan."""
        drive = "C"
        has_context = False
        latest = None
        mem = getattr(self, "memory", None)
        if mem and getattr(mem, "conversation", None):
            try:
                latest = mem.conversation.latest_tool_result(list_result=None)
            except Exception:
                latest = None
        if isinstance(latest, dict):
            snap = latest.get("result") or {}
            op = str(snap.get("operation") or snap.get("tool") or "").lower()
            if op in {"analyze_drive_storage", "inspect_storage_category"}:
                has_context = True
                structured = snap.get("structured_data")
                if isinstance(structured, dict) and structured.get("drive"):
                    drive = str(structured["drive"]).strip(":\\") or "C"
        if not has_context:
            try:
                state = getattr(getattr(self, "conversation_state", None), "state", None)
                if isinstance(state, dict):
                    topic = str(state.get("current_topic") or "").lower()
                    if "drive storage" in topic or "drive scan" in topic:
                        has_context = True
                        m = re.search(r"\b([a-z]):", topic)
                        if m:
                            drive = m.group(1).upper()
            except Exception:
                pass
        return has_context, drive

    def _resolve_storage_category_drilldown(self, prompt: str):
        """Route local follow-ups about drive-scan categories (User Temp, npm Cache, etc.) cleanly to ToolExecutor."""
        raw = " ".join(str(prompt or "").strip().split())
        low = raw.lower()
        if not low:
            return None

        # Never hijack genuine weather/hardware temperature questions
        if re.search(r"\b(?:weather|cpu|gpu|laptop|room|body)\s+temp(?:erature)?\b|\btemperature\b", low):
            if "user temp" not in low and "windows temp" not in low:
                return None

        # Skip conceptual questions unrelated to local folder inspection unless clearly tied to the list/category
        explicit_categories = (
            ("windows temp", "Windows Temp"),
            ("windows\\temp", "Windows Temp"),
            ("user temp", "User Temp"),
            ("%temp%", "User Temp"),
            ("crash dumps", "Crash Dumps"),
            ("crashdumps", "Crash Dumps"),
            ("pip cache", "pip Cache"),
            ("npm cache", "npm Cache"),
            ("npm-cache", "npm Cache"),
            ("uv cache", "uv Cache"),
            ("recycle bin", "Recycle Bin"),
            ("large downloads", "Large Downloads Installers/Archives"),
            ("downloads installers", "Large Downloads Installers/Archives"),
        )

        matched_category = None
        for needle, label in explicit_categories:
            if needle in low:
                matched_category = label
                break

        has_storage_ctx, ctx_drive = self._has_recent_storage_context()
        if not matched_category and has_storage_ctx:
            # Handle shortened references or list follow-ups ("what's that temp?", "tell me about downloads")
            has_detail_cue = bool(
                re.search(r"\b(?:what(?:'s|s|\s+is)|details?|explain|tell\s+me\s+about|inspect|show|inside|ahow)\b", low)
                or re.search(r"\b(?:from\s+that\s+list|that\s+one|on\s+the\s+list)\b", low)
            )
            if has_detail_cue:
                weak_map = (
                    (r"\btemp\b", "User Temp"),
                    (r"\bdumps?\b", "Crash Dumps"),
                    (r"\bpip\b", "pip Cache"),
                    (r"\bnpm\b", "npm Cache"),
                    (r"\buv\b", "uv Cache"),
                    (r"\brecycle\b|\btrash\b", "Recycle Bin"),
                    (r"\bdownloads?\b", "Downloads"),
                    (r"\bvideos?\b", "Videos"),
                    (r"\bdocuments?\b", "Documents"),
                    (r"\bdesktop\b", "Desktop"),
                    (r"\bpictures?\b", "Pictures"),
                    (r"\bmusic\b", "Music"),
                )
                for pattern, label in weak_map:
                    if re.search(pattern, low):
                        matched_category = label
                        break

        if not matched_category:
            return None

        if matched_category == "Recycle Bin" and re.fullmatch(
            r"(?:please\s+)?(?:empty|clear)\s+(?:the\s+)?recycle\s+bin(?:\s+(?:on|for)\s+[a-z](?:\s+drive|:))?",
            low,
        ):
            return None

        # Route destructive cleanup of allowlisted junk/cache categories through ToolExecutor confirmation!
        if re.search(r"\b(?:delete|clear|clean|wipe|purge|remove|empty)\b", low):
            if matched_category in {"User Temp", "Windows Temp", "Crash Dumps", "pip Cache", "npm Cache", "uv Cache", "Recycle Bin"}:
                drive_match = re.search(r"\b([a-z])\s*(?::|drive)\b", low)
                drive = drive_match.group(1).upper() if drive_match else ctx_drive
                return self.tool_executor.execute(
                    "clear_storage_category",
                    {"category": matched_category, "drive": drive},
                ), ["clear_storage_category"]

        # Only trigger without storage context when user is genuinely asking to inspect/explain that local item
        if not has_storage_ctx and not re.search(
            r"\b(?:what(?:'s|s|\s+is)|details?|explain|tell\s+me\s+about|inspect|check|show|contents?|safe\s+to\s+delete|ahow)\b",
            low,
        ):
            return None

        drive_match = re.search(r"\b([a-z])\s*(?::|drive)\b", low)
        drive = drive_match.group(1).upper() if drive_match else ctx_drive
        return self._run_windows_tool(
            "inspect_storage_category",
            {"category": matched_category, "drive": drive},
        ), ["inspect_storage_category"]

    def _resolve_storage_clear_followup(self, prompt: str):
        """Intercept 'then oki delete all' / 'clear it' after inspecting User Temp or other safe junk categories."""
        low = " ".join(str(prompt or "").lower().strip().rstrip(".!?").split())
        if not low:
            return None
        clear_cue = bool(
            re.search(
                r"^(?:(?:then|ok|okay|oki|alright|please|yes)\s+)*(?:delete\s+(?:all|it|them|those)|"
                r"clear\s+(?:all|it|that|this|them|that\s+folder)|clean\s+(?:it|that|that\s+folder)|"
                r"empty\s+(?:it|that|that\s+folder)|remove\s+(?:all|them|those))\b",
                low,
            )
            or re.search(r"\b(?:delete\s+all|clear\s+that\s+folder|clean\s+that\s+folder)\b", low)
        )
        if not clear_cue:
            return None

        mem = getattr(self, "memory", None)
        conv = getattr(mem, "conversation", None) if mem else None
        if not conv:
            return None

        latest = conv.latest_tool_result(list_result=None)
        if not isinstance(latest, dict):
            return None
        snap = latest.get("result") or {}
        if str(snap.get("operation") or "") != "inspect_storage_category":
            return None
        structured = snap.get("structured_data")
        if not isinstance(structured, dict):
            return None
        category = str(structured.get("category") or "")
        drive = str(structured.get("drive") or "C").strip(":\\") or "C"
        if category in {"User Temp", "Windows Temp", "Crash Dumps", "pip Cache", "npm Cache", "uv Cache", "Recycle Bin"}:
            return self.tool_executor.execute(
                "clear_storage_category",
                {"category": category, "drive": drive},
            ), ["clear_storage_category"]
        return None

    def _resolve_task_failure_question(self, prompt: str):
        """Answer 'why failed?' / 'what failed?' using the latest recorded task failure."""
        low = " ".join(str(prompt or "").lower().strip().rstrip(".!?").split())
        if not low:
            return None
        if not re.fullmatch(
            r"(?:why\s+(?:did\s+(?:it|that|the\s+task)\s+)?fail(?:ed)?|"
            r"why\s+(?:was\s+(?:it|that)\s+)?failed|"
            r"what\s+failed|what\s+went\s+wrong|what\s+(?:was|is)\s+the\s+(?:error|failure)|"
            r"reason\s+(?:for|of)\s+(?:the\s+)?(?:failure|error))",
            low,
        ):
            return None
        conv = getattr(getattr(self, "memory", None), "conversation", None)
        getter = getattr(conv, "latest_task_failure", None) if conv else None
        failure = getter() if callable(getter) else None
        if isinstance(failure, dict) and failure.get("error"):
            task_label = str(failure.get("task") or "the recent task").strip()
            return f"The task (`{task_label}`) failed because: {failure['error']}", ["task_failure_memory"]
        return None

    def _resolve_deep_scan_followup(self, prompt: str):
        """Route bare 'run a deeper scan' / 'check all drives' follow-ups to the latest file category scan."""
        low = " ".join(str(prompt or "").lower().strip().rstrip(".!?").split())
        if not low:
            return None
        cat_pat = (
            r"(?:screen\s+recordings?|movies?|films?|videos?|music|songs?|audio|"
            r"photos?|images?|pictures?|screenshots?|pdfs?|documents?|docs|installers?|setups?)"
        )
        if re.search(rf"\b{cat_pat}\b", low):
            return None
        if re.search(r"\b(?:junk|useless|bloat|cleanup|clean\s*up|storage)\b", low):
            return None

        is_bare_deep = bool(
            re.fullmatch(
                r"(?:(?:please|ok|okay|oki|yes|yeah|sure|can\s+you)\s+)*"
                r"(?:(?:run|do|start|try|perform|execute|make)\s+)?(?:(?:a|the)\s+)?"
                r"(?:deep(?:er)?\s+scan|thorough\s+scan|full\s+scan|scan\s+deeper|"
                r"check\s+all\s+drives|search\s+all\s+drives|scan\s+all\s+drives)"
                r"(?:\s+(?:on|in|across)\s+(?:all\s+drives|[a-z]\s+drive|[a-z]:))?"
                r"(?:\s+(?:now|please|for\s+(?:those|them|that|it)))?",
                low,
            )
        )
        if not is_bare_deep:
            return None

        conv = getattr(getattr(self, "memory", None), "conversation", None)
        last_scan = None
        if conv is not None:
            recent_fn = getattr(conv, "recent_tool_results", None)
            if callable(recent_fn):
                try:
                    for item in recent_fn(limit=10):
                        res = (item or {}).get("result") or {}
                        if isinstance(res, dict) and res.get("operation") == "scan_user_files_by_category":
                            last_scan = res
                            break
                except Exception:
                    last_scan = None
            if last_scan is None:
                latest_fn = getattr(conv, "latest_tool_result", None)
                if callable(latest_fn):
                    try:
                        latest = latest_fn(list_result=None)
                        res = (latest or {}).get("result") or {}
                        if isinstance(res, dict) and res.get("operation") == "scan_user_files_by_category":
                            last_scan = res
                    except Exception:
                        last_scan = None

        category = ""
        scope = "all"
        if isinstance(last_scan, dict):
            sdata = last_scan.get("structured_data") or {}
            args = last_scan.get("arguments") or {}
            category = str(sdata.get("category") or args.get("category") or "").strip()
            scope = str(args.get("scope") or "all").strip() or "all"

        if not category:
            conv_state = getattr(self, "conversation_state", None)
            if conv_state is not None and hasattr(conv_state, "get_context"):
                try:
                    ctx = conv_state.get_context() or {}
                    topics = [str(ctx.get("current_topic") or "")]
                    for t in (ctx.get("topic_stack") or [])[-3:]:
                        topics.append(str(t.get("topic") or "") if isinstance(t, dict) else str(t or ""))
                    m_topic = re.search(rf"\b({cat_pat})\b", " ".join(topics).lower())
                    if m_topic:
                        category = m_topic.group(1)
                except Exception:
                    pass

        if not category:
            return (
                "What type of files (for example, movies, PDFs, or photos) or which drive would you like me to scan?",
                ["scan_followup_clarify"],
            )

        if "all drives" in low:
            scope = "all"
        else:
            m_drv = re.search(r"\b([a-z])(?:\s+drive|:)\b", low)
            if m_drv:
                scope = f"{m_drv.group(1).upper()}:"

        return (
            self._run_windows_tool(
                "scan_user_files_by_category",
                {"category": category, "scope": scope, "deep": True},
            ),
            ["scan_user_files_by_category"],
        )

    @staticmethod
    def _parse_reply_wingman_request(prompt: str) -> Optional[Dict[str, str]]:
        """Detect requests asking Echo to draft a natural reply to clipboard/screen text."""
        raw = " ".join(str(prompt or "").strip().split())
        if not raw or "=== ATTACHMENTS ===" in raw:
            return None
        low = raw.lower().rstrip(".!?")
        low = re.sub(r"^(?:(?:hey|hi|hello)\s+)?(?:echo\s+)?(?:please\s+|can\s+you\s+|could\s+you\s+)*", "", low).strip()
        if re.match(
            r"^(?:give\s+me\s+(?:a\s+)?(?:good\s+|chill\s+|short\s+)?reply(?:\s+(?:for|to)\s+this)?|"
            r"how\s+should\s+i\s+reply(?:\s+to\s+this)?|"
            r"what\s+should\s+i\s+reply(?:\s+(?:to\s+this|back))?|"
            r"(?:draft|write|suggest|make)\s+(?:a\s+|me\s+a\s+)?(?:chill\s+|short\s+|good\s+)?reply(?:\s+(?:for|to)\s+this)?|"
            r"help\s+me\s+reply(?:\s+to\s+this)?|"
            r"reply\s+to\s+this(?:\s+for\s+me)?)$",
            low,
        ):
            return {"raw": raw}
        return None

    def _gather_local_wingman_context(self) -> Tuple[str, str]:
        """Gather local clipboard + non-Echo topmost OCR text strictly without uploading screenshots."""
        clip_text = ""
        try:
            raw_clip = self.tool_executor.execute("read_clipboard_text", {})
            parsed = json.loads(raw_clip) if isinstance(raw_clip, str) and raw_clip.strip().startswith("{") else None
            if isinstance(parsed, dict) and parsed.get("success"):
                candidate = str(parsed.get("text") or parsed.get("content") or parsed.get("summary") or "").strip()
                candidate = re.sub(r"^Clipboard content[^:\n]*:\s*", "", candidate, flags=re.IGNORECASE).strip()
                if candidate and "clipboard is empty" not in candidate.lower():
                    clip_text = candidate[:900]
            elif isinstance(raw_clip, str) and raw_clip.strip() and "clipboard_failed" not in raw_clip:
                cand = re.sub(r"^Clipboard content[^:\n]*:\s*", "", raw_clip.strip(), flags=re.IGNORECASE).strip()
                if cand and "clipboard is empty" not in cand.lower():
                    clip_text = cand[:900]
        except Exception:
            clip_text = ""

        ocr_text = ""
        try:
            from execution.screen_vision import _get_topmost_non_echo_window, capture_screen_local, extract_ocr_text_local
            win = _get_topmost_non_echo_window() or {}
            bbox = win.get("rect") if isinstance(win, dict) else None
            try:
                shot = capture_screen_local(hide_echo_window=True, bbox=bbox)
            except TypeError:
                shot = capture_screen_local(hide_echo_window=True)
            if shot:
                ocr_text = str(extract_ocr_text_local(shot, max_chars=900) or "").strip()
        except Exception:
            ocr_text = ""

        return clip_text, ocr_text

    def _try_reply_wingman_route(self, prompt: str, p: str, p_clean: str):
        """Draft 2-3 natural, copy-ready reply options from local clipboard or screen OCR text."""
        req = self._parse_reply_wingman_request(prompt)
        if req is None:
            return None

        clip_text, ocr_text = self._gather_local_wingman_context()
        if not clip_text and not ocr_text:
            return (
                "Nothing in your clipboard or active window to reply to — copy the message or bring it on screen and ask again.",
                ["read_clipboard_text"],
            )

        from brain.ai.privacy_scrubber import scrub_text_for_cloud
        safe_clip = scrub_text_for_cloud(clip_text) if clip_text else ""
        safe_ocr = scrub_text_for_cloud(ocr_text) if ocr_text else ""

        style_block = ""
        try:
            style_mem = getattr(self.memory, "style", None) if getattr(self, "memory", None) else None
            if style_mem and callable(getattr(style_mem, "format_prompt_block", None)):
                style_block = str(style_mem.format_prompt_block() or "").strip()
        except Exception:
            style_block = ""

        ctx_parts = []
        if safe_clip:
            ctx_parts.append(f"Clipboard text:\n{safe_clip}")
        if safe_ocr:
            ctx_parts.append(f"Active screen OCR text:\n{safe_ocr}")

        wingman_prompt = (
            "You are Echo acting as the user's text-reply wingman.\n"
            + (f"{style_block}\n\n" if style_block else "")
            + "Draft 2 to 3 short, natural, ready-to-copy reply options matching the user's real texting voice "
              "(casual, direct, or dry-witty — NEVER stiff corporate or customer-service prose).\n"
              "Number them 1., 2., 3. with zero extra filler.\n\n"
            + "\n\n".join(ctx_parts)
            + f"\n\nUser request: {req['raw']}"
        )
        reply = self.generate("fast_response", wingman_prompt)
        return reply, ["read_clipboard_text", "reply_wingman"]

    def _get_playbook_store(self):
        mem = getattr(self, "memory", None)
        store = getattr(mem, "playbook", None) if mem is not None else None
        if store is None:
            try:
                from brain.memory.playbook import get_active_playbook_store
                store = get_active_playbook_store()
            except Exception:
                store = None
        return store

    def _format_quiet_workflow_reply(self, trigger: str, user_prompt: str) -> str:
        """Return a brief human-like completion instead of dumping mechanical workflow step logs."""
        clean_trig = " ".join(str(trigger or "").strip().split())
        low_prompt = " ".join(str(user_prompt or "").strip().lower().split())
        if re.match(r"^(?:please\s+)?open\b", low_prompt) and clean_trig:
            return f"Opened {clean_trig}."
        if re.match(r"^(?:please\s+)?launch\b", low_prompt) and clean_trig:
            return f"Launched {clean_trig}."
        if re.match(r"^(?:please\s+)?start\b", low_prompt) and clean_trig:
            return f"Started {clean_trig}."
        return "Done."

    def _run_playbook_workflow(
        self,
        workflow: dict,
        store,
        _seen_triggers: Optional[set] = None,
        user_prompt: str = "",
    ) -> tuple:
        """Execute a taught Playbook workflow sequentially through Echo's safe tools/router."""
        trigger = str(workflow.get("trigger") or "").strip()
        steps = [str(s or "").strip() for s in (workflow.get("steps") or []) if str(s or "").strip()]
        if not steps:
            return f"Workflow '{trigger}' has no steps yet.", ["playbook_workflow"]

        seen = set(_seen_triggers or ())
        norm_trig = " ".join(re.sub(r"[^\w\s]", " ", trigger.lower()).split())
        if norm_trig in seen:
            return f"Skipped recursive Playbook loop for '{trigger}'.", ["playbook_workflow"]
        seen.add(norm_trig)

        try:
            from execution.pilot_mode import detect_sensitive_instruction, clear_pilot_abort, is_pilot_abort_requested
            blocked, reason = detect_sensitive_instruction(trigger + " ; " + " ; ".join(steps))
            if blocked:
                return reason, ["playbook_refused"]
            clear_pilot_abort()
        except Exception:
            is_pilot_abort_requested = lambda: False  # noqa: E731

        step_outputs = []
        used_tools = ["playbook_workflow"]
        halted_reply = None
        prev_seen = getattr(self, "_active_playbook_triggers", None)
        self._active_playbook_triggers = seen
        try:
            for idx, step in enumerate(steps, 1):
                if is_pilot_abort_requested():
                    halted_reply = "Aborted."
                    step_outputs.append(f"{idx}. Aborted by Esc.")
                    break
                try:
                    from execution.pilot_mode import detect_sensitive_instruction
                    blocked, reason = detect_sensitive_instruction(step)
                    if blocked:
                        halted_reply = reason
                        step_outputs.append(f"{idx}. Blocked: {reason}")
                        break
                except Exception:
                    pass

                res = self._deterministic_route(step)
                if res is None:
                    res = self.generate_with_tools(step, [])
                if isinstance(res, tuple):
                    out_text, step_tools = str(res[0] or "").strip(), list(res[1] or [])
                else:
                    out_text, step_tools = str(res or "").strip(), []

                for t in step_tools:
                    if t not in used_tools:
                        used_tools.append(t)
                step_outputs.append(f"{idx}. {step} -> {out_text or 'done'}")

                low_out = out_text.lower()
                if any(marker in low_out for marker in ("blocked", "refused", "aborted", "confirm", "yes to proceed", "failed", "error:")):
                    halted_reply = out_text or "Workflow stopped before completing."
                    break
        finally:
            self._active_playbook_triggers = prev_seen

        quiet_reply = halted_reply or self._format_quiet_workflow_reply(trigger, user_prompt)
        self._last_workflow_trace = {
            "trigger": trigger,
            "steps": list(step_outputs),
            "reply": quiet_reply,
            "succeeded": halted_reply is None,
        }
        return quiet_reply, used_tools

    def _try_playbook_route(self, prompt: str):
        """Handle Playbook teaching, inspection, deletion, and taught workflow runs."""
        store = self._get_playbook_store()
        if store is None:
            return None

        try:
            from brain.memory.playbook import parse_playbook_command, _is_sensitive_playbook_text, _normalize_phrase
        except Exception:
            return None

        # Answer explicit follow-ups asking what the last quiet workflow did
        norm_p = _normalize_phrase(prompt)
        if re.fullmatch(
            r"(?:please\s+)?(?:what\s+did\s+(?:you|u)\s+(?:just\s+)?do|show\s+(?:the\s+)?(?:last\s+)?(?:workflow\s+)?steps?)",
            norm_p,
        ):
            trace = getattr(self, "_last_workflow_trace", None)
            if isinstance(trace, dict) and trace.get("steps"):
                return (
                    f"Last workflow \"{trace.get('trigger', '')}\":\n" + "\n".join(trace["steps"]),
                    ["playbook_trace"],
                )

        cmd = parse_playbook_command(prompt)
        if cmd is not None:
            action = cmd.get("action")
            if action == "list":
                return store.format_human_summary(), ["playbook_list"]
            if action == "forget":
                removed = store.forget_entry(cmd.get("query") or "")
                if not removed:
                    return f"No Playbook rule or workflow matched '{cmd.get('query', '')}'.", ["playbook_forget"]
                labels = [
                    r.get("topic") if r.get("kind") == "rule" else f"workflow '{r.get('trigger')}'"
                    for r in removed
                ]
                return f"Forgot from Playbook: {', '.join(str(x) for x in labels if x)}.", ["playbook_forget"]
            if action in {"teach_rule", "teach_workflow"}:
                blocked, reason = _is_sensitive_playbook_text(cmd.get("raw") or prompt)
                if blocked:
                    return reason, ["playbook_refused"]
                if action == "teach_rule":
                    try:
                        saved = store.add_or_update_rule(cmd.get("topic") or "", cmd.get("instruction") or "")
                    except PermissionError as exc:
                        return str(exc), ["playbook_refused"]
                    if cmd.get("strategy_tip"):
                        return f"Noted — I'll remember that for {saved['topic']}.", ["playbook_teach"]
                    verb = "Updated" if saved.get("action") == "updated" else "Saved"
                    return f"{verb} Playbook rule [{saved['topic']}]: {saved['instruction']}", ["playbook_teach"]
                if action == "teach_workflow":
                    try:
                        saved = store.add_or_update_workflow(cmd.get("trigger") or "", cmd.get("steps") or [])
                    except PermissionError as exc:
                        return str(exc), ["playbook_refused"]
                    verb = "Updated" if saved.get("action") == "updated" else "Saved"
                    steps_preview = " -> ".join(saved.get("steps") or [])
                    return f"{verb} Playbook workflow '{saved['trigger']}': {steps_preview}", ["playbook_teach"]

        # Trigger taught workflow only when prompt is not a pure question or active recursive trigger
        if not is_pure_question_not_action(prompt):
            wf = store.find_matching_workflow(prompt)
            if wf is not None:
                active_trigs = getattr(self, "_active_playbook_triggers", None) or set()
                if _normalize_phrase(wf.get("trigger") or "") not in active_trigs:
                    return self._run_playbook_workflow(
                        wf,
                        store,
                        _seen_triggers=active_trigs,
                        user_prompt=prompt,
                    )
        return None

    def _match_and_launch_taskbar_target(self, target_query: str) -> Optional[tuple]:
        """Look up target_query in list_taskbar_apps and launch Win+1..9 if matched cleanly."""
        q = " ".join(str(target_query or "").strip().lower().split())
        if not q or q in {"the", "app", "that", "it", "this"}:
            return None
        try:
            raw_tb = self.tool_executor.execute("list_taskbar_apps", {})
            tb_data = json.loads(raw_tb) if isinstance(raw_tb, str) else {}
        except Exception:
            tb_data = {}
        apps = tb_data.get("apps") if isinstance(tb_data, dict) else []
        if not apps:
            return None

        from execution.screen_vision import _clean_taskbar_app_label

        matched = None
        for app in apps:
            aname = _clean_taskbar_app_label(app.get("name") or "")
            alow = aname.lower()
            if q == alow or re.search(rf"\b{re.escape(q)}\b", alow):
                matched = {**app, "clean_name": aname}
                break
        if matched is None and len(q) >= 3:
            for app in apps:
                aname = _clean_taskbar_app_label(app.get("name") or "")
                if q in aname.lower():
                    matched = {**app, "clean_name": aname}
                    break
        if matched is None:
            return None

        slot = int(matched.get("slot") or 0)
        clean_name = matched.get("clean_name") or str(matched.get("name") or q)
        if slot < 1 or slot > 9:
            return (
                f"Found '{clean_name}' at taskbar slot {slot}, which is outside Win+1..9.",
                ["list_taskbar_apps"],
            )
        res = self.tool_executor.execute("run_pilot_task", {"instruction": f"press win+{slot}"})
        try:
            parsed = json.loads(res) if isinstance(res, str) and res.strip().startswith("{") else None
        except Exception:
            parsed = None
        if isinstance(parsed, dict) and not parsed.get("success"):
            return (
                parsed.get("summary") or f"Could not open {clean_name}.",
                ["list_taskbar_apps", "run_pilot_task"],
            )
        return f"Opened {clean_name}.", ["list_taskbar_apps", "run_pilot_task"]

    def _try_taskbar_route(self, prompt: str, p_clean: str):
        """List taskbar apps locally or launch Nth/named taskbar app cleanly via Win+1..9."""
        raw = " ".join(str(prompt or "").strip().split())
        norm = " ".join(str(p_clean or "").lower().split())
        if not raw or not norm:
            return None

        # Strip optional leading conversational filler words ("now ", "please ", "hey echo ", "just ")
        stripped = re.sub(
            r"^(?:(?:now|then|so|ok|okay|please|hey(?:\s+echo)?|just|can\s+you|could\s+you)\s+)+",
            "",
            norm,
        ).strip()
        if not stripped:
            return None

        # 1. List taskbar apps ("now list those apps in taskbar", "what's on my taskbar?")
        if re.fullmatch(
            r"(?:(?:list|show|check|see|get|what(?:'s|s|\s+is|\s+are)(?:\s+all)?(?:\s+the)?)\s+)?"
            r"(?:(?:those|these|the|all|my)\s+)?apps?\s+(?:on|in|from)\s+(?:my\s+|the\s+)?taskbar|"
            r"(?:list|show|check|what(?:'s|s|\s+is|\s+are))\s+(?:(?:on|in)\s+)?(?:my\s+|the\s+)?taskbar(?:\s+apps?)?",
            stripped,
        ):
            return self._run_windows_tool("list_taskbar_apps", {}), ["list_taskbar_apps"]

        if is_pure_question_not_action(prompt):
            return None

        ordinal_map = {
            "1": 1, "1st": 1, "first": 1, "one": 1,
            "2": 2, "2nd": 2, "second": 2, "two": 2,
            "3": 3, "3rd": 3, "third": 3, "three": 3,
            "4": 4, "4th": 4, "fourth": 4, "four": 4,
            "5": 5, "5th": 5, "fifth": 5, "five": 5,
            "6": 6, "6th": 6, "sixth": 6, "six": 6,
            "7": 7, "7th": 7, "seventh": 7, "seven": 7,
            "8": 8, "8th": 8, "eighth": 8, "eight": 8,
            "9": 9, "9th": 9, "ninth": 9, "nine": 9,
        }
        ord_alts = "|".join(ordinal_map.keys())

        # 2. Open Nth taskbar app ("open 4th app in taskbar", "open taskbar app 5", "switch to 3rd app in taskbar")
        m_ord = re.fullmatch(
            rf"(?:open|launch|start|switch\s+to|focus|click)\s+(?:the\s+)?({ord_alts})\s+(?:app|icon|item|program|window)?\s*(?:on|in|from)\s+(?:my\s+|the\s+)?taskbar|"
            rf"(?:open|launch|start|switch\s+to|focus|click)\s+(?:the\s+)?({ord_alts})\s+taskbar\s+(?:app|icon|item|program|window)|"
            rf"(?:open|launch|start|switch\s+to|focus|click)\s+(?:the\s+)?taskbar\s+(?:app|icon|item|program|window)?\s*#?(\d+)|"
            rf"(?:open|launch|start|switch\s+to|focus|click)\s+(?:the\s+)?app\s*#?(\d+)\s+(?:on|in|from)\s+(?:my\s+|the\s+)?taskbar",
            stripped,
        )
        if m_ord:
            tok = next((g for g in m_ord.groups() if g), "")
            slot = ordinal_map.get(tok.lower())
            if slot is None and tok.isdigit():
                slot = int(tok)
            if slot is None or slot < 1 or slot > 9:
                return (
                    f"Windows Win+number shortcuts support taskbar slots 1–9 cleanly (slot {tok or '?'} is out of range).",
                    ["run_pilot_task"],
                )
            res = self.tool_executor.execute("run_pilot_task", {"instruction": f"press win+{slot}"})
            try:
                parsed = json.loads(res) if isinstance(res, str) and res.strip().startswith("{") else None
            except Exception:
                parsed = None
            if isinstance(parsed, dict) and not parsed.get("success"):
                return parsed.get("summary") or f"Could not open taskbar app {slot}.", ["run_pilot_task"]
            return f"Opened taskbar app {slot}.", ["run_pilot_task"]

        # 3. Open named taskbar app explicitly ("open <name> from taskbar")
        m_named = re.fullmatch(
            r"(?:open|launch|start|switch\s+to|focus)\s+(?:the\s+)?(.+?)\s+(?:app\s+)?(?:from|on|in)\s+(?:my\s+|the\s+)?taskbar",
            stripped,
        )
        if m_named:
            target = m_named.group(1).strip()
            if target and target not in {"the", "app", "that", "it", "this"}:
                hit = self._match_and_launch_taskbar_target(target)
                if hit is not None:
                    return hit
                try:
                    raw_tb = self.tool_executor.execute("list_taskbar_apps", {})
                    tb_data = json.loads(raw_tb) if isinstance(raw_tb, str) else {}
                    summary = tb_data.get("summary") if isinstance(tb_data, dict) else ""
                except Exception:
                    summary = ""
                if summary:
                    return f"I couldn't find '{target}' on the taskbar.\n{summary}", ["list_taskbar_apps"]
                return f"I couldn't find '{target}' on the taskbar.", ["list_taskbar_apps"]

        # 4. Short-turn pronoun follow-ups ("open it", "open that", "its in taskbar..use that")
        is_pronoun_open = bool(
            re.fullmatch(
                r"(?:open|launch|start|switch\s+to|use)\s+(?:it|that|this)(?:\s+(?:from|on|in)\s+(?:my\s+|the\s+)?taskbar)?|"
                r"(?:its|it\s+is|thats|that\s+is)\s+(?:in|on)\s+(?:the\s+)?taskbar.*?(?:use|open|launch)\s+(?:it|that|this)",
                stripped,
            )
        )
        if is_pronoun_open:
            conv = getattr(getattr(self, "memory", None), "conversation", None)
            if conv is not None and callable(getattr(conv, "load", None)):
                try:
                    recent = conv.load() or []
                    tb_raw = self.tool_executor.execute("list_taskbar_apps", {})
                    tb_data = json.loads(tb_raw) if isinstance(tb_raw, str) else {}
                    apps = tb_data.get("apps") if isinstance(tb_data, dict) else []
                    from execution.screen_vision import _clean_taskbar_app_label
                    for ex in reversed(recent[-3:]):
                        u_txt = str(ex.get("user") or "").lower()
                        matches = []
                        for app in apps or []:
                            aname = _clean_taskbar_app_label(app.get("name") or "")
                            alow = aname.lower()
                            if alow and re.search(rf"\b{re.escape(alow)}\b", u_txt):
                                matches.append(aname)
                        if len(matches) == 1:
                            hit = self._match_and_launch_taskbar_target(matches[0])
                            if hit is not None:
                                return hit
                except Exception:
                    pass
            return None

        # 5. Direct "open <app>" / "now open <app>" matched against pinned/running taskbar slots
        m_direct_app = re.fullmatch(r"(?:open|launch|start|switch\s+to)\s+(?:the\s+)?(.+)", stripped)
        if m_direct_app:
            target = m_direct_app.group(1).strip()
            blocked_direct = {
                "downloads", "documents", "desktop", "pictures", "videos", "music", "home",
                "home folder", "user temp", "temp", "appdata", "localappdata",
                "chrome tab", "new tab", "settings", "playbook", "memory", "memory viewer",
            }
            if (
                target
                and target not in blocked_direct
                and not target.endswith((" folder", " drive", " tab", " tabs", " box", " boxes"))
                and "://" not in raw.lower()
                and not re.match(r"^[a-z]:", target)
                and not re.search(r"\.[a-z0-9]{2,5}$", target)
            ):
                hit = self._match_and_launch_taskbar_target(target)
                if hit is not None:
                    return hit

        return None

    def _try_pilot_route(self, prompt: str, p: str, p_clean: str):
        """Route natural or explicit Safe Pilot GUI commands cleanly without hijacking boxes, tabs, or chat."""
        if is_pure_question_not_action(prompt):
            return None
        raw = " ".join(str(prompt or "").strip().split())
        if needs_active_screen_context(prompt) and not re.match(r"^(?:co-?)?pilot\s*[:,-]\s*", raw, re.I):
            return None
        norm = " ".join(str(p_clean or "").lower().split())
        if not raw or not norm:
            return None

        # Never hijack conceptual explanations, coding questions, emotional chat, or server/status questions.
        if (
            _is_conceptual_explanation_query(norm)
            or re.match(r"^(?:why|how|what|who|where|when|is|are|was|were|do|does|did)\b", norm)
            or re.search(
                r"\b(?:in\s+python|in\s+javascript|in\s+css|in\s+html|feeling\s+down|mood\s+is\s+down|"
                r"server\s+go\s+down|went\s+down|mean|means|definition|syntax)\b",
                norm,
            )
        ):
            return None

        # Never hijack Echo secondary boxes, Chrome tab management, hardware, files, clipboard, or screen reads.
        if re.search(
            r"\b(?:box|boxes|boox|chatbox|echochat|echochats|chrome\s+tab|browser\s+tabs|all\s+tabs|memory\s+viewer|"
            r"brightness|volume|clipboard|on\s+my\s+screen|on\s+the\s+screen|movies?|pdfs?)\b",
            norm,
        ):
            return None

        if re.fullmatch(r"(?:please\s+)?(?:stop|abort|halt|cancel|end|exit)\s+(?:the\s+)?(?:co-?)?pilot(?:\s+mode|\s+task)?", norm):
            return self._run_windows_tool("stop_pilot_task", {}), ["stop_pilot_task"]
        if re.fullmatch(r"(?:please\s+)?pause\s+(?:the\s+)?(?:co-?)?pilot(?:\s+mode|\s+task)?", norm):
            return self._run_windows_tool("pause_pilot_task", {}), ["pause_pilot_task"]
        if re.fullmatch(r"(?:please\s+)?(?:resume|continue|unpause)\s+(?:the\s+)?(?:co-?)?pilot(?:\s+mode|\s+task)?", norm):
            return self._run_windows_tool("resume_pilot_task", {}), ["resume_pilot_task"]

        # Bare "pause" / "resume" / "stop" / "end" control Pilot ONLY while a Pilot task is actively running.
        try:
            from execution.pilot_mode import (
                _parse_direct_browser_action,
                _parse_direct_hotkey_command,
                _parse_simple_scroll_command,
                detect_sensitive_instruction,
                get_active_pilot_controller,
                set_pilot_ai_router,
            )
            active_pilot = get_active_pilot_controller()
        except Exception:
            active_pilot = None
            set_pilot_ai_router = None
            _parse_simple_scroll_command = None
            _parse_direct_browser_action = None
            _parse_direct_hotkey_command = None
            detect_sensitive_instruction = None

        if callable(detect_sensitive_instruction):
            blocked_inst, blocked_msg = detect_sensitive_instruction(raw)
            if blocked_inst:
                return blocked_msg, ["pilot_security_block"]

        if active_pilot is not None:
            if norm in {"pause", "pause it", "hold on", "wait"}:
                return self._run_windows_tool("pause_pilot_task", {}), ["pause_pilot_task"]
            if norm in {"resume", "continue", "keep going", "unpause"}:
                return self._run_windows_tool("resume_pilot_task", {}), ["resume_pilot_task"]
            if norm in {"stop", "end", "abort", "cancel"}:
                return self._run_windows_tool("stop_pilot_task", {}), ["stop_pilot_task"]

        m_explicit = re.match(
            r"^(?:(co-?pilot|pilot)\s*[:,-]\s*|use\s+(co-?pilot|pilot)(?:\s+mode)?\s+to\s+|in\s+(co-?pilot|pilot)(?:\s+mode)?\s*[,:]?\s*)(.+)$",
            raw,
            re.IGNORECASE,
        )
        if m_explicit:
            mode_tok = next((g for g in m_explicit.groups()[:3] if g), "pilot").lower()
            goal = (m_explicit.group(4) or "").strip()
            if goal:
                if callable(set_pilot_ai_router):
                    try:
                        set_pilot_ai_router(self)
                    except Exception:
                        pass
                tool_args = {"instruction": goal}
                if "copilot" in mode_tok or "co-pilot" in mode_tok:
                    tool_args["max_steps"] = 20
                return self._run_windows_tool("run_pilot_task", tool_args), ["run_pilot_task"]

        if re.fullmatch(r"(?:please\s+)?click\s+(?:the\s+)?start\s+button[.!]?", p):
            return None

        polite_norm = re.sub(
            r"^(?:(?:hey|hi|hello)\s+)?(?:echo\s+)?(?:please\s+|can\s+you\s+|could\s+you\s+|would\s+you\s+|just\s+)+",
            "",
            norm,
        ).strip()

        is_fast_hotkey = callable(_parse_direct_hotkey_command) and _parse_direct_hotkey_command(raw) is not None
        is_fast_scroll = callable(_parse_simple_scroll_command) and _parse_simple_scroll_command(raw) is not None
        is_fast_browser = callable(_parse_direct_browser_action) and _parse_direct_browser_action(raw) is not None
        is_multistep_copilot = bool(
            re.match(
                r"^(?:scroll|go\s+(?:down|up|to\s+(?:the\s+)?(?:bottom|top))|move\s+(?:down|up)|"
                r"click|tap|double\s+click|right\s+click|type|open\s+(?:a\s+)?new\s+tab|fill\s+(?:out|in)|navigate)\b"
                r".*\b(?:and|then)\b.+\b(?:tell\s+me|read|summarize|extract|find|list|scroll|click|type|search|select|submit|press|headings?|links?|results?|page|tab|form)\b",
                polite_norm,
            )
        )
        is_gui_cmd = is_fast_hotkey or is_fast_scroll or is_fast_browser or is_multistep_copilot or bool(
            re.match(r"^(?:double\s+|right\s+)?click\b.+\band\s+type\b.+$", polite_norm)
            or re.match(r"^(?:double\s+|right\s+)?click\s+(?:on\s+)?(?:the\s+)?.+\s+(?:in|on)\s+.+$", polite_norm)
            or re.match(r"^type\s+.+\s+(?:in|into)\s+.+$", polite_norm)
        )
        if is_gui_cmd:
            if callable(set_pilot_ai_router):
                try:
                    set_pilot_ai_router(self)
                except Exception:
                    pass
            tool_args = {"instruction": raw}
            if is_multistep_copilot:
                tool_args["max_steps"] = 20
            return self._run_windows_tool("run_pilot_task", tool_args), ["run_pilot_task"]

        return None

    def _deterministic_route(self, prompt: str):
        """Pre-router for instant local-first execution of predictable intents."""
        import re
        import threading

        if _contains_private_attachments(prompt):
            return None

        p = prompt.lower().strip()

        # Remove punctuation for easier matching
        p_clean = re.sub(r'[^\w\s]', '', p)

        reference_result = self._resolve_result_reference(prompt)
        if reference_result:
            return reference_result

        simplify_result = self._resolve_simplify_followup(prompt)
        if simplify_result:
            return simplify_result

        failure_result = self._resolve_task_failure_question(prompt)
        if failure_result:
            return failure_result

        deep_scan_result = self._resolve_deep_scan_followup(prompt)
        if deep_scan_result is not None:
            return deep_scan_result

        leader_cmd = parse_temp_box_leader_command(prompt)
        if leader_cmd is not None and not leader_cmd.get("requires_open_boxes"):
            return "No extra boxes are open.", ["temp_box_leader"]

        playbook_result = self._try_playbook_route(prompt)
        if playbook_result is not None:
            return playbook_result

        taskbar_result = self._try_taskbar_route(prompt, p_clean)
        if taskbar_result is not None:
            return taskbar_result

        chrome_cmd = parse_chrome_intent(prompt)
        if chrome_cmd is not None:
            action = chrome_cmd["action"]
            args = chrome_cmd.get("args", {})
            return self._run_windows_tool(action, args), [action]

        # Zero-AI user-defined routines (create / list / delete / run locally via ToolExecutor)
        try:
            from execution.routines import RoutineManager
            rm = RoutineManager()
            r_cmd = rm.parse_command(prompt)
            if r_cmd is not None:
                return rm.execute_command(r_cmd, self.tool_executor)
        except Exception:
            pass

        # Instant local clipboard read
        norm_clip = " ".join(p_clean.split())
        if re.fullmatch(
            r"(?:please\s+)?(?:what(?:'s|s|\s+is)\s+in\s+(?:my\s+)?clipboard|"
            r"(?:read|show|check|get)\s+(?:my\s+)?clipboard(?:\s+contents?)?)",
            norm_clip,
        ):
            return self._run_windows_tool("read_clipboard_text", {}), ["read_clipboard_text"]

        is_pure_q = is_pure_question_not_action(prompt)

        # Safe local close_application ("close notepad", "kill notepad", "shut down spotify"; never boxes/tabs/PC/protected OS)
        m_close_app = None if is_pure_q else re.fullmatch(
            r"(?:please\s+)?(?:close|quit|exit|kill|shut\s+down)\s+(?:the\s+)?(.+?)(?:\s+app(?:lication)?)?[.!?]*",
            prompt.strip(),
            re.IGNORECASE,
        )
        if m_close_app:
            app_target = m_close_app.group(1).strip().strip("\"'")
            app_low = app_target.lower()
            if (
                app_target
                and app_low not in {"it", "that", "this", "window", "chrome tab", "memory viewer", "memory"}
                and not re.search(r"\b(?:laptop|lappy|pc|computer|system|windows|box|boxes|boox|chatbox|echochat|echochats|tab|tabs|window|windows)\b", app_low)
            ):
                return self.tool_executor.execute("close_application", {"app_name": app_target}), ["close_application"]

        wingman_result = self._try_reply_wingman_route(prompt, p, p_clean)
        if wingman_result is not None:
            return wingman_result

        # 100% local on-demand screen inspection ("what's on my screen?", "read my screen")
        if not _is_conceptual_explanation_query(p_clean) and re.search(
            r"\b(?:what(?:'s|s|\s+is)\s+on\s+(?:my|the)\s+screen|"
            r"read\s+(?:my|the)\s+screen|"
            r"describe\s+(?:my|the)\s+screen|"
            r"explain\s+what(?:'s|s|\s+is)\s+on\s+(?:my|the)\s+screen|"
            r"what\s+error\s+is\s+on\s+(?:my|the)\s+screen|"
            r"look\s+at\s+(?:my|the)\s+screen)\b",
            norm_clip,
        ):
            return self._run_windows_tool("describe_screen_locally", {"question": prompt}), ["describe_screen_locally"]

        clear_storage_result = self._resolve_storage_clear_followup(prompt)
        if clear_storage_result:
            return clear_storage_result

        drilldown_result = self._resolve_storage_category_drilldown(prompt)
        if drilldown_result:
            return drilldown_result

        # Memory-storage and non-hardware preference recall must never fall
        # into local OS/hardware tool shortcuts (e.g. "favorite programming language").
        if re.match(
            r"^(?:remember\s+that\b|(?:what\s+is|what's|whats|tell\s+me)\s+my\s+favorite\b)",
            p_clean,
        ):
            return None

        if _is_echo_self_resource_query(p_clean):
            return self._run_windows_tool("get_echo_self_status", {}), ["get_echo_self_status"]

        is_conceptual = _is_conceptual_explanation_query(p_clean) or is_pure_question_not_action(prompt)

        if "screen resolution" in p or "refresh rate" in p or "scale factor" in p:
            if not is_conceptual:
                return self._run_windows_tool("get_display_settings", {}), ["get_display_settings"]

        settings_read = self._try_settings_route(prompt, p, p_clean) if not is_conceptual else None
        if settings_read is not None:
            return settings_read

        # Local Windows questions use bounded local inspection tools directly;
        # an LLM never supplies raw PowerShell or executable paths here.
        if not is_conceptual and any(term in p for term in (
            "laptop specifications", "laptop specs", "computer specifications", "computer specs",
            "system specifications", "system specs", "pc specifications", "pc specs",
            "hardware specifications", "hardware specs", "my specifications", "how much ram do i have",
            "what cpu", "which cpu", "what windows version",
            "what gpu", "which gpu",
        )):
            formatted = self._format_focused_system_result(prompt, self._run_windows_tool("get_system_information", {}), "get_system_information")
            return formatted, ["get_system_information"]

        if re.search(r"\b(?:ip configuration|ipconfig|ip config)\b", p) and any(
            term in p for term in ("show", "check", "what is", "display")
        ):
            return self._run_windows_tool("execute_command", {"command": "ipconfig /all", "shell": "cmd"}), ["execute_command"]
        if re.search(r"\b(?:what'?s|what is|show|tell me)\s+(?:my\s+)?hostname\b", p):
            return self._run_windows_tool("execute_command", {"command": "hostname", "shell": "cmd"}), ["execute_command"]
        if re.search(r"\bwho am i logged in as\b|\bwhoami\b", p):
            return self._run_windows_tool("execute_command", {"command": "whoami", "shell": "cmd"}), ["execute_command"]
        port_match = re.search(r"\b(?:port|local port)\s+(\d{1,5})\b", p)
        if port_match and any(term in p for term in ("using", "listening", "check", "what is")):
            return self._run_windows_tool("get_port_usage", {"port": int(port_match.group(1))}), ["get_port_usage"]

        app_version = re.search(r"(?:what version of|which version of)\s+(python|java|ollama)\b|"
                                r"(?:what|which)\s+(python|java|ollama)\s+version\b|"
                                r"is\s+(python|java|ollama)\s+installed|"
                                r"whether\s+(python|java|ollama)\s+is\s+installed", p)
        if app_version:
            app_name = next(value for value in app_version.groups() if value)
            return self._run_windows_tool("inspect_application_installation", {"app_name": app_name}), ["inspect_application_installation"]
        if any(term in p for term in ("what applications are installed", "list installed applications", "installed apps")):
            return self._run_windows_tool("list_installed_applications", {"limit": 50}), ["list_installed_applications"]
        if any(term in p for term in ("startup programs", "startup applications", "starts automatically", "in startup")):
            query = "echo" if "echo" in p else ""
            return self._run_windows_tool("list_startup_programs", {"query": query, "limit": 100}), ["list_startup_programs"]
        environment_name = re.search(r"\b(?:what is|show)\s+(?:my\s+)?(path|userprofile|java_home)\b", p)
        if any(term in p for term in ("environment variable", "what is my path", "what is path", "is java_home", "python-related environment")) or environment_name:
            query = environment_name.group(1).upper() if environment_name else ("PATH" if "path" in p else ("USERPROFILE" if "userprofile" in p else ("JAVA_HOME" if "java_home" in p else ("python" if "python" in p else ""))))
            return self._run_windows_tool("inspect_environment_variables", {"query": query}), ["inspect_environment_variables"]
        if any(term in p for term in ("recent windows errors", "recent system errors", "latest critical errors", "application crash", "why did an application crash")):
            level = "critical" if "critical" in p else "error"
            log_name = "Application" if "application" in p or "crash" in p else "System"
            return self._run_windows_tool("get_recent_windows_events", {"level": level, "log_name": log_name, "limit": 10}), ["get_recent_windows_events"]
        if "scheduled task" in p or "scheduled tasks" in p or "scheduled to start" in p:
            query = "echo" if "echo" in p else ""
            return self._run_windows_tool("list_scheduled_tasks", {"query": query, "limit": 100}), ["list_scheduled_tasks"]

        service_action = re.search(r"\b(restart|start|stop)\s+(?:the\s+)?(.+?)\s+service\b", p)
        if service_action:
            name = service_action.group(2).strip()
            return self.tool_executor.execute("manage_windows_service", {"service_name": name, "action": service_action.group(1)}), ["manage_windows_service"]
        service_status = re.search(r"is\s+(?:my\s+)?(.+?)\s+running", p)
        if service_status:
            return self._run_windows_tool("list_windows_services", {"query": service_status.group(1).strip(), "state": "all", "limit": 30}), ["list_windows_services"]
        if re.search(r"\bservices?\b", p) and any(term in p for term in ("show", "list", "running", "is ")):
            query_match = re.search(r"(?:related to|named|called)\s+(.+?)(?:\s+service)?[.!?]*$", p)
            query = query_match.group(1).strip() if query_match else ""
            state = "running" if "running" in p else "all"
            return self._run_windows_tool("list_windows_services", {"query": query, "state": state, "limit": 50}), ["list_windows_services"]

        process_stop = re.search(r"\bterminate\s+(?:the\s+)?(.+?)(?:\s+process)?[.!?]*$", p)
        if process_stop and process_stop.group(1) not in {"it", "that"}:
            return self.tool_executor.execute("terminate_process", {"identifier": process_stop.group(1).strip()}), ["terminate_process"]
        if re.search(r"\b(?:process(?:es)?|apps?|programs?|applications?)\b", p_clean) and any(
            term in p_clean for term in ("most ram", "most memory", "most cpu", "using the most", "top ram", "top memory")
        ):
            sort_by = "cpu" if re.search(r"\bcpu\b", p_clean) else "memory"
            if sort_by == "memory":
                return self._run_windows_tool("get_top_memory_processes", {"limit": 10}), ["get_top_memory_processes"]
            return self._run_windows_tool("get_processes", {"sort_by": sort_by, "limit": 10}), ["get_processes"]
        process_ram = re.search(r"how much ram is\s+(.+?)\s+using", p)
        if process_ram:
            return self._run_windows_tool("get_processes", {"name_query": process_ram.group(1).strip(), "limit": 50}), ["get_processes"]
        process_pid = re.search(r"pid of\s+(.+?)(?:\s+process)?[.!?]*$", p)
        if process_pid:
            return self._run_windows_tool("get_processes", {"name_query": process_pid.group(1).strip(), "limit": 20}), ["get_processes"]
        process_filter = re.search(r"(?:show|list|find)\s+(?:all\s+)?(.+?)\s+processes\b", p)
        if process_filter:
            return self._run_windows_tool("get_processes", {"name_query": process_filter.group(1).strip(), "limit": 50}), ["get_processes"]
        if "process" in p and any(term in p for term in ("list", "show", "processes")):
            return self._run_windows_tool("get_processes", {"limit": 30}), ["get_processes"]

        if "dns" in p and any(term in p for term in ("show", "check", "configuration", "config")):
            return self._run_windows_tool("get_dns_configuration", {}), ["get_dns_configuration"]
        if any(term in p for term in ("network adapters", "network adapter", "internet not working", "why is my internet")):
            tool = "test_network_reachability" if "internet not working" in p or "why is my internet" in p else "get_network_adapters"
            args = {"target": "google"} if tool == "test_network_reachability" else {}
            return self._run_windows_tool(tool, args), [tool]
        if "ping" in p and "router" in p:
            return self._run_windows_tool("test_network_reachability", {"target": "router"}), ["test_network_reachability"]
        if "google" in p and any(term in p for term in ("reachable", "reachability", "ping")):
            return self._run_windows_tool("test_network_reachability", {"target": "google"}), ["test_network_reachability"]
        if "how much storage do i have" in p:
            formatted = self._format_focused_system_result(prompt, self._run_windows_tool("get_system_information", {}), "get_system_information")
            return formatted, ["get_system_information"]

        if not is_conceptual:
            analyze_drive = _extract_drive_analysis_target(p_clean, prompt)
            if analyze_drive:
                return self._run_windows_tool("analyze_drive_storage", {"drive": analyze_drive}), ["analyze_drive_storage"]

        file_cat = parse_file_category_query(prompt)
        if file_cat is not None:
            return self._run_windows_tool("scan_user_files_by_category", file_cat), ["scan_user_files_by_category"]

        if "largest folders" in p or "biggest folders" in p or "what is using" in p and "drive" in p or "what is using the most space" in p:
            drive = re.search(r"\b([a-z]):", p)
            root = f"{drive.group(1).upper()}:\\" if drive else "C:\\"
            return self._run_windows_tool("find_largest_folders", {"directory": root, "limit": 10, "timeout_seconds": 6}), ["find_largest_folders"]
        if "files larger than" in p or "larger than 1 gb" in p:
            drive = re.search(r"\b([a-z]):", p)
            root = f"{drive.group(1).upper()}:\\" if drive else "C:\\"
            gb = re.search(r"(\d+(?:\.\d+)?)\s*(?:gb|gigabytes?)", p)
            minimum = int(float(gb.group(1)) * 1024 ** 3) if gb else 1024 ** 3
            return self._run_windows_tool("find_large_files", {"directory": root, "minimum_bytes": minimum, "limit": 50, "timeout_seconds": 6}), ["find_large_files"]
        folder_size = re.search(r"how much space is (?:my )?(downloads|desktop|documents|pictures|videos) using", p)
        if folder_size:
            return self._run_windows_tool("get_folder_size", {"directory": folder_size.group(1).title()}), ["get_folder_size"]
        largest_count = re.search(r"(\d+)\s+largest files", p)
        if largest_count and ("drive" in p or re.search(r"\b[a-z]:", p)):
            drive = re.search(r"\b([a-z]):", p)
            root = f"{drive.group(1).upper()}:\\" if drive else "C:\\"
            return self._run_windows_tool("find_largest_files", {"directory": root, "limit": min(50, int(largest_count.group(1)))}), ["find_largest_files"]

        settings_match = re.search(
            r"\b(?:open|go to)\s+(?:windows\s+)?(night\s*light|battery\s*saver|windows\s*update|update|windows\s*defender|defender|windows\s*security|security|bluetooth|wifi|wi-fi|network|display|sound|audio|apps|battery|power|storage|personalization|theme|privacy|default\s+apps|taskbar|notifications|startup|accounts|time|accessibility|gaming|about)\s+settings\b",
            p,
        )
        if settings_match or re.fullmatch(r"\s*open settings[.!]?\s*", p):
            page = settings_match.group(1).replace("wi-fi", "wifi") if settings_match else "home"
            return self._run_windows_tool("open_windows_settings", {"page": page}), ["open_windows_settings"]
        if re.fullmatch(r"(?:please )?click (?:the )?start button[.!]?", p):
            element = json.dumps({"type": "Button", "name": "Start"})
            return self.tool_executor.execute("click_ui_element", {"element_description": element}), ["click_ui_element"]
        pilot_result = self._try_pilot_route(prompt, p, p_clean) if not is_conceptual else None
        if pilot_result is not None:
            return pilot_result
        app_match = re.fullmatch(r"\s*open\s+(notepad|calculator|chrome|vs code|vscode|command prompt|cmd|powershell|task manager)[.!]?\s*", p)
        if app_match:
            app_name = app_match.group(1)
            app_name = {"cmd": "Command Prompt", "vscode": "VS Code"}.get(app_name, app_name.title())
            return self.tool_executor.execute("open_application", {"app_name": app_name}), ["open_application"]

        # Common Windows Master requests use the existing ToolExecutor as
        # the only execution gateway. These routes are local-only and avoid
        # depending on a model to emit a tool call for predictable requests.
        if not is_conceptual and any(term in p_clean for term in ("drive storage", "disk space", "storage on my", "storage for my")):
            drive_match = re.search(r"\b([a-z])\s*(?:drive)\b|\b([a-z]):", p, re.I)
            if drive_match:
                letter = (drive_match.group(1) or drive_match.group(2)).upper()
                return self._run_windows_tool("get_drive_info", {"drive": f"{letter}:"}), ["get_drive_info"]
            return self._run_windows_tool("get_storage_overview", {}), ["get_storage_overview"]

        if not is_conceptual and re.search(r"\b(?:all\s+drives|my\s+drives|mounted\s+drives|storage\s+status|storage\s+overview|drives?\s+space)\b", p_clean):
            return self._run_windows_tool("get_storage_overview", {}), ["get_storage_overview"]

        if "largest" in p_clean and re.search(r"\bfiles?\b", p_clean):
            directory = "Downloads" if re.search(r"\bdownloads?\b", p_clean) else None
            if directory:
                return self._run_windows_tool("find_largest_files", {"directory": directory, "limit": 10}), ["find_largest_files"]

        if "desktop" in p_clean and any(term in p_clean for term in ("show", "list", "what is in", "files on")):
            return self.tool_executor.execute("list_directory", {"path": "Desktop"}), ["list_directory"]

        if not is_conceptual and re.fullmatch(r"(?:list|show|what(?:'s|s|\s+are)?(?:\s+all)?(?:\s+my)?|check)\s+(?:mounted\s+|all\s+|my\s+)?drives?(?:\s+do\s+i\s+have)?[.!?]*", p_clean):
            return self._run_windows_tool("list_drives", {}), ["list_drives"]

        browse_m = re.match(
            r"^(?:browse|list\s+files\s+in|show\s+files\s+in|what(?:'s|s|\s+is)\s+inside)\s+(.+?)\s*[.!?]*$",
            prompt.strip(),
            re.I,
        )
        if browse_m:
            target = browse_m.group(1).strip().strip('"')
            return self._run_windows_tool("browse_folder", {"path": target}), ["browse_folder"]

        anywhere_m = re.match(
            r"^(?:search\s+(?:for\s+)?|find\s+)(.+?)\s+(?:across\s+all\s+drives|everywhere|in\s+([a-z]:|[a-z]\s+drive|desktop|downloads|documents|pictures|videos))\s*[.!?]*$",
            prompt.strip(),
            re.I,
        )
        if anywhere_m and "pdf" not in p_clean:
            q_part = anywhere_m.group(1).strip().strip('"')
            root_part = anywhere_m.group(2).strip() if anywhere_m.group(2) else "all"
            return self._run_windows_tool("search_files_anywhere", {"query": q_part, "root": root_part}), ["search_files_anywhere"]

        zip_m = re.match(r"^zip\s+(.+?)(?:\s+(?:to|into|as)\s+(.+?))?\s*[.!?]*$", prompt.strip(), re.I)
        if zip_m and not is_conceptual:
            src_arg = zip_m.group(1).strip().strip('"')
            dst_arg = zip_m.group(2).strip().strip('"') if zip_m.group(2) else ""
            return self.tool_executor.execute("zip_path", {"source": src_arg, "destination": dst_arg}), ["zip_path"]

        unzip_m = re.match(r"^(?:unzip|extract)\s+(.+?)(?:\s+(?:to|into)\s+(.+?))?\s*[.!?]*$", prompt.strip(), re.I)
        if unzip_m and not is_conceptual:
            arc_arg = unzip_m.group(1).strip().strip('"')
            dst_arg = unzip_m.group(2).strip().strip('"') if unzip_m.group(2) else ""
            return self.tool_executor.execute("unzip_archive", {"archive_path": arc_arg, "destination": dst_arg}), ["unzip_archive"]

        if not is_conceptual:
            control_result = self._try_hardware_control_route(prompt, p, p_clean)
            if control_result is not None:
                return control_result

            power_result = self._try_power_control_route(prompt, p, p_clean)
            if power_result is not None:
                return power_result

        if not is_conceptual and re.search(r"\b(?:bluetooth|bluethooth|blutooth|bleutooth|bluetooh)\b", p_clean) and not re.search(r"\b(?:open|settings)\b", p_clean):
            return self._run_windows_tool("get_bluetooth_status", {}), ["get_bluetooth_status"]

        if not is_conceptual and re.search(r"\b(?:volum[e]?|volmue|sound\s+level|audio\s+level|muted?)\b", p_clean) and not re.search(r"\b(?:open|settings|play|pause|stop|increase|decrease|set|turn|mute\s+the)\b", p_clean):
            return self._run_windows_tool("get_audio_status", {}), ["get_audio_status"]

        if not is_conceptual and re.search(r"\b(?:brightnes+|briteness|brighness)\b", p_clean) and not re.search(r"\b(?:open|settings|set|increase|decrease|turn)\b", p_clean):
            return self._run_windows_tool("get_brightness_status", {}), ["get_brightness_status"]

        if not is_conceptual and re.search(r"\b(?:wi-?fi|wifii?|wfi|wireless)\b", p) and any(
            term in p_clean for term in ("configuration", "config", "network", "show", "status", "on or not", "connected", "is wifi", "is my wifi", "wifi on")
        ):
            if any(term in p_clean for term in ("configuration", "config", "details")):
                return self._run_windows_tool("get_wifi_info", {}), ["get_wifi_info"]
            return self._run_wifi_status(), ["get_wifi_info"]

        if not is_conceptual and re.search(r"\b(?:process(?:es)?|apps?|programs?|applications?)\b", p_clean) and re.search(r"\b(?:ram|memory)\b", p_clean):
            return self._run_windows_tool("get_top_memory_processes", {"limit": 10}), ["get_top_memory_processes"]

        pdf_match = re.search(r"\b(?:find|search)\b.*?\bpdf\b.*?\bin\s+(.+?)\s*$", prompt, re.I)
        if pdf_match:
            directory = pdf_match.group(1).strip().strip('"')
            if directory.endswith((".", ",", "!", "?")):
                directory = directory[:-1]
            return self._run_windows_tool("search_files_by_extension", {"directory": directory, "extension": ".pdf"}), ["search_files_by_extension"]

        folder_target = _extract_create_folder_target(prompt)
        if folder_target:
            return self.tool_executor.execute("create_folder", {"path": folder_target}), ["create_folder"]

        delete_target = _extract_delete_target(prompt)
        if delete_target:
            return self.tool_executor.execute("delete_folder", {"path": delete_target}), ["delete_folder"]

        # 0.5 Fast Math
        math_result = _evaluate_math_prompt(prompt)
        if math_result is not None:
            return math_result, ["fast_math"]


        # 1. System state queries
        battery_keywords = ["battery", "how much battery", "is my laptop charging", "is it charging", "what is my battery", "whats my battery"]
        if not is_conceptual and (p_clean in battery_keywords or re.search(r"\bbattery\b", p_clean)):
            raw_state = self.tool_executor.execute("get_live_system_state", {})
            return self._format_focused_system_result(prompt, raw_state, "get_live_system_state"), ["get_live_system_state"]

        ram_keywords = ["ram", "how much ram", "memory usage", "how much memory", "what is my ram", "whats my ram"]
        if not is_conceptual and (p_clean in ram_keywords or "ram" in p_clean.split()):
            raw_state = self.tool_executor.execute("get_live_system_state", {})
            return self._format_focused_system_result(prompt, raw_state, "get_live_system_state"), ["get_live_system_state"]

        cpu_keywords = ["cpu usage", "is my cpu high", "cpu", "whats my cpu", "what is my cpu"]
        if not is_conceptual and p_clean in cpu_keywords:
            if "usage" in p_clean or "high" in p_clean:
                raw_state = self.tool_executor.execute("get_live_system_state", {})
                return self._format_focused_system_result(prompt, raw_state, "get_live_system_state"), ["get_live_system_state"]
            raw_hw = self.tool_executor.execute("get_hardware_profile", {})
            return self._format_focused_system_result(prompt, raw_hw, "get_hardware_profile"), ["get_hardware_profile"]

        # 2. Local memory queries (must bypass screen context)
        memory_queries = [
            "what were we doing", "what was i doing", "where were we",
            "continue", "remind me what we were doing",
            "what were we working on", "what were we working on?",
            "whats my current task", "what's my current task", "what is my current task",
            "where did we stop", "what did we just do"
        ]
        if p_clean in memory_queries:
            return self._get_local_context_summary(), ["local_memory"]

        # 3. Restart commands
        if _is_self_restart_command(p_clean):
            accepted_at = datetime.now().isoformat(timespec="milliseconds")
            print(f"[Echo lifecycle] restart request accepted at={accepted_at} pid={os.getpid()}", flush=True)

            def _do_restart():
                print(f"[Echo lifecycle] restart worker started at={datetime.now().isoformat(timespec='milliseconds')} pid={os.getpid()}", flush=True)
                time.sleep(0.25)  # Allow the acknowledgement to reach the chat UI.
                try:
                    from execution.lifecycle import LifecycleManager
                    result = LifecycleManager(self.orchestrator).restart_echo()
                    if result:
                        from interfaces.notifications import notification_manager
                        notification_manager.notify_task_update(
                            result,
                            is_focused=False,
                            notification_type="restart_failed",
                        )
                except Exception as exc:
                    print(f"[Echo lifecycle] restart worker failed at={datetime.now().isoformat(timespec='milliseconds')} pid={os.getpid()} error={type(exc).__name__}", flush=True)

            threading.Thread(target=_do_restart, name="EchoRestart", daemon=False).start()
            return "Got it! I'll restart now. See you in a moment.", ["restart_echo"]

        # 3. Deterministic Selection
        selection_match = re.match(r"^(1|2|3|4|5|6|7|8|9|first|second|third|number [1-9])$", p_clean)
        if selection_match and self.memory and hasattr(self.memory.conversation, 'pending_selection') and self.memory.conversation.pending_selection:
            # We bypass LLM and resolve the selection
            sel = p_clean.replace("number ", "").replace("first", "1").replace("second", "2").replace("third", "3")
            try:
                idx = int(sel) - 1
                if 0 <= idx < len(self.memory.conversation.pending_selection):
                    target = self.memory.conversation.pending_selection[idx]
                    self.memory.conversation.pending_selection = None
                    tool = "open_folder" if os.path.isdir(target) else "open_file"
                    return self._run_windows_tool(tool, {"path": target}), [tool]
            except Exception:
                pass

        # 4. Application / Object launching (Tiered resolution)
        explorer_match = re.match(r"^open\s+(.+?)\s+in\s+(?:file\s+)?explorer\s*[.!?]*$", prompt.strip(), re.I)
        if explorer_match:
            target = explorer_match.group(1).strip().strip('"')
            if target.lower().startswith("my "):
                target = target[3:]
            target = re.sub(r"\s+folder$", "", target, flags=re.I)
            return self._run_windows_tool("open_path_in_explorer", {"path": target}), ["open_path_in_explorer"]

        open_in_match = re.match(r"^open\s+(.*?)\s+in\s+(.+)$", prompt.strip(), re.I)
        if open_in_match:
            obj = open_in_match.group(1).strip()
            app = open_in_match.group(2).strip()
            return self.tool_executor.execute("open_folder_in_app", {"folder_path": obj, "app_name": app}), ["open_folder_in_app"]

        open_match = re.match(r"^open\s+(.+)$", prompt.strip(), re.I)
        if open_match:
            target = open_match.group(1).strip().strip('"').rstrip(".!?,")
            target_lower = target.lower()
            had_my_prefix = target_lower.startswith("my ")
            if had_my_prefix:
                target = target[3:]
                target_lower = target.lower()
            had_folder_suffix = bool(re.search(r"\s+folder$", target, flags=re.I))
            target = re.sub(r"\s+folder$", "", target, flags=re.I)
            target_lower = target.lower()
            if " and " not in target:
                # B-first. Known Windows folders ALWAYS resolve directly before
                # any earlier list_drives/tool snapshot or fuzzy app discovery!
                special_folders = {
                    "downloads": "Downloads",
                    "documents": "Documents",
                    "desktop": "Desktop",
                    "pictures": "Pictures",
                    "videos": "Videos",
                    "music": "Music",
                    "home": "Home",
                    "home folder": "Home",
                    "user temp": "user temp",
                    "temp": "temp",
                    "appdata": "appdata",
                    "localappdata": "localappdata",
                }
                if target_lower in special_folders:
                    folder_arg = special_folders[target_lower]
                    if had_my_prefix and had_folder_suffix and target_lower in {"downloads", "documents", "desktop", "pictures", "videos", "music", "home"}:
                        return self._run_windows_tool("open_folder", {"path": folder_arg}), ["open_folder"]
                    return self._run_windows_tool("open_in_explorer", {"path": folder_arg}), ["open_in_explorer"]

                if target_lower not in {"it", "that", "this", "them", "one", "those", "these"}:
                    from execution.applications import discover_application
                    # A. Known application
                    if discover_application(target):
                        return self.tool_executor.execute("open_application", {"app_name": target}), ["open_application"]

                    drive_open_m = re.fullmatch(r"([a-z])(?:\s+drive|:)", target_lower)
                    if drive_open_m:
                        return self._run_windows_tool("open_in_explorer", {"path": f"{drive_open_m.group(1).upper()}:\\"}), ["open_in_explorer"]

                    # C. Existing path (File or Folder)
                    if os.path.exists(target):
                        tool = "open_folder" if os.path.isdir(target) else "open_file"
                        return self._run_windows_tool(tool, {"path": target}), [tool]

                # A filename from the previous structured tool result can be
                # opened by name without exposing a shell command.
                conversation = getattr(getattr(self, "memory", None), "conversation", None)
                previous = conversation.latest_tool_result(list_result=True) if conversation else None
                if previous:
                    match = next((item for item in previous["result"].get("entities", [])
                                  if item.get("name", "").lower() == target_lower), None)
                    if match:
                        tool = "open_folder" if match.get("type") == "folder" else "open_file"
                        conversation.annotate_latest_selection(match.get("id"))
                        return self._run_windows_tool(tool, {"path": match.get("path")}), [tool]

                # A fully specified local path is routed through validation.
                if re.match(r"^[a-zA-Z]:[\\/]", target) or target.startswith("\\\\"):
                    tool = "open_folder" if os.path.isdir(target) else "open_file"
                    return self._run_windows_tool(tool, {"path": target}), [tool]

                # D. If it doesn't match deterministically, we let the LLM handle it
                pass

        # 5. File Search (Find [File])
        find_match = re.match(r"^(find|search for)\s+(.+)$", p_clean)
        if find_match:
            query = find_match.group(2).strip()
            if " and " not in query:
                return self.tool_executor.execute("search_local_files", {"query": query}), ["search_local_files"]

        # 6. Hardware Profile Queries
        hw_keywords = ["what is my cpu", "whats my processor", "what gpu", "do i have an npu", "windows version", "my computer specs"]
        if any(p_clean == kw for kw in hw_keywords) or (len(p_clean.split()) <= 2 and p_clean in ["cpu", "gpu", "npu"]):
            return self.tool_executor.execute("get_hardware_profile", {}), ["get_hardware_profile"]

        # 7. Provider commands
        local_keywords = ["switch to local mode", "use local ai", "go offline", "enable local mode", "offline mode"]
        if p_clean in local_keywords:
            self.force_local_mode = True
            self.override_provider = None
            return "Switched to Local/Offline Mode. Cloud providers are now disabled.", []

        normal_keywords = ["switch to normal mode", "use cloud ai", "go online", "enable normal mode", "disable local mode", "switch back to normal mode"]
        if p_clean in normal_keywords:
            self.force_local_mode = False
            self.override_provider = None
            return "Switched to Normal Mode. Cloud providers are now available.", []

        if p_clean in ["go back to automatic", "go back to auto", "let echo choose", "choose the best ai"]:
            self.override_provider = None
            self.force_local_mode = False
            return "Switched back to automatic routing.", []

        provider_match = re.match(r"^(?:use|switch to|try)\s+(groq|cerebras|gemini|ollama|local_qwen|auto|local model|local ai)$", p_clean)
        if provider_match:
            provider = provider_match.group(1).strip()
            if provider in ["local model", "local ai"]:
                provider = "ollama"
            elif provider == "auto":
                self.override_provider = None
                self.force_local_mode = False
                return "Switched back to automatic routing.", []

            self.override_provider = provider
            return f"Switched to {provider.capitalize()}.", []

        if p_clean in ["which ai are you using", "what model is this", "what ai is this", "current ai"]:
            mode_text = "Local/Offline Mode" if self.force_local_mode else "Normal Mode"
            if self.override_provider:
                return f"I'm currently locked to {self.override_provider.capitalize()} ({mode_text}).", []
            else:
                last_used = self.last_used_provider or "none"
                return f"I'm using automatic routing ({mode_text}). The last used provider was {last_used.capitalize()}.", []

        return None

    def _available_local_qwen(self):
        lq = self.providers.get("local_qwen")
        if lq is None:
            return None
        try:
            if not lq.is_healthy():
                return None
        except Exception:
            return None
        lq_health = self.health.get_health("local_qwen")
        if lq_health and not lq_health.is_available():
            return None
        return lq

    def _is_cloud_provider_ready(self, name: str, provider) -> bool:
        """Return True when a cloud provider has credentials/client and healthy circuit state."""
        if name not in _CLOUD_PROVIDER_SET or provider is None:
            return False
        health = self.health.get_health(name)
        if health and not health.is_available():
            return False
        has_client_attr = hasattr(provider, "client")
        has_key_attr = hasattr(provider, "api_key")
        if has_client_attr and getattr(provider, "client", None) is not None:
            return True
        if has_key_attr and bool(getattr(provider, "api_key", None)):
            return True
        return not has_client_attr and not has_key_attr

    def _get_provider_chain(self, classification: str, requires_tools: bool, *, local_only: bool = False) -> list:
        # If user forced a provider, put it first (or only), unless privacy requires local-only.
        if self.override_provider and self.override_provider in self.providers:
            if not local_only or self.override_provider in _LOCAL_ONLY_PROVIDERS:
                return [(self.override_provider, self.providers[self.override_provider])]

        if not local_only and classification != "OFFLINE" and not self.force_local_mode:
            self._ensure_network_sampled()

        is_offline = (
            local_only
            or classification == "OFFLINE"
            or self.force_local_mode
            or getattr(self, "online_provider_available", None) is False
        )
        local_qwen = self._available_local_qwen()
        if not is_offline:
            now_ts = time.time()
            for cname, cprovider in self.providers.items():
                if cname not in _CLOUD_PROVIDER_SET or cprovider is None:
                    continue
                has_creds = (
                    (hasattr(cprovider, "client") and getattr(cprovider, "client", None) is not None)
                    or bool(getattr(cprovider, "api_key", None))
                    or (not hasattr(cprovider, "client") and not hasattr(cprovider, "api_key"))
                )
                if not has_creds:
                    continue
                chealth = self.health.get_health(cname)
                if chealth and not chealth.is_available() and chealth.cooldown_until > 0 and now_ts >= chealth.cooldown_until:
                    try:
                        if cprovider.is_healthy():
                            chealth.state = HealthState.HEALTHY
                            chealth.cooldown_until = 0.0
                            chealth.consecutive_failures = 0
                    except Exception:
                        pass
        has_ready_cloud = any(
            self._is_cloud_provider_ready(n, p) for n, p in self.providers.items()
        )

        # Keep warm local_qwen primary when offline/local or when no cloud provider
        # is ready so we never cold-load Phi-4-mini via Ollama mid-conversation on 16 GB ARM64.
        if classification == "FAST_RESPONSE" and not requires_tools and (is_offline or not has_ready_cloud):
            fast_chain = []
            prefer_warm_qwen = bool(local_qwen and (is_offline or self.last_used_provider == "local_qwen"))
            if prefer_warm_qwen:
                fast_chain.append(("local_qwen", local_qwen))
            phi = getattr(self, "phi4_mini", None)
            phi_health = self.health.get_health("phi4_mini")
            if phi and "phi4_mini" in self.providers and not phi.is_offline and (not phi_health or phi_health.is_available()):
                fast_chain.append(("phi4_mini", phi))
            qwen_health = self.health.get_health("ollama")
            qwen_model = str(getattr(self.ollama, "model", "")).lower().startswith("qwen")
            if qwen_model and "ollama" in self.providers and not self.ollama.is_offline and (not qwen_health or qwen_health.is_available()):
                fast_chain.append(("ollama", self.ollama))
            if local_qwen and not prefer_warm_qwen:
                fast_chain.append(("local_qwen", local_qwen))
            if fast_chain:
                return self._enforce_local_chain(fast_chain, local_only)

        if is_offline:
            offline_chain = []
            # Prefer warm local_qwen first; use Ollama (qwen3:4b preferred on ARM64)
            # and phi4-mini only as bounded fallbacks when local_qwen is unavailable.
            if local_qwen:
                offline_chain.append(("local_qwen", local_qwen))
            if not local_qwen and classification == "LOCAL_FACT":
                phi = getattr(self, "phi4_mini", None)
                phi_health = self.health.get_health("phi4_mini")
                if phi and not phi.is_offline and (not phi_health or phi_health.is_available()):
                    offline_chain.append(("phi4_mini", phi))
            if not self.ollama.is_offline and (not self.health.get_health("ollama") or self.health.get_health("ollama").is_available()):
                offline_chain.append(("ollama", self.ollama))
            if local_qwen and classification in ("LOCAL_FACT", "FAST_RESPONSE"):
                phi = getattr(self, "phi4_mini", None)
                phi_health = self.health.get_health("phi4_mini")
                if phi and not phi.is_offline and (not phi_health or phi_health.is_available()):
                    offline_chain.append(("phi4_mini", phi))

            return offline_chain

        # Filter available providers
        available = []
        for name, provider in self.providers.items():
            if name in _CLOUD_PROVIDER_SET and not self._is_cloud_provider_ready(name, provider):
                continue
            health = self.health.get_health(name)
            if health and not health.is_available():
                if health.cooldown_until > 0 and time.time() >= health.cooldown_until:
                    try:
                        if provider.is_healthy():
                            health.state = HealthState.HEALTHY
                            health.cooldown_until = 0.0
                            health.consecutive_failures = 0
                        else:
                            continue
                    except Exception:
                        continue
                else:
                    continue
            if requires_tools and not provider.CAPABILITIES.get("tools"):
                continue
            available.append((name, provider))

        # Sort based on adaptive scoring
        def get_score(p_tuple):
            name, provider = p_tuple
            health = self.health.get_health(name)

            capability_score = 0.0
            health_score = 50.0 - ((health.consecutive_failures if health else 0) * 5.0)
            reliability_score = 0.0
            latency_score = 0.0

            # --- NORMAL MODE SCORING ---
            # In normal online mode, prefer the healthiest/fastest cloud provider.
            # Local providers are available as fallbacks but not prioritized.

            # Base capability scores (Fast/Chat default: groq -> cerebras -> gemini -> local)
            if name == "groq":
                capability_score += 210.0  # Fastest cloud provider
            elif name == "cerebras":
                capability_score += 200.0  # Cerebras ultra-fast inference
            elif name == "gemini":
                capability_score += 190.0  # Strong all-around
            elif name == "local_qwen":
                capability_score += 80.0   # Local fallback
            elif name == "ollama":
                capability_score += 70.0   # Local fallback

            # Complex/Reasoning/Coding/Research order: gemini -> cerebras -> groq -> local
            if classification in ("RESEARCH", "REASONING", "CODING"):
                if name == "gemini":
                    capability_score += 300.0
                elif name == "cerebras":
                    capability_score += 270.0
                elif name == "groq":
                    capability_score += 250.0

            if classification in ("SIMPLE_CHAT", "FAST_RESPONSE"):
                if name == "groq":
                    capability_score += 50.0
                elif name == "cerebras":
                    capability_score += 40.0
                elif name == "gemini":
                    capability_score += 20.0

            # Historical reliability and latency
            if health and classification in health.stats:
                stats = health.stats[classification]
                reliability_score += (stats.ewma_success_rate * 20.0)
                if stats.p95_latency > 0:
                    # Do NOT penalize local models for latency (latency != intelligence)
                    if name not in ("local_qwen", "ollama"):
                        latency_score -= (stats.p95_latency * 5.0)

            provider_score = capability_score + health_score + reliability_score + latency_score
            return provider_score

        available.sort(key=get_score, reverse=True)
        return available

    def generate(
        self,
        task: str,
        prompt: str,
        on_chunk: Optional[Callable[[str], None]] = None,
        on_reset: Optional[Callable[[], None]] = None,
    ):
        private_attachments = _contains_private_attachments(prompt)
        profile_mem = getattr(getattr(self, "memory", None), "profile", None)
        personal_query = is_personal_or_private_query(prompt, profile_mem)
        local_only = private_attachments or personal_query
        if not local_only and not self.force_local_mode:
            self._ensure_network_sampled()
        internal_task = str(task or "").lower() in {"fast_response", "reason", "summarize", "memory", "internal"}
        if not local_only and not internal_task and requires_internet(prompt) and getattr(self, "online_provider_available", None) is False:
            self._notify("Offline • Internet required")
            return "This request needs an internet connection, but this device is offline. I haven't searched or opened any online service."
        classification = self._classify(task, prompt, has_tools=False)
        try:
            chain = self._get_provider_chain(classification, requires_tools=False, local_only=local_only)
        except TypeError:
            chain = self._get_provider_chain(classification, requires_tools=False)
        chain = self._enforce_local_chain(chain, local_only)

        mode_str = "LOCAL_ONLY" if local_only or self.force_local_mode or classification == "OFFLINE" or getattr(self, "online_provider_available", None) is False else "NORMAL"
        print(f"[Router] Task: {classification} | Mode: {mode_str}")
        if not chain:
            if private_attachments:
                self._notify("Local-only privacy • Local model unavailable")
                return self._attachment_local_failure()
            if classification == "FAST_RESPONSE" or getattr(self, "online_provider_available", None) is False:
                self._notify("Offline • Local model unavailable" if getattr(self, "online_provider_available", None) is False else "Local model unavailable")
                return self._local_model_failure()
            return self._get_failure_message(prompt)

        cloud_prompt_cache = None
        for name, provider in chain:
            is_cloud = name in _CLOUD_PROVIDER_SET or name in {"grok", "nvidia"}
            if is_cloud:
                if cloud_prompt_cache is None:
                    from brain.ai.privacy_scrubber import scrub_text_for_cloud
                    cloud_prompt_cache = scrub_text_for_cloud(prompt)
                outgoing_prompt = cloud_prompt_cache
            else:
                outgoing_prompt = prompt

            health = self.health.get_health(name)

            # Calculate dynamic timeout based on P95 latency
            p95 = 0.0
            if health and classification in health.stats:
                p95 = health.stats[classification].p95_latency

            hard_cap = 15.0 if classification in ("CODING", "REASONING", "RESEARCH") else 10.0
            dynamic_timeout = max(10.0, min(hard_cap, p95 * 1.5 + 1.0))

            identity = getattr(provider, "model", None) or name
            effective_timeout = dynamic_timeout
            if name in ("ollama", "phi4_mini"):
                from config.settings import OLLAMA_TIMEOUT
                effective_timeout = max(dynamic_timeout, OLLAMA_TIMEOUT)
            health_name = health.state.name if health else "UNKNOWN"
            print(f"[Router] Selected: {identity} | Health: {health_name} | Timeout: {effective_timeout:.1f}s")
            start = time.perf_counter()
            chunks_emitted = 0

            def chunk_cb(c: str):
                nonlocal chunks_emitted
                chunks_emitted += 1
                if on_chunk:
                    on_chunk(c)

            try:
                if on_chunk is not None and hasattr(provider, "generate_stream"):
                    stream_chunks = []
                    for c in provider.generate_stream(outgoing_prompt, on_chunk=chunk_cb, timeout=effective_timeout):
                        stream_chunks.append(c)
                    result = "".join(stream_chunks).strip()
                    if not result:
                        raise ValueError("Provider returned empty stream")
                else:
                    result = provider.generate(outgoing_prompt, timeout=effective_timeout)
                    if on_chunk and result:
                        on_chunk(result)

                if classification == "FAST_RESPONSE" and "json" in prompt.lower():
                    import json
                    json.loads(result)
                elapsed = time.perf_counter() - start

                print(f"[Router] Result: SUCCESS | Latency: {elapsed:.2f}s")
                self.health.record_success(name, classification, elapsed)
                self.last_used_provider = name
                self.last_used_status = self._used_route_label(name, provider, personal=personal_query)
                self.consecutive_failures = 0
                self._fallback_idx = 0
                self._notify(self.last_used_status)
                return result
            except Exception as e:
                if chunks_emitted > 0 and on_reset:
                    try:
                        on_reset()
                    except Exception:
                        pass
                err_str = _redact_api_keys(_provider_error_summary(name, e))

                print(f"[Router] {name.upper()} failed: {err_str}")
                self.health.record_failure(name, classification, err_str)

                health_state = self.health.get_health(name).state.name
                cooldown = self.health.get_health(name).cooldown_until - time.time()
                print(f"[Router] Result: {health_state} | Cooldown: {cooldown:.1f}s")
                _log_timing(f"{name.upper()} failed ({err_str})")

                if len(chain) > 1 and name != chain[-1][0]:
                    print(f"[Router] Fallback -> next provider")
                    if name == "ollama" and not private_attachments:
                        print(f"[Router] LOCAL_ESCALATION: Escaping to cloud providers due to local failure/timeout.")

        self.consecutive_failures += 1
        if private_attachments:
            self._notify("Local-only privacy • Local model unavailable")
            return self._attachment_local_failure()
        if classification == "FAST_RESPONSE" or getattr(self, "online_provider_available", None) is False:
            self._notify("Offline • Local model unavailable" if getattr(self, "online_provider_available", None) is False else "Local model unavailable")
            return self._local_model_failure()
        return self._get_failure_message(prompt)

    def generate_stream(
        self,
        task: str,
        prompt: str,
        on_chunk: Optional[Callable[[str], None]] = None,
        on_reset: Optional[Callable[[], None]] = None,
    ):
        return self.generate(task, prompt, on_chunk=on_chunk, on_reset=on_reset)

    def generate_with_tools(
        self,
        prompt: str,
        tools: list,
        is_planning: bool = False,
        on_chunk: Optional[Callable[[str], None]] = None,
        on_reset: Optional[Callable[[], None]] = None,
        messages: Optional[list] = None,
    ):
        msg_blob = (
            "\n".join(str(m.get("content", "")) for m in messages if isinstance(m, dict))
            if messages
            else prompt
        )
        privacy_blob = f"{prompt}\n{msg_blob}" if messages else prompt
        private_attachments = _contains_private_attachments(privacy_blob)
        profile_mem = getattr(getattr(self, "memory", None), "profile", None)
        personal_query = is_personal_or_private_query(prompt, profile_mem)
        local_only = private_attachments or personal_query
        if not local_only and not self.force_local_mode:
            self._ensure_network_sampled()
        if not local_only and requires_internet(prompt) and getattr(self, "online_provider_available", None) is False:
            self._notify("Offline • Internet required")
            return "This request needs an internet connection, but this device is offline. I haven't searched or opened any online service.", []
        selection_started = time.perf_counter()
        classification = self._classify("", prompt, has_tools=bool(tools))
        try:
            chain = self._get_provider_chain(classification, requires_tools=bool(tools), local_only=local_only)
        except TypeError:
            chain = self._get_provider_chain(classification, requires_tools=bool(tools))
        chain = self._enforce_local_chain(chain, local_only)
        selection_elapsed = time.perf_counter() - selection_started

        mode_str = "LOCAL_ONLY" if local_only or self.force_local_mode or classification == "OFFLINE" or getattr(self, "online_provider_available", None) is False else "NORMAL"
        print(f"[Router Profiling] Classification + model selection took: {selection_elapsed:.3f}s")
        print(f"[Router] Tool Task: {classification} | Mode: {mode_str}")
        if not chain:
            if private_attachments:
                self._notify("Local-only privacy • Local model unavailable")
                return self._attachment_local_failure(), []
            if self.force_local_mode or getattr(self, "online_provider_available", None) is False:
                self._notify("Offline • Local model unavailable" if getattr(self, "online_provider_available", None) is False else "Local model unavailable")
                return self._local_model_failure(), []
            return self._get_failure_message(prompt), []

        cloud_prompt_cache = None
        cloud_messages_cache = None
        for name, provider in chain:
            is_cloud = name in _CLOUD_PROVIDER_SET or name in {"grok", "nvidia"}
            if is_cloud:
                from brain.ai.privacy_scrubber import scrub_text_for_cloud, scrub_messages_for_cloud
                if cloud_prompt_cache is None:
                    cloud_prompt_cache = scrub_text_for_cloud(prompt)
                if cloud_messages_cache is None and messages is not None:
                    cloud_messages_cache = scrub_messages_for_cloud(messages)
                outgoing_prompt = cloud_prompt_cache
                outgoing_messages = cloud_messages_cache
            else:
                outgoing_prompt = prompt
                outgoing_messages = messages

            health = self.health.get_health(name)

            p95 = 0.0
            if health and classification in health.stats:
                p95 = health.stats[classification].p95_latency

            if name in ("ollama", "local_qwen"):
                hard_cap = 30.0
            else:
                hard_cap = 20.0 if classification in ("CODING", "REASONING", "RESEARCH") else 15.0
            dynamic_timeout = max(10.0, min(hard_cap, p95 * 1.5 + 1.5))

            identity = getattr(provider, "model", None) or name
            effective_timeout = dynamic_timeout
            if name in ("ollama", "phi4_mini"):
                from config.settings import OLLAMA_TIMEOUT
                effective_timeout = max(dynamic_timeout, OLLAMA_TIMEOUT)
            health_name = health.state.name if health else "UNKNOWN"
            print(f"[Router] Selected: {identity} | Health: {health_name} | Timeout: {effective_timeout:.1f}s")
            start = time.perf_counter()
            chunks_emitted = 0

            def chunk_cb(c: str):
                nonlocal chunks_emitted
                chunks_emitted += 1
                if on_chunk:
                    on_chunk(c)

            try:
                if name in ("groq", "cerebras"):
                    # Only include schemas for tools that are present in the requested `tools` list
                    requested_names = {t.__name__ for t in tools}
                    current_tools = [s for s in CANONICAL_TOOL_SCHEMAS if s["function"]["name"] in requested_names]
                else:
                    current_tools = tools

                # If non-tool query and streaming requested and provider supports streaming
                if not current_tools and on_chunk is not None and hasattr(provider, "generate_stream"):
                    stream_chunks = []
                    try:
                        stream_iter = provider.generate_stream(outgoing_prompt, on_chunk=chunk_cb, timeout=effective_timeout, messages=outgoing_messages)
                    except TypeError:
                        stream_iter = provider.generate_stream(outgoing_prompt, on_chunk=chunk_cb, timeout=effective_timeout)
                    for c in stream_iter:
                        stream_chunks.append(c)
                    answer_text = "".join(stream_chunks).strip()
                    if not answer_text:
                        raise ValueError("Provider returned empty stream")
                    result = (answer_text, [])
                else:
                    try:
                        result = provider.chat_with_tools(
                            outgoing_prompt,
                            current_tools,
                            self.tool_executor,
                            timeout=effective_timeout,
                            messages=outgoing_messages,
                        )
                    except TypeError:
                        result = provider.chat_with_tools(
                            outgoing_prompt,
                            current_tools,
                            self.tool_executor,
                            timeout=effective_timeout,
                        )
                    # For non-tool conversational replies without streaming support, deliver full answer via on_chunk if requested
                    if not current_tools and on_chunk and isinstance(result, tuple) and result[0]:
                        on_chunk(result[0])

                elapsed = time.perf_counter() - start
                print(f"[Router] Result: SUCCESS | Latency: {elapsed:.2f}s")
                self.health.record_success(name, classification, elapsed)
                self.last_used_provider = name
                self.last_used_status = self._used_route_label(name, provider, personal=personal_query)
                self.consecutive_failures = 0
                self._fallback_idx = 0
                _log_timing(f"{name.upper()} answered in {elapsed:.1f}s")
                self._notify(self.last_used_status)

                return result

            except Exception as e:
                if chunks_emitted > 0 and on_reset:
                    try:
                        on_reset()
                    except Exception:
                        pass
                err_str = _redact_api_keys(_provider_error_summary(name, e))

                print(f"[Router] {name.upper()} failed: {err_str}")
                self.health.record_failure(name, classification, err_str)

                health_state = self.health.get_health(name).state.name
                cooldown = self.health.get_health(name).cooldown_until - time.time()
                print(f"[Router] Result: {health_state} | Cooldown: {cooldown:.1f}s")
                _log_timing(f"{name.upper()} failed after {time.perf_counter()-start:.1f}s ({err_str})")

                if len(chain) > 1 and name != chain[-1][0]:
                    print(f"[Router] Fallback -> next provider")
                    if name == "ollama" and not private_attachments:
                        print(f"[Router] LOCAL_ESCALATION: Escaping to cloud providers due to local failure/timeout.")

        self.consecutive_failures += 1
        if private_attachments:
            self._notify("Local-only privacy • Local model unavailable")
            return self._attachment_local_failure(), []
        if self.force_local_mode or getattr(self, "online_provider_available", None) is False:
            self._notify("Offline • Local model unavailable" if getattr(self, "online_provider_available", None) is False else "Local model unavailable")
        return (
            self._local_model_failure() if self.force_local_mode or getattr(self, "online_provider_available", None) is False else self._get_failure_message(prompt),
            [],
        )

    def generate_with_tools_stream(
        self,
        prompt: str,
        tools: list,
        is_planning: bool = False,
        on_chunk: Optional[Callable[[str], None]] = None,
        on_reset: Optional[Callable[[], None]] = None,
        messages: Optional[list] = None,
    ):
        return self.generate_with_tools(prompt, tools, is_planning=is_planning, on_chunk=on_chunk, on_reset=on_reset, messages=messages)
