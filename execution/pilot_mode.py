"""
execution/pilot_mode.py

Safe, bounded Windows GUI Pilot (Computer Use) for Echo.
Reads windows via UIA-first + Windows WinRT OCR fallback, blocks password/banking
contexts, requires explicit confirmation for high-risk actions, and enforces an
instant human override (double-Esc, physical mouse movement > 45 px, or STOP pill).
Adapted cleanly from OpenUltron's Pilot safety model (Apache License 2.0).
"""

from __future__ import annotations

import ctypes
import json
import math
import os
import re
import threading
import time
from typing import Any, Callable, Dict, List, Optional, Tuple


_HIGH_RISK_ELEMENT_RE = re.compile(
    r"\b(?:"
    r"send|submit|pay(?:\s+now)?|buy(?:\s+now)?|purchase|order|place\s+order|checkout|check\s+out|"
    r"post|publish|delete|remove|erase|confirm\s+purchase|uninstall|reset|"
    r"allow|grant|accept|agree|transfer"
    r")\b",
    re.IGNORECASE,
)

_RISKY_KEYS = frozenset({
    "alt+f4",
    "shift+delete",
    "ctrl+shift+delete",
    "delete",
    "ctrl+w",
    "ctrl+shift+w",
    "win+l",
})

_SENSITIVE_INSTRUCTION_RE = re.compile(
    r"\b(?:"
    r"credential\s+manager|password\s+manager|1password|bitwarden|keepass|lastpass|dashlane|"
    r"fill\s+(?:my\s+|the\s+)?(?:login|credentials?|password)|"
    r"(?:type|enter|input|autofill|submit)\s+(?:my\s+|the\s+)?(?:password|passcode|pin\s*code|cvv|cvc)|"
    r"uac|user\s+account\s+control|bank\s+login|online\s+banking|"
    r"credit\s+card|debit\s+card|cvv|cvc|checkout\s+payment"
    r")\b",
    re.IGNORECASE,
)


def detect_sensitive_instruction(instruction: str) -> Tuple[bool, str]:
    """Pre-action hard block for sensitive credentials, password managers, UAC, or payment instructions."""
    if _SENSITIVE_INSTRUCTION_RE.search(str(instruction or "")):
        return (
            True,
            "Blocked for your security: Echo Co-Pilot never opens credential/password managers, UAC, logins, or payment screens.",
        )
    return False, ""


_OUTBOUND_CONTEXT_RE = re.compile(
    r"\b(?:compose|reply|comment|message|tweet|post|email|checkout|payment|send)\b",
    re.IGNORECASE,
)

_PILOT_PLANNER_PROMPT = """You are Echo's Safe Windows GUI Pilot.
Choose the NEXT single safe step for the user's goal from the active window elements below.

Reply with ONE compact JSON object ONLY (no markdown, no explanation outside JSON):
- {{"action": "focus_window", "title_query": "<app or title>"}}
- {{"action": "click_element", "id": <int>, "button": "left", "clicks": 1}}
- {{"action": "type_text", "id": <int or null>, "text": "<string>"}}
- {{"action": "press_keys", "keys": "<e.g. enter | ctrl+t | ctrl+l | pagedown>"}}
- {{"action": "scroll", "direction": "down|up", "bursts": 4}}
- {{"action": "done", "summary": "<concise summary of completed result>"}}

Rules:
- Never repeat an action that already succeeded.
- Navigate only ONE clean URL per step (after Ctrl+L); never concatenate two URLs together.
- If the user's goal is satisfied, immediately return {{"action": "done", "summary": "..."}}.
- Reuse already-open windows first and only use element ids listed below.
- Never enter passwords, PINs, OTPs, or payment details.
{playbook_block}
USER GOAL: {instruction}
STEP: {step}/{max_steps}
COMPLETED STEPS SO FAR:
{history}
ACTIVE WINDOW: {window_title} ({app})
URL: {url}
ELEMENTS:
{elements_text}
"""


_ACTIVE_PILOT_LOCK = threading.Lock()
_ACTIVE_PILOT_CONTROLLER: Optional["PilotController"] = None
_PILOT_AI_ROUTER: Any = None
_UI_CALLBACKS_LOCK = threading.Lock()
_UI_CALLBACKS: Dict[str, Optional[Callable]] = {
    "on_status": None,
    "on_cursor": None,
    "on_hide": None,
    "on_finished": None,
    "on_abort": None,
    "on_checkpoint": None,
}


def set_pilot_ai_router(ai_router: Any) -> None:
    """Bind Echo's live AIRouter (with privacy_scrubber) for Pilot step planning."""
    global _PILOT_AI_ROUTER
    _PILOT_AI_ROUTER = ai_router


def set_pilot_ui_callbacks(
    *,
    on_status: Optional[Callable[[str], None]] = None,
    on_cursor: Optional[Callable[[int, int], None]] = None,
    on_hide: Optional[Callable[[], None]] = None,
    on_finished: Optional[Callable[[str], None]] = None,
    on_abort: Optional[Callable[[], None]] = None,
    on_checkpoint: Optional[Callable[[str], None]] = None,
) -> None:
    """Register Qt GUI-thread-safe overlay callbacks controlled by EchoUIController."""
    with _UI_CALLBACKS_LOCK:
        _UI_CALLBACKS["on_status"] = on_status
        _UI_CALLBACKS["on_cursor"] = on_cursor
        _UI_CALLBACKS["on_hide"] = on_hide
        _UI_CALLBACKS["on_finished"] = on_finished
        _UI_CALLBACKS["on_abort"] = on_abort
        _UI_CALLBACKS["on_checkpoint"] = on_checkpoint


def get_active_pilot_controller() -> Optional["PilotController"]:
    with _ACTIVE_PILOT_LOCK:
        return _ACTIVE_PILOT_CONTROLLER


def stop_active_pilot(reason: str = "Stopped by user.") -> bool:
    """Trigger immediate abort on any running Pilot session (< 150 ms)."""
    ctrl = get_active_pilot_controller()
    if ctrl is None:
        return False
    ctrl.stop(reason=reason)
    return True


def pause_active_pilot() -> bool:
    """Pause the active Pilot session, if any."""
    ctrl = get_active_pilot_controller()
    if ctrl is None:
        return False
    return ctrl.pause()


def resume_active_pilot() -> bool:
    """Resume the paused Pilot session, if any."""
    ctrl = get_active_pilot_controller()
    if ctrl is None:
        return False
    return ctrl.resume()


def toggle_pause_active_pilot() -> Optional[bool]:
    """Toggle pause on the active Pilot session. Returns new pause bool or None if inactive."""
    ctrl = get_active_pilot_controller()
    if ctrl is None:
        return None
    return ctrl.toggle_pause()


def _get_cursor_pos_win() -> Tuple[int, int]:
    if os.name != "nt":
        return (0, 0)
    try:
        pt = (ctypes.c_long * 2)()
        ctypes.windll.user32.GetCursorPos(pt)
        return (int(pt[0]), int(pt[1]))
    except Exception:
        return (0, 0)


def _esc_async_state_win() -> int:
    if os.name != "nt":
        return 0
    try:
        return int(ctypes.windll.user32.GetAsyncKeyState(0x1B))
    except Exception:
        return 0


class PilotSafetyMonitor:
    """Instant human-override watcher: aborts immediately on single Esc, unexpected cursor delta > 45 px, or End pill."""

    def __init__(
        self,
        *,
        mouse_threshold_px: float = 45.0,
        double_esc_window_s: float = 0.6,
        poll_interval_s: float = 0.025,
        on_abort: Optional[Callable[[], None]] = None,
    ):
        self.abort_event = threading.Event()
        self.abort_reason = ""
        self.mouse_threshold_px = float(mouse_threshold_px)
        self.double_esc_window_s = float(double_esc_window_s)
        self.poll_interval_s = float(poll_interval_s)
        self.expected_cursor: Optional[Tuple[int, int]] = None
        self._pilot_moving = False
        self._paused = False
        self._on_abort = on_abort
        self._esc_presses: List[float] = []
        self._esc_was_down = False
        self._stop_polling = threading.Event()
        self._thread: Optional[threading.Thread] = None
        self._lock = threading.Lock()

    def set_on_abort(self, cb: Optional[Callable[[], None]]) -> None:
        with self._lock:
            self._on_abort = cb

    def set_paused(self, paused: bool, cursor_pos: Optional[Tuple[int, int]] = None) -> None:
        """Suspend mouse-move kill checks while paused and re-sync cursor position on resume."""
        with self._lock:
            self._paused = bool(paused)
            if not self._paused:
                if cursor_pos is not None:
                    self.expected_cursor = (int(cursor_pos[0]), int(cursor_pos[1]))
                elif self.expected_cursor is not None and self._thread is not None and self._thread.is_alive():
                    cx, cy = _get_cursor_pos_win()
                    self.expected_cursor = (cx, cy)

    def trigger_abort(self, reason: str) -> None:
        with self._lock:
            if not self.abort_reason:
                self.abort_reason = str(reason or "Stopped by user.")
            self.abort_event.set()
            local_cb = self._on_abort
        with _UI_CALLBACKS_LOCK:
            global_cb = _UI_CALLBACKS.get("on_abort")
        seen = set()
        for cb in (local_cb, global_cb):
            if callable(cb) and id(cb) not in seen:
                seen.add(id(cb))
                try:
                    cb()
                except Exception:
                    pass

    def mark_expected_cursor(self, x: int, y: int) -> None:
        with self._lock:
            self.expected_cursor = (int(x), int(y))

    def record_pilot_cursor(self, x: int, y: int) -> None:
        """Record Pilot's intentional cursor target before/after moves so Pilot never self-aborts."""
        self.mark_expected_cursor(x, y)

    def begin_pilot_move(self) -> None:
        with self._lock:
            self._pilot_moving = True

    def end_pilot_move(self, x: int, y: int) -> None:
        with self._lock:
            self.expected_cursor = (int(x), int(y))
            self._pilot_moving = False

    def poll_once(
        self,
        *,
        now: Optional[float] = None,
        esc_state: Optional[int] = None,
        cursor_pos: Optional[Tuple[int, int]] = None,
    ) -> bool:
        """Single deterministic kill-switch evaluation tick. Returns True if aborted."""
        if self.abort_event.is_set():
            return True

        # 1. Single-Esc kill switch (active even while Pilot is paused)
        raw_esc = _esc_async_state_win() if esc_state is None else int(esc_state)
        is_down = bool(raw_esc & 0x8000)
        pressed_since_last = bool(raw_esc & 0x0001)
        if is_down or pressed_since_last:
            self.trigger_abort("Stopped: Esc pressed.")
            return True
        self._esc_was_down = is_down

        # 2. Physical human mouse movement check (> 45 px away from Pilot's expected cursor), skipped while paused
        with self._lock:
            moving = self._pilot_moving
            exp = self.expected_cursor
            paused = self._paused
        if not paused and not moving and exp is not None:
            cx, cy = _get_cursor_pos_win() if cursor_pos is None else (int(cursor_pos[0]), int(cursor_pos[1]))
            dist = math.hypot(cx - exp[0], cy - exp[1])
            if dist > self.mouse_threshold_px:
                self.trigger_abort("Stopped: Human mouse movement detected.")
                return True

        return False

    def start(self) -> None:
        if self._thread is not None and self._thread.is_alive():
            return
        # Flush stale pre-run Esc latch cleanly so an old Esc press never aborts a fresh run
        _esc_async_state_win()
        self._esc_was_down = False
        self._esc_presses.clear()
        self._stop_polling.clear()
        self._thread = threading.Thread(target=self._run_loop, name="EchoPilotSafety", daemon=True)
        self._thread.start()

    def _run_loop(self) -> None:
        while not self._stop_polling.is_set() and not self.abort_event.is_set():
            try:
                self.poll_once()
            except Exception:
                pass
            time.sleep(self.poll_interval_s)

    def stop(self) -> None:
        self._stop_polling.set()
        if self._thread is not None and self._thread.is_alive() and threading.current_thread() is not self._thread:
            self._thread.join(timeout=0.3)


def is_high_risk_pilot_action(
    action: str,
    *,
    element: Optional[Dict[str, Any]] = None,
    window_title: str = "",
    keys: str = "",
) -> Tuple[bool, str]:
    """Identify actions requiring explicit user confirmation before executing."""
    act = str(action or "").lower().strip()
    el_name = str((element or {}).get("name") or "").strip()
    win = str(window_title or "")

    if act == "click_element" and el_name and _HIGH_RISK_ELEMENT_RE.search(el_name):
        return True, f"Confirmation required before clicking '{el_name}'."

    if act == "press_keys":
        norm_k = "+".join(part.strip().lower() for part in str(keys or "").split("+") if part.strip())
        if norm_k in _RISKY_KEYS:
            return True, f"Confirmation required before pressing '{norm_k}'."
        if norm_k in {"enter", "return", "ctrl+enter", "ctrl+return"}:
            if _OUTBOUND_CONTEXT_RE.search(win) or _HIGH_RISK_ELEMENT_RE.search(el_name):
                return True, f"Confirmation required before submitting with '{norm_k}'."

    return False, ""


def _parse_planner_action(raw_text: str) -> Optional[Dict[str, Any]]:
    text = str(raw_text or "").strip()
    if not text:
        return None
    # Strip optional markdown code fences
    text = re.sub(r"^```(?:json)?\s*|\s*```$", "", text, flags=re.IGNORECASE | re.DOTALL).strip()
    try:
        obj = json.loads(text)
        if isinstance(obj, dict) and obj.get("action"):
            return obj
    except ValueError:
        pass
    m = re.search(r"\{.*\}", text, flags=re.DOTALL)
    if m:
        try:
            obj = json.loads(m.group(0))
            if isinstance(obj, dict) and obj.get("action"):
                return obj
        except ValueError:
            pass
    return None


def _default_focus_window(title_query: str) -> bool:
    if os.name != "nt":
        return False
    try:
        from execution.pilot_screen import focus_target_window
        return bool(focus_target_window(app_query=title_query))
    except Exception:
        return False


_SCROLL_PLACE_STOPWORDS = frozenset({
    "page", "this page", "the page", "screen", "this screen", "the screen",
    "window", "this window", "the window", "here", "current page", "current window",
})

_BROWSER_SHORTCUT_NAMES = "chrome|google chrome|edge|microsoft edge|msedge|brave|firefox|opera|vivaldi|browser"
_NON_BROWSER_APP_RE = re.compile(
    r"\b(?:notepad|wordpad|word|excel|powerpoint|vs\s*code|vscode|code|terminal|powershell|cmd|"
    r"explorer|file\s+explorer|calculator|calc|settings|spotify|slack|discord|teams|outlook|paint)\b",
    re.IGNORECASE,
)


def _strip_polite_prefix(text: str) -> str:
    return re.sub(
        r"^(?:(?:hey|hi|hello)\s+)?(?:echo\s+)?(?:please\s+|can\s+you\s+|could\s+you\s+|would\s+you\s+|just\s+)+",
        "",
        str(text or "").strip(),
        flags=re.IGNORECASE,
    ).strip()


def _parse_simple_scroll_command(instruction: str) -> Optional[Dict[str, Any]]:
    """Detect natural single-step scroll commands (including casual human phrasing) without hijacking chat."""
    raw = " ".join(str(instruction or "").strip().split())
    if not raw:
        return None
    low = _strip_polite_prefix(raw.lower().rstrip(".!?"))
    if not low:
        return None
    # Guard against questions, coding queries, emotional/status statements, and multi-clause commands.
    if re.search(
        r"\b(?:then|and|click|type|open|close|search|why|how|what|who|when|where|feeling|mood|server|prices?|python|css|html|javascript)\b",
        low,
    ):
        return None

    # Optional trailing "in <app>" / "on <app>" / "on this page" / "here"
    target_app: Optional[str] = None
    core = low
    m_loc = re.match(r"^(.*?)(?:\s+(?:in|on)\s+(?:the\s+)?(.+?)|\s+(here))$", low)
    if m_loc:
        candidate_core = m_loc.group(1).strip()
        loc = (m_loc.group(2) or m_loc.group(3) or "").strip()
        if candidate_core and re.search(r"\b(?:scroll|go|move|page|down|up|top|bottom|lower|higher)\b", candidate_core):
            core = candidate_core
            if loc and loc not in _SCROLL_PLACE_STOPWORDS:
                target_app = loc

    edge: Optional[str] = None
    direction: Optional[str] = None
    if re.fullmatch(r"(?:scroll|go|jump|move)\s+(?:back\s+)?to\s+(?:the\s+)?(?:bottom|end)", core):
        edge = "bottom"
        direction = "down"
        bursts, burst_units = 6, 500
    elif re.fullmatch(r"(?:scroll|go|jump|move)\s+(?:back\s+)?to\s+(?:the\s+)?top", core):
        edge = "top"
        direction = "up"
        bursts, burst_units = 6, 500
    elif re.fullmatch(r"page\s+(down|up)", core):
        direction = "down" if "down" in core else "up"
        bursts, burst_units = 4, 400
    elif re.fullmatch(
        r"(?:"
        r"scroll(?:\s+(?:down|up|lower|higher|a\s+little|a\s+bit|slightly|more|a\s+lot|farther|further)){0,3}"
        r"|(?:go|move)\s+(?:(?:a\s+little|a\s+bit|slightly)\s+)?(?:down|up|lower|higher)(?:\s+(?:a\s+little|a\s+bit|slightly|more|a\s+lot|farther|further))?"
        r"|(?:down|up)\s+(?:a\s+little|a\s+bit|slightly|more|a\s+lot|further)"
        r")",
        core,
    ):
        # Must carry an explicit scroll verb OR direction + intensity ("down a bit", "scroll a little")
        if core == "scroll":
            return None
        if re.search(r"\b(?:up|higher)\b", core):
            direction = "up"
        else:
            direction = "down"
        if re.search(r"\b(?:a\s+little|a\s+bit|slightly)\b", core):
            bursts, burst_units = 2, 240
        elif re.search(r"\b(?:more|a\s+lot|farther|further)\b", core):
            bursts, burst_units = 6, 500
        else:
            bursts, burst_units = 4, 400
    else:
        return None

    return {
        "direction": direction,
        "bursts": bursts,
        "burst_units": burst_units,
        "total_units": bursts * burst_units,
        "edge": edge,
        "target_app": target_app,
    }


def _clean_typed_payload(raw_val: str) -> str:
    txt = str(raw_val or "").strip()
    if len(txt) >= 2 and ((txt[0] == '"' and txt[-1] == '"') or (txt[0] == "'" and txt[-1] == "'")):
        txt = txt[1:-1].strip()
    return txt


def _sanitize_single_navigation_text(text: str) -> str:
    """Prevent accidental glued URL concatenation like https://a.comhttps://b.com."""
    s = str(text or "").strip()
    url_starts = [m.start() for m in re.finditer(r"https?://", s, re.IGNORECASE)]
    if len(url_starts) >= 2:
        # Take the last complete URL if glued without whitespace, avoiding concatenation corruptions
        last_url = s[url_starts[-1]:].split()[0]
        if last_url:
            return last_url
    return s


def _is_url_or_address_target(text: str, elem: Optional[Dict[str, Any]] = None) -> bool:
    """Return True when typing a URL or targeting a browser address/search bar."""
    txt = str(text or "").strip()
    if re.search(r"^(?:https?://|www\.)|[a-z0-9-]+\.(?:com|org|net|io|dev|edu|gov|ai|co)\b", txt, re.IGNORECASE):
        return True
    if isinstance(elem, dict):
        el_name = str(elem.get("name") or "")
        if re.search(r"\b(?:address|search\s*bar|url|location|omnibox)\b", el_name, re.IGNORECASE):
            return True
    return False


def _extract_visible_headings_summary(elements: List[Dict[str, Any]], max_items: int = 6) -> str:
    """Collect clean visible page headings/labels when terminating a bounded scroll loop."""
    labels: List[str] = []
    seen = set()
    for el in (elements or []):
        if not isinstance(el, dict) or el.get("is_password"):
            continue
        name = " ".join(str(el.get("name") or "").split()).strip()
        if len(name) < 3 or len(name) > 80:
            continue
        low = name.lower()
        if low in seen or low in {"back", "forward", "reload", "refresh", "close", "minimize", "maximize"}:
            continue
        seen.add(low)
        labels.append(name)
        if len(labels) >= max_items:
            break
    return "; ".join(labels)


def _split_trailing_browser_followup(raw_payload: str) -> Tuple[str, Optional[Dict[str, Any]]]:
    """Strip trailing chained actions (e.g. ', and scroll down a bit') from search queries."""
    txt = str(raw_payload or "").strip()
    m_chain = re.match(
        r"^(.+?)(?:\s*,\s*|\s+)(?:and\s+then|and|then)\s+"
        r"((?:scroll|go\s+(?:down|up|to\s+(?:the\s+)?(?:top|bottom))|move\s+(?:down|up)|page\s+(?:down|up))\b.*)$",
        txt,
        flags=re.IGNORECASE,
    )
    if m_chain:
        head = _clean_typed_payload(m_chain.group(1).rstrip(" ,"))
        tail = m_chain.group(2).strip()
        scroll_cmd = _parse_simple_scroll_command(tail)
        if head and scroll_cmd is not None:
            return head, scroll_cmd
    return _clean_typed_payload(txt), None


def _parse_direct_browser_action(instruction: str) -> Optional[Dict[str, Any]]:
    """Fast native browser shortcut parser (Ctrl+T, Ctrl+L, Alt+Left/Right, Ctrl+R) avoiding LLM timeout."""
    raw = " ".join(str(instruction or "").strip().split())
    if not raw:
        return None
    cleaned = _strip_polite_prefix(raw.rstrip(".!?"))
    low = cleaned.lower()
    if not low:
        return None

    # Never steal Echo secondary boxes or non-browser desktop app commands.
    if re.search(r"\b(?:box|boxes|boox|chatbox|echochat|echochats)\b", low):
        return None
    if _NON_BROWSER_APP_RE.search(low):
        return None

    # If a trailing clause asks to read/summarize/extract page info, route via full Co-Pilot loop instead of shortcut
    if re.search(r"\b(?:and|then)\s+(?:tell\s+me|read|summarize|extract|headings?)\b", low):
        return None

    def _extract_browser_app(text_low: str) -> Optional[str]:
        m_b = re.search(rf"\b({_BROWSER_SHORTCUT_NAMES})\b", text_low)
        if not m_b:
            return None
        b = m_b.group(1).lower()
        if "chrome" in b:
            return "chrome"
        if "edge" in b or "msedge" in b:
            return "edge"
        if b == "browser":
            return "browser"
        return b

    browser_app = _extract_browser_app(low)

    # 1. Navigation shortcuts
    if re.fullmatch(rf"(?:go\s+)?back(?:\s+in\s+(?:the\s+)?(?:{_BROWSER_SHORTCUT_NAMES}))?", low):
        return {"kind": "shortcut", "keys": "alt+left", "label": "went back", "browser_app": browser_app}
    if re.fullmatch(rf"(?:go\s+)?forward(?:\s+in\s+(?:the\s+)?(?:{_BROWSER_SHORTCUT_NAMES}))?", low):
        return {"kind": "shortcut", "keys": "alt+right", "label": "went forward", "browser_app": browser_app}
    if re.fullmatch(rf"(?:refresh|reload)(?:\s+(?:the|this))?(?:\s+(?:page|tab|{_BROWSER_SHORTCUT_NAMES}))?(?:\s+in\s+(?:the\s+)?(?:{_BROWSER_SHORTCUT_NAMES}))?", low):
        return {"kind": "shortcut", "keys": "ctrl+r", "label": "refreshed the page", "browser_app": browser_app}
    if re.fullmatch(rf"(?:open\s+(?:a\s+)?)?new\s+(?:(?:{_BROWSER_SHORTCUT_NAMES})\s+)?tab(?:\s+in\s+(?:the\s+)?(?:{_BROWSER_SHORTCUT_NAMES}))?", low):
        return {"kind": "new_tab", "keys": "ctrl+t", "text": "", "submit": False, "browser_app": browser_app}

    # 2. New Tab + Type / Search (supports chained trailing scroll cleanly)
    new_tab_patterns = [
        # "click search bar and type echo in new tab"
        r"^(?:click\s+(?:on\s+)?(?:the\s+)?(?:search|address|url)\s*bar\s+(?:and\s+)?)(type|search(?:\s+for)?|look\s+up|go\s+to|open)\s+(.+?)\s+(?:in|into|on)\s+(?:a\s+)?new\s+(?:(?:" + _BROWSER_SHORTCUT_NAMES + r")\s+)?tab(?:\s+(?:in|on)\s+(?:the\s+)?(?:" + _BROWSER_SHORTCUT_NAMES + r"))?(.*)$",
        # "open a new tab and type echo" / "open a new tab, search for python asyncio docs, and scroll down a bit"
        r"^(?:open\s+(?:a\s+)?)?new\s+(?:(?:" + _BROWSER_SHORTCUT_NAMES + r")\s+)?tab(?:\s+in\s+(?:the\s+)?(?:" + _BROWSER_SHORTCUT_NAMES + r"))?(?:\s*,\s*|\s+and\s+|\s+)(?:(?:click\s+(?:on\s+)?(?:the\s+)?(?:search|address|url)\s*bar\s+and\s+)?)(type|search(?:\s+for)?|look\s+up|go\s+to|open)\s+(.+?)$",
        # "search echo in a new tab" / "type github.com in new tab"
        r"^(type|search(?:\s+for)?|look\s+up|go\s+to|open)\s+(.+?)\s+(?:in|into|on)\s+(?:a\s+)?new\s+(?:(?:" + _BROWSER_SHORTCUT_NAMES + r")\s+)?tab(?:\s+(?:in|on)\s+(?:the\s+)?(?:" + _BROWSER_SHORTCUT_NAMES + r"))?(.*)$",
    ]
    for idx, pat in enumerate(new_tab_patterns):
        m = re.match(pat, cleaned, flags=re.IGNORECASE)
        if m:
            verb = m.group(1).lower()
            raw_body = m.group(2)
            trailing_after_tab = str(m.group(3) or "").strip() if idx != 1 and m.lastindex and m.lastindex >= 3 else ""
            if trailing_after_tab and re.match(r"^(?:,?\s*(?:and\s+then|and|then)\s+)", trailing_after_tab, re.I):
                payload, followup_scroll = _split_trailing_browser_followup(f"{raw_body} {trailing_after_tab}")
            elif idx != 1 and trailing_after_tab:
                continue
            else:
                payload, followup_scroll = _split_trailing_browser_followup(raw_body)
            payload = _sanitize_single_navigation_text(payload)
            if payload:
                submit = not verb.startswith("type")
                return {
                    "kind": "new_tab_input",
                    "text": payload,
                    "submit": submit,
                    "browser_app": browser_app,
                    "followup_scroll": followup_scroll,
                }

    # 3. Current Tab Address / Search Bar (Ctrl+L)
    addr_patterns = [
        # "click the search bar and type echo"
        (r"^(?:click\s+(?:on\s+)?(?:the\s+)?(?:search|address|url)\s*bar(?:\s+in\s+(?:the\s+)?(?:" + _BROWSER_SHORTCUT_NAMES + r"))?\s+(?:and\s+)?)(type|search(?:\s+for)?|look\s+up|go\s+to)\s+(.+?)$", False),
        # "type github.com in address bar"
        (r"^(type|search(?:\s+for)?|look\s+up)\s+(.+?)\s+(?:in|into|on)\s+(?:the\s+)?(?:search|address|url)\s*bar(?:\s+in\s+(?:the\s+)?(?:" + _BROWSER_SHORTCUT_NAMES + r"))?(.*)$", False),
        # "search python in chrome"
        (r"^(search(?:\s+for)?|look\s+up)\s+(.+?)\s+(?:in|on)\s+(?:the\s+)?(" + _BROWSER_SHORTCUT_NAMES + r")$", True),
    ]
    for pat, explicit_browser in addr_patterns:
        m = re.match(pat, cleaned, flags=re.IGNORECASE)
        if m:
            verb = m.group(1).lower()
            raw_body = m.group(2)
            payload, followup_scroll = _split_trailing_browser_followup(raw_body)
            payload = _sanitize_single_navigation_text(payload)
            if payload:
                submit = not verb.startswith("type")
                return {
                    "kind": "address_bar_input",
                    "text": payload,
                    "submit": submit,
                    "browser_app": browser_app,
                    "explicit_browser": bool(explicit_browser or browser_app),
                    "followup_scroll": followup_scroll,
                }

    return None


def _default_key_press(keys_str: str) -> str:
    from execution.keyboard import hotkey, normalize_key_name, press_key
    parts = [normalize_key_name(p) for p in str(keys_str or "").split("+") if p.strip()]
    if not parts:
        return "No keys provided."
    if len(parts) == 1:
        return press_key(parts[0])
    return hotkey(parts)


_HOTKEY_MODIFIER_ALIASES = {
    "win": "win",
    "windows": "win",
    "window": "win",
    "super": "win",
    "ctrl": "ctrl",
    "control": "ctrl",
    "alt": "alt",
    "shift": "shift",
}

_HOTKEY_KEY_ALIASES = {
    "tab": "tab",
    "enter": "enter",
    "return": "enter",
    "esc": "esc",
    "escape": "esc",
    "space": "space",
    "spacebar": "space",
    "backspace": "backspace",
    "delete": "delete",
    "del": "delete",
    "up": "up",
    "down": "down",
    "left": "left",
    "right": "right",
    "home": "home",
    "end": "end",
    "pageup": "pageup",
    "pgup": "pageup",
    "pagedown": "pagedown",
    "pgdn": "pagedown",
    "printscreen": "printscreen",
    "prtsc": "printscreen",
}

_HOTKEY_SINGLE_UNAMBIGUOUS = {f"f{i}" for i in range(1, 13)} | {
    "win", "printscreen", "pageup", "pagedown", "escape", "esc", "enter", "return", "tab", "backspace",
}

_HOTKEY_DISPLAY_NAMES = {
    "win": "Win",
    "ctrl": "Ctrl",
    "alt": "Alt",
    "shift": "Shift",
    "tab": "Tab",
    "enter": "Enter",
    "esc": "Esc",
    "space": "Space",
    "backspace": "Backspace",
    "delete": "Delete",
    "up": "Up",
    "down": "Down",
    "left": "Left",
    "right": "Right",
    "home": "Home",
    "end": "End",
    "pageup": "PageUp",
    "pagedown": "PageDown",
    "printscreen": "PrintScreen",
}


def _canonical_hotkey_token(tok: str) -> Optional[str]:
    low = str(tok or "").strip().lower()
    if not low:
        return None
    if low in _HOTKEY_MODIFIER_ALIASES:
        return _HOTKEY_MODIFIER_ALIASES[low]
    if low in _HOTKEY_KEY_ALIASES:
        return _HOTKEY_KEY_ALIASES[low]
    if re.fullmatch(r"(?:[0-9]|[a-z]|f(?:[1-9]|1[0-2]))", low):
        return low
    return None


def _parse_direct_hotkey_command(instruction: str) -> Optional[Dict[str, Any]]:
    """Parse natural keyboard/hotkey phrases ('click window +5', 'press win+d', 'hit alt tab', 'press f5')."""
    raw = " ".join(str(instruction or "").strip().split())
    if not raw:
        return None
    try:
        from brain.ai.router import is_pure_question_not_action
        if is_pure_question_not_action(raw):
            return None
    except Exception:
        pass

    cleaned = _strip_polite_prefix(raw.rstrip(".!?"))
    low = cleaned.lower()
    if not low:
        return None
    if re.match(r"^(?:what|why|how|who|where|when|does|do|did|is|are)\b", low):
        return None
    if re.search(r"\b(?:box|boxes|boox|chatbox|echochat|echochats)\b", low):
        return None

    m = re.match(r"^(press|hit|click|tap|send|use)\s+(?:the\s+)?(.+?)(?:\s+(?:keys?|shortcut|combo))?$", low)
    if not m:
        return None
    verb = m.group(1).lower()
    body = m.group(2).strip()
    if not body:
        return None

    # Normalize compound named keys before splitting tokens
    body_norm = re.sub(r"\bpage\s+up\b", "pageup", body)
    body_norm = re.sub(r"\bpage\s+down\b", "pagedown", body_norm)
    body_norm = re.sub(r"\bprint\s+screen\b", "printscreen", body_norm)
    body_norm = re.sub(r"\b(up|down|left|right)\s+arrow\b", r"\1", body_norm)
    body_norm = re.sub(r"\bkeys?\b", " ", body_norm)
    # Split on '+', 'and', '-', ',', or whitespace
    raw_tokens = [t for t in re.split(r"\s*(?:\+|,|\band\b|-)\s*|\s+", body_norm) if t]
    if not raw_tokens or len(raw_tokens) > 5:
        return None

    keys_list: List[str] = []
    for tok in raw_tokens:
        canon = _canonical_hotkey_token(tok)
        if canon is None:
            return None
        if canon in _HOTKEY_MODIFIER_ALIASES.values() and canon in keys_list:
            continue
        keys_list.append(canon)

    if not keys_list or len(keys_list) > 5:
        return None

    modifiers = {"win", "ctrl", "alt", "shift"}
    has_modifier = any(k in modifiers for k in keys_list)

    if len(keys_list) == 1:
        k0 = keys_list[0]
        if verb in {"click", "tap", "send", "use"}:
            # Avoid stealing 'click home', 'click delete', or 'click a' as keys
            if k0 not in ({f"f{i}" for i in range(1, 13)} | {"printscreen", "win"}):
                return None
        else:
            if k0 not in (_HOTKEY_SINGLE_UNAMBIGUOUS | {"space", "delete", "up", "down", "left", "right", "home", "end"}):
                return None
    else:
        # Multi-key combos must begin with/include a modifier unless all keys are valid shortcut sequence
        if not has_modifier:
            return None

    display_parts = [_HOTKEY_DISPLAY_NAMES.get(k, k.upper() if len(k) == 1 or k.startswith("f") else k.title()) for k in keys_list]
    return {
        "keys_list": keys_list,
        "keys_str": "+".join(keys_list),
        "display": " + ".join(display_parts),
    }


class PilotController:
    """Bounded, step-by-step safe GUI automation runner."""

    def __init__(
        self,
        *,
        max_steps: int = 8,
        step_timeout: float = 12.0,
        total_timeout_s: float = 30.0,
        monitor: Optional[PilotSafetyMonitor] = None,
    ):
        self.max_steps = max(1, min(int(max_steps or 8), 20))
        self.step_timeout = max(0.5, min(float(step_timeout or 12.0), 20.0))
        self.total_timeout_s = max(1.0, min(float(total_timeout_s or 30.0), 120.0))
        self.monitor = monitor or PilotSafetyMonitor()
        self._preferred_target_title: Optional[str] = None
        self._last_plan_timed_out = False
        self.owner_thread: Optional[threading.Thread] = None
        self.deadline_at: float = 0.0
        self._pause_lock = threading.Lock()
        self._paused = False
        self._paused_at: Optional[float] = None
        self._last_status_label = "Pilot • Working..."
        self._pause_wake_event = threading.Event()
        self._pause_wake_event.set()
        self._run_hide_cb: Optional[Callable[[], None]] = None
        self._run_status_cb: Optional[Callable[[str], None]] = None
        self._run_checkpoint_cb: Optional[Callable[[str], None]] = None
        self.monitor.set_on_abort(self._on_monitor_abort)

    def _on_monitor_abort(self) -> None:
        with self._pause_lock:
            self._paused = False
            self._paused_at = None
            self._pause_wake_event.set()
        hide_cb = self._run_hide_cb
        if callable(hide_cb):
            try:
                hide_cb()
            except Exception:
                pass

    @property
    def is_paused(self) -> bool:
        with self._pause_lock:
            return self._paused

    def is_alive(self) -> bool:
        """Return True only if owner thread is still live and (unless paused) before hard deadline."""
        with self._pause_lock:
            paused = self._paused
        if not paused and self.deadline_at > 0 and time.monotonic() >= self.deadline_at:
            return False
        t = self.owner_thread
        if t is not None and not t.is_alive():
            return False
        return True

    def pause(self) -> bool:
        """Pause Pilot safely between steps/bursts and suspend mouse-move abort checks."""
        if self.monitor.abort_event.is_set():
            return False
        with self._pause_lock:
            if not self._paused:
                self._paused = True
                self._paused_at = time.monotonic()
                self._pause_wake_event.clear()
            base_label = self._last_status_label
        self.monitor.set_paused(True)
        status_cb = self._run_status_cb or _UI_CALLBACKS.get("on_status")
        if callable(status_cb):
            suffix = base_label.split("•", 1)[-1].strip() if "•" in base_label else "Waiting"
            try:
                status_cb(f"Paused • {suffix}")
            except Exception:
                pass
        return True

    def pause_for_checkpoint(
        self,
        reason: str = "Complete verification, then Resume.",
        *,
        checkpoint_cb: Optional[Callable[[str], None]] = None,
    ) -> bool:
        """Auto-pause on a human-in-the-loop CAPTCHA/2FA gate, keeping Esc armed and extending deadline on Resume."""
        if self.monitor.abort_event.is_set():
            return False
        with self._pause_lock:
            if not self._paused:
                self._paused = True
                self._paused_at = time.monotonic()
                self._pause_wake_event.clear()
        self.monitor.set_paused(True)
        status_cb = self._run_status_cb or _UI_CALLBACKS.get("on_status")
        if callable(status_cb):
            try:
                status_cb("Checkpoint • Complete verification, then Resume")
            except Exception:
                pass
        cb = checkpoint_cb or self._run_checkpoint_cb or _UI_CALLBACKS.get("on_checkpoint")
        if callable(cb):
            try:
                cb(str(reason or "Verification required."))
            except Exception:
                pass
        return True

    def resume(self, cursor_pos: Optional[Tuple[int, int]] = None) -> bool:
        """Resume Pilot, preserving timeout budget and re-syncing cursor position."""
        if self.monitor.abort_event.is_set():
            return False
        with self._pause_lock:
            if not self._paused:
                return False
            paused_dur = max(0.0, time.monotonic() - (self._paused_at or time.monotonic()))
            if self.deadline_at > 0:
                self.deadline_at += paused_dur
            self._paused = False
            self._paused_at = None
            base_label = self._last_status_label or "Pilot • Working..."
            self._pause_wake_event.set()
        self.monitor.set_paused(False, cursor_pos=cursor_pos)
        status_cb = self._run_status_cb or _UI_CALLBACKS.get("on_status")
        if callable(status_cb):
            try:
                status_cb(base_label)
            except Exception:
                pass
        return True

    def toggle_pause(self) -> bool:
        """Toggle pause state. Returns True if now paused, False if running/resumed."""
        if self.is_paused:
            self.resume()
            return False
        self.pause()
        return True

    def _wait_if_paused(self) -> bool:
        """Block cleanly while paused; returns False if aborted while waiting."""
        while True:
            if self.monitor.abort_event.is_set():
                return False
            if not self.is_paused:
                return True
            self._pause_wake_event.wait(timeout=0.05)

    def stop(self, reason: str = "Stopped by user.") -> None:
        self.monitor.trigger_abort(reason)
        with self._pause_lock:
            self._paused = False
            self._paused_at = None
            self._pause_wake_event.set()

    @staticmethod
    def _element_center(element: Optional[Dict[str, Any]]) -> Optional[Tuple[int, int]]:
        if not isinstance(element, dict):
            return None
        bbox = element.get("bbox")
        if not isinstance(bbox, (list, tuple)) or len(bbox) != 4:
            return None
        l, t, r, b = [int(v) for v in bbox]
        return ((l + r) // 2, (t + b) // 2)

    @staticmethod
    def _format_elements_for_planner(elements: List[Dict[str, Any]]) -> str:
        interactive_priority = {
            "Edit", "Search", "Button", "Link", "Hyperlink",
            "MenuItem", "TabItem", "ComboBox", "CheckBox", "RadioButton",
        }
        valid = [el for el in elements if isinstance(el, dict)]
        # Keep top interactive elements first, preserving order, capped at 40 for fast 1-2s planning.
        prioritized = [el for el in valid if str(el.get("control_type") or "") in interactive_priority]
        others = [el for el in valid if str(el.get("control_type") or "") not in interactive_priority]
        chosen = (prioritized + others)[:40]

        lines = []
        for el in chosen:
            eid = el.get("id")
            name = str(el.get("name") or "").replace("\n", " ").strip()[:60]
            ctype = str(el.get("control_type") or "Control")
            bbox = el.get("bbox") or []
            pwd_tag = " [PASSWORD]" if el.get("is_password") else ""
            lines.append(f'#{eid} {ctype}: "{name}" {bbox}{pwd_tag}')
        return "\n".join(lines) if lines else "(no controls found)"

    def _plan_next_step(
        self,
        *,
        instruction: str,
        step: int,
        screen: Dict[str, Any],
        history: List[str],
        ai_router=None,
        planner_fn=None,
    ) -> Optional[Dict[str, Any]]:
        if callable(planner_fn):
            res = planner_fn(
                instruction=instruction,
                step=step,
                max_steps=self.max_steps,
                screen=screen,
                history=list(history),
            )
            if isinstance(res, dict):
                return res
            return _parse_planner_action(str(res or ""))

        router = ai_router or _PILOT_AI_ROUTER
        if router is None:
            return None

        playbook_block = ""
        try:
            pb_store = getattr(getattr(router, "memory", None), "playbook", None)
            if pb_store is None:
                from brain.memory.playbook import get_active_playbook_store
                pb_store = get_active_playbook_store()
            if pb_store is not None and callable(getattr(pb_store, "format_prompt_block", None)):
                raw_pb = str(pb_store.format_prompt_block(query=instruction, max_items=6, for_cloud=True) or "").strip()
                if raw_pb:
                    playbook_block = f"\n{raw_pb}\n"
        except Exception:
            playbook_block = ""

        prompt = _PILOT_PLANNER_PROMPT.format(
            instruction=instruction,
            step=step,
            max_steps=self.max_steps,
            history="\n".join(f"{idx}. {item}" for idx, item in enumerate(history[-6:], 1)) if history else "(none yet)",
            window_title=str(screen.get("window_title") or ""),
            app=str(screen.get("app") or ""),
            url=str(screen.get("url") or ""),
            elements_text=self._format_elements_for_planner(screen.get("elements") or []),
            playbook_block=playbook_block,
        )
        try:
            from brain.ai.privacy_scrubber import scrub_text_for_cloud
            prompt = scrub_text_for_cloud(prompt)
        except Exception:
            pass
        # Bound router LLM call cleanly so a stalled provider never freezes Pilot past step_timeout
        self._last_plan_timed_out = False
        result_box: Dict[str, Any] = {}

        def _call_router():
            try:
                result_box["raw"] = router.generate("fast_response", prompt)
            except Exception as exc:
                result_box["err"] = exc

        wait_budget = self.step_timeout
        if self.deadline_at > 0:
            wait_budget = min(wait_budget, max(0.2, self.deadline_at - time.monotonic()))
        wait_until = time.monotonic() + wait_budget
        worker = threading.Thread(target=_call_router, name="EchoPilotPlanner", daemon=True)
        worker.start()
        while worker.is_alive():
            if self.monitor.abort_event.is_set():
                return None
            if self.is_paused:
                time.sleep(0.05)
                wait_until += 0.05
                continue
            if time.monotonic() >= wait_until:
                break
            worker.join(timeout=min(0.05, max(0.005, wait_until - time.monotonic())))
        if self.monitor.abort_event.is_set():
            return None
        if worker.is_alive():
            self._last_plan_timed_out = True
            return None
        if "err" in result_box:
            return None
        return _parse_planner_action(str(result_box.get("raw") or ""))

    @staticmethod
    def _invoke_scroll(scroll_fn, direction: str, amount: int, x: Optional[int], y: Optional[int]) -> None:
        if x is not None and y is not None:
            try:
                scroll_fn(direction, amount, x=x, y=y)
                return
            except TypeError:
                pass
        scroll_fn(direction, amount)

    def _move_cursor_safely(self, move_fn, ui_cursor, x: int, y: int) -> bool:
        """Emit reticle, move cursor under move-guard, and update expected cursor without self-aborting."""
        if callable(ui_cursor):
            try:
                ui_cursor(x, y)
            except Exception:
                pass
        if self.monitor.abort_event.is_set():
            return False
        self.monitor.begin_pilot_move()
        try:
            if callable(move_fn):
                try:
                    move_fn(x, y)
                except Exception:
                    pass
        finally:
            self.monitor.end_pilot_move(x, y)
        return not self.monitor.abort_event.is_set()

    def _execute_scroll_bursts(
        self,
        *,
        direction: str,
        bursts: int,
        burst_units: int,
        cx: Optional[int],
        cy: Optional[int],
        do_scroll,
        burst_delay_s: float = 0.035,
    ) -> int:
        """Send multi-burst wheel scrolls cleanly, honoring Pause and single-Esc abort between bursts."""
        completed = 0
        for idx in range(max(1, int(bursts))):
            if not self._wait_if_paused():
                break
            if self.monitor.abort_event.is_set():
                break
            self._invoke_scroll(do_scroll, direction, int(burst_units), cx, cy)
            completed += 1
            if idx + 1 < bursts and burst_delay_s > 0:
                end_sleep = time.monotonic() + burst_delay_s
                while time.monotonic() < end_sleep:
                    if self.monitor.abort_event.is_set():
                        return completed
                    if not self._wait_if_paused():
                        return completed
                    time.sleep(min(0.015, max(0.001, end_sleep - time.monotonic())))
        return completed

    def run(
        self,
        instruction: str,
        *,
        ai_router=None,
        planner_fn=None,
        inspector_fn=None,
        click_fn=None,
        type_fn=None,
        key_fn=None,
        scroll_fn=None,
        focus_fn=None,
        move_fn=None,
        echo_rects_fn=None,
        on_status=None,
        on_cursor=None,
        on_hide=None,
        on_checkpoint=None,
        start_monitor: bool = True,
    ) -> Dict[str, Any]:
        global _ACTIVE_PILOT_CONTROLLER
        from execution.pilot_screen import (
            compute_safe_content_point,
            detect_human_checkpoint,
            detect_sensitive_context,
            focus_target_window,
            get_echo_window_rects,
            inspect_active_window_elements,
        )
        from execution.keyboard import type_text as _default_type
        from execution.mouse import (
            click as _default_click,
            move_cursor as _default_move,
            scroll_units as _default_scroll_units,
        )

        inspect = inspector_fn or inspect_active_window_elements
        do_click = click_fn or _default_click
        do_type = type_fn or _default_type
        do_keys = key_fn or _default_key_press
        do_move = move_fn or _default_move
        do_echo_rects = echo_rects_fn or get_echo_window_rects
        do_scroll = scroll_fn or (
            lambda direction, amount=400, x=None, y=None: _default_scroll_units(
                -abs(int(amount)) if str(direction).lower() == "down" else abs(int(amount)),
            )
        )
        do_focus = focus_fn or _default_focus_window

        with _UI_CALLBACKS_LOCK:
            ui_status = on_status or _UI_CALLBACKS.get("on_status")
            ui_cursor = on_cursor or _UI_CALLBACKS.get("on_cursor")
            ui_hide = on_hide or _UI_CALLBACKS.get("on_hide")
            ui_finished = _UI_CALLBACKS.get("on_finished")
            ui_checkpoint = on_checkpoint or _UI_CALLBACKS.get("on_checkpoint")

        self._run_hide_cb = ui_hide
        self._run_status_cb = ui_status
        self._run_checkpoint_cb = ui_checkpoint

        def _emit_status(msg: str) -> None:
            with self._pause_lock:
                low_msg = str(msg).lower()
                if not low_msg.startswith(("paused", "checkpoint")):
                    self._last_status_label = str(msg)
            if callable(ui_status):
                try:
                    ui_status(msg)
                except Exception:
                    pass

        with _ACTIVE_PILOT_LOCK:
            prev = _ACTIVE_PILOT_CONTROLLER
            if prev is not None and prev is not self:
                if prev.is_alive():
                    return {
                        "success": False,
                        "operation": "run_pilot_task",
                        "summary": "Pilot is already running something else — press Esc or click End first.",
                    }
                # Stale / expired previous controller: clear cleanly so Echo never wedges
                try:
                    prev.stop("Replaced by new Pilot task.")
                    prev.monitor.stop()
                except Exception:
                    pass
                if callable(ui_hide):
                    try:
                        ui_hide()
                    except Exception:
                        pass
            self.owner_thread = threading.current_thread()
            self.deadline_at = time.monotonic() + self.total_timeout_s
            _ACTIVE_PILOT_CONTROLLER = self

        history: List[str] = []
        executed_signatures: set = set()
        last_succeeded_sig: Optional[Tuple[Any, ...]] = None
        last_typed_norm: Optional[str] = None
        if start_monitor:
            self.monitor.start()

        def _sleep_interruptible(seconds: float) -> bool:
            end_at = time.monotonic() + max(0.0, float(seconds))
            while time.monotonic() < end_at:
                if self.monitor.abort_event.is_set() or not self._wait_if_paused():
                    return False
                time.sleep(min(0.03, max(0.005, end_at - time.monotonic())))
            return not self.monitor.abort_event.is_set()

        try:
            # 0. Pre-action hard block BEFORE opening, focusing, or inspecting any window
            blocked_inst, block_inst_msg = detect_sensitive_instruction(instruction)
            if blocked_inst:
                return {
                    "success": False,
                    "blocked": True,
                    "operation": "run_pilot_task",
                    "summary": block_inst_msg,
                }

            # Fast native keyboard/hotkey path ("click window + 5", "press win+d", "hit alt tab", "press ctrl+shift+t")
            hotkey_cmd = _parse_direct_hotkey_command(instruction) if planner_fn is None else None
            if hotkey_cmd is not None:
                if hotkey_cmd["keys_str"] == "ctrl+alt+delete":
                    return {
                        "success": False,
                        "blocked": True,
                        "operation": "run_pilot_task",
                        "summary": "Blocked: Ctrl + Alt + Delete cannot be triggered by Echo for Windows security.",
                    }
                screen_meta: Dict[str, Any] = {}
                if inspector_fn is not None:
                    screen_meta = inspect(exclude_pids={os.getpid()}) or {}
                win_title = str(screen_meta.get("window_title") or "")
                url = str(screen_meta.get("url") or "")
                elements = list(screen_meta.get("elements") or [])
                blocked, block_reason = detect_sensitive_context(win_title, url, elements)
                if blocked:
                    return {
                        "success": False,
                        "blocked": True,
                        "operation": "run_pilot_task",
                        "summary": block_reason,
                    }
                _emit_status(f"Pilot • Pressing {hotkey_cmd['display']}...")
                key_res = str(do_keys(hotkey_cmd["keys_str"]) or "")
                if key_res.lower().startswith("error:"):
                    return {
                        "success": False,
                        "operation": "run_pilot_task",
                        "summary": key_res,
                        "keys": list(hotkey_cmd["keys_list"]),
                    }
                return {
                    "success": True,
                    "operation": "run_pilot_task",
                    "summary": f"Pressed {hotkey_cmd['display']}.",
                    "keys": list(hotkey_cmd["keys_list"]),
                }

            # Fast native browser shortcut path (Ctrl+T, Ctrl+L, Alt+Left/Right, Ctrl+R) — instant <1s, zero UIA bloat
            from execution.pilot_screen import is_browser_app_name

            browser_shortcut = _parse_direct_browser_action(instruction) if planner_fn is None else None
            if browser_shortcut is not None:
                kind = browser_shortcut["kind"]
                browser_app = browser_shortcut.get("browser_app")
                lookup_target = browser_app or ("browser" if kind in ("new_tab", "new_tab_input") else None)
                if lookup_target:
                    _emit_status(f"Pilot • Focusing {lookup_target}...")
                    do_focus(lookup_target)

                screen_meta: Dict[str, Any] = {}
                if inspector_fn is not None:
                    screen_meta = inspect(exclude_pids={os.getpid()}, target_title=lookup_target) or {}
                else:
                    screen_meta = focus_target_window(app_query=lookup_target, exclude_pids={os.getpid()}) or {}
                    if screen_meta:
                        screen_meta = {
                            "success": True,
                            "window_title": screen_meta.get("title", ""),
                            "app": screen_meta.get("app", ""),
                            "hwnd": screen_meta.get("hwnd", 0),
                            "pid": screen_meta.get("pid", 0),
                            "rect": screen_meta.get("rect"),
                            "url": "",
                            "elements": [],
                        }

                if self.monitor.abort_event.is_set():
                    reason = self.monitor.abort_reason or "Stopped by user."
                    return {"success": False, "aborted": True, "operation": "run_pilot_task", "summary": f"Pilot aborted: {reason}"}

                win_title = str(screen_meta.get("window_title") or lookup_target or "browser")
                app_raw = str(screen_meta.get("app") or browser_app or win_title)
                url = str(screen_meta.get("url") or "")
                elements = list(screen_meta.get("elements") or [])
                blocked, block_reason = detect_sensitive_context(win_title, url, elements)
                if blocked:
                    return {"success": False, "blocked": True, "operation": "run_pilot_task", "summary": f"Pilot blocked for your security: {block_reason}"}

                is_browser_win = is_browser_app_name(app_raw) or any(
                    b in win_title.lower() for b in ("chrome", "edge", "brave", "firefox", "opera", "vivaldi")
                )
                run_shortcut = True
                if kind == "address_bar_input" and not browser_shortcut.get("explicit_browser") and not is_browser_win:
                    # Not a browser window and no browser was named — fall through cleanly to general UIA planner
                    run_shortcut = False

                if run_shortcut:
                    app_label = str(screen_meta.get("app") or browser_app or "browser")
                    if kind == "shortcut":
                        keys = browser_shortcut["keys"]
                        _emit_status(f"Pilot • Pressing {keys}")
                        do_keys(keys)
                        summary = f"{browser_shortcut['label'].capitalize()} in {app_label}."
                        history.append(f'Pressed "{keys}" (succeeded)')
                        if callable(ui_finished):
                            try:
                                ui_finished(summary)
                            except Exception:
                                pass
                        return {"success": True, "operation": "run_pilot_task", "steps_executed": 1, "history": history, "summary": summary}

                    if kind == "new_tab":
                        _emit_status(f"Pilot • Opening new tab in {app_label}")
                        do_keys("ctrl+t")
                        history.append('Pressed "ctrl+t" (succeeded)')
                        summary = f"Opened a new tab in {app_label}."
                        if callable(ui_finished):
                            try:
                                ui_finished(summary)
                            except Exception:
                                pass
                        return {"success": True, "operation": "run_pilot_task", "steps_executed": 1, "history": history, "summary": summary}

                    text_val = _sanitize_single_navigation_text(str(browser_shortcut.get("text") or ""))
                    should_submit = bool(browser_shortcut.get("submit"))
                    followup_scroll = browser_shortcut.get("followup_scroll")
                    steps_done = 0

                    if kind == "new_tab_input":
                        _emit_status(f"Pilot • Opening new tab in {app_label}")
                        do_keys("ctrl+t")
                        history.append('Pressed "ctrl+t" (succeeded)')
                        steps_done += 1
                        if not _sleep_interruptible(0.18):
                            reason = self.monitor.abort_reason or "Stopped by user."
                            return {"success": False, "aborted": True, "operation": "run_pilot_task", "summary": f"Pilot aborted: {reason}"}
                    else:
                        _emit_status(f"Pilot • Focusing address bar in {app_label}")
                        do_keys("ctrl+l")
                        history.append('Pressed "ctrl+l" (succeeded)')
                        steps_done += 1
                        if not _sleep_interruptible(0.05):
                            reason = self.monitor.abort_reason or "Stopped by user."
                            return {"success": False, "aborted": True, "operation": "run_pilot_task", "summary": f"Pilot aborted: {reason}"}
                        do_keys("ctrl+a")
                        do_keys("backspace")
                        if not _sleep_interruptible(0.04):
                            reason = self.monitor.abort_reason or "Stopped by user."
                            return {"success": False, "aborted": True, "operation": "run_pilot_task", "summary": f"Pilot aborted: {reason}"}

                    if text_val:
                        _emit_status(f'Pilot • Typing "{text_val[:24]}"')
                        do_type(text_val)
                        history.append(f'Typed "{text_val}" into address bar (succeeded)')
                        steps_done += 1

                    if should_submit and not self.monitor.abort_event.is_set():
                        # Defeat inline browser Omnibox autocomplete suffixes before pressing Enter
                        do_keys("delete")
                        _emit_status("Pilot • Pressing enter")
                        do_keys("enter")
                        history.append('Pressed "enter" (succeeded)')
                        steps_done += 1

                    if followup_scroll and not self.monitor.abort_event.is_set():
                        _sleep_interruptible(0.20)
                        f_dir = followup_scroll["direction"]
                        f_edge = followup_scroll.get("edge")
                        echo_rects = do_echo_rects() if callable(do_echo_rects) else []
                        safe_pt = compute_safe_content_point(screen_meta.get("rect"), echo_rects)
                        cx, cy = safe_pt if safe_pt else (None, None)
                        _emit_status(f"Pilot • Scrolling {f_dir}")
                        if cx is not None and cy is not None:
                            self._move_cursor_safely(do_move, ui_cursor, cx, cy)
                        if f_edge in ("bottom", "top") and (key_fn is not None or scroll_fn is None):
                            do_keys("ctrl+end" if f_edge == "bottom" else "ctrl+home")
                        else:
                            self._execute_scroll_bursts(
                                direction=f_dir,
                                bursts=followup_scroll["bursts"],
                                burst_units=followup_scroll["burst_units"],
                                cx=cx,
                                cy=cy,
                                do_scroll=do_scroll,
                            )
                        history.append(f"Scrolled {f_dir} (succeeded)")
                        steps_done += 1

                    if kind == "new_tab_input":
                        summary = (
                            f'Opened a new tab in {app_label} and searched for "{text_val}".'
                            if should_submit
                            else f'Opened a new tab in {app_label} and typed "{text_val}".'
                        )
                        if followup_scroll:
                            summary = f"{summary.rstrip('.')} and scrolled {followup_scroll['direction']}."
                    else:
                        summary = (
                            f'Searched for "{text_val}" in {app_label}.'
                            if should_submit
                            else f'Typed "{text_val}" into {app_label}.'
                        )
                    if callable(ui_finished):
                        try:
                            ui_finished(summary)
                        except Exception:
                            pass
                    return {
                        "success": True,
                        "operation": "run_pilot_task",
                        "steps_executed": steps_done,
                        "history": history,
                        "summary": summary,
                    }

            # Fast 1-step direct path for unambiguous scroll requests ("scroll down in chrome", "go down a bit")
            simple_scroll = _parse_simple_scroll_command(instruction) if planner_fn is None else None
            if simple_scroll is not None:
                direction = simple_scroll["direction"]
                bursts = simple_scroll["bursts"]
                burst_units = simple_scroll["burst_units"]
                edge = simple_scroll.get("edge")
                target_app = simple_scroll["target_app"]
                if target_app:
                    _emit_status(f"Pilot • Focusing {target_app}...")
                    do_focus(target_app)

                # Use custom inspector if injected (in tests), else fast focus/metadata lookup without full UIA walk
                screen_meta: Dict[str, Any] = {}
                if inspector_fn is not None:
                    screen_meta = inspect(exclude_pids={os.getpid()}, target_title=target_app) or {}
                else:
                    screen_meta = focus_target_window(app_query=target_app, exclude_pids={os.getpid()}) or {}
                    if screen_meta:
                        screen_meta = {
                            "success": True,
                            "window_title": screen_meta.get("title", ""),
                            "app": screen_meta.get("app", ""),
                            "hwnd": screen_meta.get("hwnd", 0),
                            "pid": screen_meta.get("pid", 0),
                            "rect": screen_meta.get("rect"),
                            "url": "",
                            "elements": [],
                        }

                if self.monitor.abort_event.is_set():
                    reason = self.monitor.abort_reason or "Stopped by user."
                    return {"success": False, "aborted": True, "operation": "run_pilot_task", "summary": f"Pilot aborted: {reason}"}

                win_title = str(screen_meta.get("window_title") or target_app or "active window")
                url = str(screen_meta.get("url") or "")
                elements = list(screen_meta.get("elements") or [])
                blocked, block_reason = detect_sensitive_context(win_title, url, elements)
                if blocked:
                    return {"success": False, "blocked": True, "operation": "run_pilot_task", "summary": f"Pilot blocked for your security: {block_reason}"}

                echo_rects = do_echo_rects() if callable(do_echo_rects) else []
                safe_pt = compute_safe_content_point(screen_meta.get("rect"), echo_rects)
                cx, cy = safe_pt if safe_pt else (None, None)
                _emit_status(f"Pilot • Scrolling {direction}")
                if cx is not None and cy is not None:
                    if not self._move_cursor_safely(do_move, ui_cursor, cx, cy):
                        reason = self.monitor.abort_reason or "Stopped by user."
                        return {"success": False, "aborted": True, "operation": "run_pilot_task", "summary": f"Pilot aborted: {reason}"}

                if not self._wait_if_paused():
                    reason = self.monitor.abort_reason or "Stopped by user."
                    return {"success": False, "aborted": True, "operation": "run_pilot_task", "summary": f"Pilot aborted: {reason}"}

                if edge in ("bottom", "top") and (key_fn is not None or scroll_fn is None):
                    target_key = "ctrl+end" if edge == "bottom" else "ctrl+home"
                    try:
                        do_keys(target_key)
                    except Exception:
                        self._execute_scroll_bursts(
                            direction=direction,
                            bursts=bursts,
                            burst_units=burst_units,
                            cx=cx,
                            cy=cy,
                            do_scroll=do_scroll,
                        )
                else:
                    self._execute_scroll_bursts(
                        direction=direction,
                        bursts=bursts,
                        burst_units=burst_units,
                        cx=cx,
                        cy=cy,
                        do_scroll=do_scroll,
                    )

                if self.monitor.abort_event.is_set():
                    reason = self.monitor.abort_reason or "Stopped by user."
                    return {"success": False, "aborted": True, "operation": "run_pilot_task", "summary": f"Pilot aborted: {reason}"}

                target_label = str(screen_meta.get("app") or target_app or win_title or "window")
                summary = f"Scrolled {'to ' + edge if edge else direction} in {target_label}."
                if callable(ui_finished):
                    try:
                        ui_finished(summary)
                    except Exception:
                        pass
                return {
                    "success": True,
                    "operation": "run_pilot_task",
                    "steps_executed": 1,
                    "scroll_point": safe_pt,
                    "history": [f"scrolled {direction} in {target_label}"],
                    "summary": summary,
                }

            _emit_status("Pilot • Inspecting screen...")
            consecutive_scrolls = 0
            for step in range(1, self.max_steps + 1):
                if not self._wait_if_paused():
                    reason = self.monitor.abort_reason or "Stopped by user."
                    return {
                        "success": False,
                        "aborted": True,
                        "operation": "run_pilot_task",
                        "summary": f"Pilot aborted: {reason}",
                    }
                if time.monotonic() >= self.deadline_at:
                    return {
                        "success": False,
                        "timed_out": True,
                        "operation": "run_pilot_task",
                        "summary": "Pilot timed out cleanly and stopped.",
                    }
                if not self._wait_if_paused() or self.monitor.abort_event.is_set():
                    reason = self.monitor.abort_reason or "Stopped by user."
                    return {
                        "success": False,
                        "aborted": True,
                        "operation": "run_pilot_task",
                        "summary": f"Pilot aborted: {reason}",
                    }

                screen = inspect(exclude_pids={os.getpid()}, target_title=self._preferred_target_title)
                if not screen or not screen.get("success", True) or not screen.get("elements"):
                    return {
                        "success": False,
                        "operation": "run_pilot_task",
                        "summary": "Couldn't see any clickable controls on that window.",
                    }

                if time.monotonic() >= self.deadline_at:
                    return {
                        "success": False,
                        "timed_out": True,
                        "operation": "run_pilot_task",
                        "summary": "Pilot timed out cleanly and stopped.",
                    }

                win_title = str(screen.get("window_title") or "")
                url = str(screen.get("url") or "")
                elements = list(screen.get("elements") or [])

                blocked, block_reason = detect_sensitive_context(win_title, url, elements)
                if blocked:
                    return {
                        "success": False,
                        "blocked": True,
                        "operation": "run_pilot_task",
                        "summary": f"Pilot blocked for your security: {block_reason}",
                    }

                ckpt_hit, ckpt_reason = detect_human_checkpoint(win_title, url, elements)
                checkpoint_recorded = False
                while ckpt_hit:
                    if not checkpoint_recorded:
                        history.append(f"Paused at checkpoint: {ckpt_reason}")
                        checkpoint_recorded = True
                    self.pause_for_checkpoint(ckpt_reason, checkpoint_cb=ui_checkpoint)
                    if not self._wait_if_paused():
                        reason = self.monitor.abort_reason or "Stopped by user."
                        return {
                            "success": False,
                            "aborted": True,
                            "operation": "run_pilot_task",
                            "summary": f"Pilot aborted: {reason}",
                        }
                    _emit_status("Pilot • Re-inspecting window...")
                    screen = inspect(exclude_pids={os.getpid()}, target_title=self._preferred_target_title)
                    if not screen or not screen.get("success", True) or not screen.get("elements"):
                        return {
                            "success": False,
                            "operation": "run_pilot_task",
                            "summary": "Couldn't see any clickable controls on that window after resume.",
                        }
                    if time.monotonic() >= self.deadline_at:
                        return {
                            "success": False,
                            "timed_out": True,
                            "operation": "run_pilot_task",
                            "summary": "Pilot timed out cleanly and stopped.",
                        }
                    win_title = str(screen.get("window_title") or "")
                    url = str(screen.get("url") or "")
                    elements = list(screen.get("elements") or [])
                    blocked, block_reason = detect_sensitive_context(win_title, url, elements)
                    if blocked:
                        return {
                            "success": False,
                            "blocked": True,
                            "operation": "run_pilot_task",
                            "summary": f"Pilot blocked for your security: {block_reason}",
                        }
                    ckpt_hit, ckpt_reason = detect_human_checkpoint(win_title, url, elements)

                plan = self._plan_next_step(
                    instruction=instruction,
                    step=step,
                    screen=screen,
                    history=history,
                    ai_router=ai_router,
                    planner_fn=planner_fn,
                )
                if self.monitor.abort_event.is_set():
                    reason = self.monitor.abort_reason or "Stopped by user."
                    return {
                        "success": False,
                        "aborted": True,
                        "operation": "run_pilot_task",
                        "summary": f"Pilot aborted: {reason}",
                    }
                if not plan or not isinstance(plan, dict):
                    did_timeout = bool(self._last_plan_timed_out or time.monotonic() >= self.deadline_at)
                    msg = (
                        "Timed out waiting to plan the next step — try phrasing it more directly."
                        if did_timeout
                        else "Couldn't tell what to click next — try pointing to the exact button or app."
                    )
                    return {
                        "success": False,
                        "timed_out": did_timeout,
                        "operation": "run_pilot_task",
                        "summary": msg,
                    }

                if not self._wait_if_paused() or self.monitor.abort_event.is_set():
                    reason = self.monitor.abort_reason or "Stopped by user."
                    return {
                        "success": False,
                        "aborted": True,
                        "operation": "run_pilot_task",
                        "summary": f"Pilot aborted: {reason}",
                    }

                action = str(plan.get("action") or "").lower().strip()
                if action == "done":
                    summary = str(plan.get("summary") or "Completed GUI task.").strip()
                    if callable(ui_finished):
                        try:
                            ui_finished(summary)
                        except Exception:
                            pass
                    return {
                        "success": True,
                        "operation": "run_pilot_task",
                        "steps_executed": step - 1,
                        "remaining_steps": max(0, self.max_steps - (step - 1)),
                        "history": history,
                        "summary": summary,
                    }

                elem = None
                eid = plan.get("id")
                if eid is not None:
                    try:
                        eid_int = int(eid)
                        elem = next((e for e in elements if int(e.get("id", -1)) == eid_int), None)
                    except (TypeError, ValueError):
                        elem = None

                risky, risk_reason = is_high_risk_pilot_action(
                    action,
                    element=elem,
                    window_title=win_title,
                    keys=str(plan.get("keys") or ""),
                )
                if risky:
                    return {
                        "success": False,
                        "requires_confirmation": True,
                        "operation": "run_pilot_task",
                        "pending_pilot_step": {
                            "action": action,
                            "plan": plan,
                            "element": elem,
                            "window_title": win_title,
                            "instruction": instruction,
                        },
                        "summary": f"{risk_reason} Reply 'yes' to confirm or 'no' to cancel.",
                    }

                # Hard code-level anti-repeat guard: never type/click the exact same succeeded step in a loop.
                if action == "type_text":
                    txt_candidate = str(plan.get("text") or "")
                    norm_txt = " ".join(txt_candidate.lower().split())
                    target_key = str(eid) if eid is not None else str((elem or {}).get("name") or "active").lower().strip()
                    sig = ("type_text", target_key, norm_txt)
                    if txt_candidate and (sig in executed_signatures or (last_typed_norm is not None and last_typed_norm == norm_txt)):
                        field_label = str((elem or {}).get("name") or "the search bar").strip()
                        done_summary = f'Typed "{txt_candidate}" into {field_label}.'
                        if callable(ui_finished):
                            try:
                                ui_finished(done_summary)
                            except Exception:
                                pass
                        return {
                            "success": True,
                            "operation": "run_pilot_task",
                            "steps_executed": step - 1,
                            "history": history,
                            "summary": done_summary,
                        }
                elif action in {"click_element", "press_keys", "focus_window"}:
                    if action == "click_element":
                        sig = (
                            "click_element",
                            str(eid) if eid is not None else str((elem or {}).get("name") or "").lower().strip(),
                            str(plan.get("button") or "left").lower(),
                            str(plan.get("clicks") or 1),
                        )
                    elif action == "press_keys":
                        sig = (
                            "press_keys",
                            "+".join(p.strip().lower() for p in str(plan.get("keys") or "").split("+") if p.strip()),
                        )
                    else:
                        sig = ("focus_window", str(plan.get("title_query") or plan.get("text") or "").strip().lower())
                    if sig == last_succeeded_sig:
                        done_summary = history[-1] if history else "Completed GUI task."
                        if callable(ui_finished):
                            try:
                                ui_finished(done_summary)
                            except Exception:
                                pass
                        return {
                            "success": True,
                            "operation": "run_pilot_task",
                            "steps_executed": step - 1,
                            "history": history,
                            "summary": done_summary,
                        }

                # Execute atomic action
                if action == "focus_window":
                    consecutive_scrolls = 0
                    tq = str(plan.get("title_query") or plan.get("text") or "").strip()
                    _emit_status(f'Pilot • Focusing "{tq}"')
                    if do_focus(tq):
                        self._preferred_target_title = tq
                        history.append(f'Focused "{tq}" (succeeded)')
                        sig = ("focus_window", tq.lower())
                        executed_signatures.add(sig)
                        last_succeeded_sig = sig
                    else:
                        history.append(f'Focus failed for "{tq}"')
                elif action == "click_element":
                    consecutive_scrolls = 0
                    center = self._element_center(elem)
                    if not center:
                        return {
                            "success": False,
                            "operation": "run_pilot_task",
                            "summary": f"Target UI element #{eid} is missing or has no bounding box.",
                        }
                    cx, cy = center
                    if not self._move_cursor_safely(do_move, ui_cursor, cx, cy):
                        return {
                            "success": False,
                            "aborted": True,
                            "operation": "run_pilot_task",
                            "summary": f"Pilot aborted: {self.monitor.abort_reason or 'Stopped by user.'}",
                        }
                    label = str((elem or {}).get("name") or f"#{eid}")[:36]
                    _emit_status(f'Pilot • Clicking "{label}"')
                    btn = str(plan.get("button") or "left").lower()
                    clicks = max(1, min(2, int(plan.get("clicks") or 1)))
                    do_click(cx, cy, button=btn, clicks=clicks)
                    self.monitor.record_pilot_cursor(cx, cy)
                    history.append(f'Clicked "{label}" (succeeded)')
                    sig = (
                        "click_element",
                        str(eid) if eid is not None else str((elem or {}).get("name") or "").lower().strip(),
                        btn,
                        str(clicks),
                    )
                    executed_signatures.add(sig)
                    last_succeeded_sig = sig
                elif action == "type_text":
                    consecutive_scrolls = 0
                    txt = _sanitize_single_navigation_text(str(plan.get("text") or ""))
                    if not txt:
                        continue
                    if elem is not None:
                        center = self._element_center(elem)
                        if center:
                            cx, cy = center
                            if not self._move_cursor_safely(do_move, ui_cursor, cx, cy):
                                return {
                                    "success": False,
                                    "aborted": True,
                                    "operation": "run_pilot_task",
                                    "summary": f"Pilot aborted: {self.monitor.abort_reason or 'Stopped by user.'}",
                                }
                            do_click(cx, cy, button="left", clicks=1)
                            self.monitor.record_pilot_cursor(cx, cy)
                    if _is_url_or_address_target(txt, elem):
                        do_keys("ctrl+a")
                        do_keys("backspace")
                        _sleep_interruptible(0.04)
                    _emit_status("Pilot • Typing text")
                    do_type(txt)
                    field_desc = f'"{elem.get("name")}"' if (elem and elem.get("name")) else f"#{eid}" if eid else "active field"
                    history.append(f'Typed "{txt}" into {field_desc} (succeeded)')
                    norm_txt = " ".join(txt.lower().split())
                    target_key = str(eid) if eid is not None else str((elem or {}).get("name") or "active").lower().strip()
                    sig = ("type_text", target_key, norm_txt)
                    executed_signatures.add(sig)
                    last_succeeded_sig = sig
                    last_typed_norm = norm_txt
                elif action == "press_keys":
                    consecutive_scrolls = 0
                    keys = str(plan.get("keys") or "")
                    if not keys:
                        continue
                    _emit_status(f"Pilot • Pressing {keys}")
                    do_keys(keys)
                    history.append(f'Pressed "{keys}" (succeeded)')
                    sig = (
                        "press_keys",
                        "+".join(p.strip().lower() for p in keys.split("+") if p.strip()),
                    )
                    executed_signatures.add(sig)
                    last_succeeded_sig = sig
                elif action == "scroll":
                    if consecutive_scrolls >= 2:
                        visible_preview = _extract_visible_headings_summary(elements)
                        done_summary = (
                            f"Scrolled to view content. Visible on screen: {visible_preview}."
                            if visible_preview
                            else "Finished scrolling the page."
                        )
                        if callable(ui_finished):
                            try:
                                ui_finished(done_summary)
                            except Exception:
                                pass
                        return {
                            "success": True,
                            "operation": "run_pilot_task",
                            "steps_executed": step - 1,
                            "remaining_steps": max(0, self.max_steps - (step - 1)),
                            "history": history,
                            "summary": done_summary,
                        }
                    consecutive_scrolls += 1
                    direction = str(plan.get("direction") or "down").lower()
                    bursts = max(2, min(6, int(plan.get("bursts") or 4)))
                    burst_units = max(120, min(600, int(plan.get("burst_units") or 400)))
                    echo_rects = do_echo_rects() if callable(do_echo_rects) else []
                    safe_pt = compute_safe_content_point(screen.get("rect"), echo_rects)
                    cx, cy = safe_pt if safe_pt else (None, None)
                    _emit_status(f"Pilot • Scrolling {direction}")
                    if cx is not None and cy is not None:
                        if not self._move_cursor_safely(do_move, ui_cursor, cx, cy):
                            return {
                                "success": False,
                                "aborted": True,
                                "operation": "run_pilot_task",
                                "summary": f"Pilot aborted: {self.monitor.abort_reason or 'Stopped by user.'}",
                            }
                    self._execute_scroll_bursts(
                        direction=direction,
                        bursts=bursts,
                        burst_units=burst_units,
                        cx=cx,
                        cy=cy,
                        do_scroll=do_scroll,
                    )
                    history.append(f"Scrolled {direction} (succeeded)")
                    last_succeeded_sig = ("scroll", direction)
                else:
                    return {
                        "success": False,
                        "operation": "run_pilot_task",
                        "summary": f"Unsupported Pilot action '{action}'. Stopped safely.",
                    }

                if self.monitor.abort_event.is_set():
                    reason = self.monitor.abort_reason or "Stopped by user."
                    if callable(ui_finished):
                        try:
                            ui_finished(f"Pilot aborted: {reason}")
                        except Exception:
                            pass
                    return {
                        "success": False,
                        "aborted": True,
                        "operation": "run_pilot_task",
                        "summary": f"Pilot aborted: {reason}",
                    }

            done_summary = f"Completed {self.max_steps} Pilot steps" + (f": {', '.join(history[-3:])}." if history else ".")
            if callable(ui_finished):
                try:
                    ui_finished(done_summary)
                except Exception:
                    pass
            return {
                "success": True,
                "operation": "run_pilot_task",
                "steps_executed": self.max_steps,
                "history": history,
                "summary": done_summary,
            }
        except Exception as exc:
            return {
                "success": False,
                "operation": "run_pilot_task",
                "summary": f"Pilot stopped safely after error: {type(exc).__name__}.",
            }
        finally:
            self.monitor.stop()
            if callable(ui_hide):
                try:
                    ui_hide()
                except Exception:
                    pass
            with _ACTIVE_PILOT_LOCK:
                if _ACTIVE_PILOT_CONTROLLER is self:
                    _ACTIVE_PILOT_CONTROLLER = None


def execute_confirmed_pilot_step(pending_step: Dict[str, Any], *, click_fn=None, key_fn=None) -> str:
    """Execute one previously gated high-risk Pilot step after explicit user 'yes' confirmation."""
    if not isinstance(pending_step, dict):
        return "No pending Pilot step to confirm."
    action = str(pending_step.get("action") or "").lower()
    plan = pending_step.get("plan") or {}
    elem = pending_step.get("element") or {}

    if action == "click_element":
        center = PilotController._element_center(elem)
        if not center:
            return "Could not execute confirmed Pilot click: target bounds unavailable."
        from execution.mouse import click as _default_click
        fn = click_fn or _default_click
        btn = str(plan.get("button") or "left").lower()
        clicks = max(1, min(2, int(plan.get("clicks") or 1)))
        res = fn(center[0], center[1], button=btn, clicks=clicks)
        label = str(elem.get("name") or "target")
        return f"Confirmed and clicked '{label}' ({res})."

    if action == "press_keys":
        keys = str(plan.get("keys") or "")
        fn = key_fn or _default_key_press
        res = fn(keys)
        return f"Confirmed key press '{keys}': {res}"

    return f"Unsupported confirmed Pilot step: {action}"


_COPILOT_LONG_TASK_RE = re.compile(
    r"\b(?:co-?pilot|workflow|multi-?step|step\s+by\s+step|sign\s*up|register|fill\s+out|form|checkout\s+flow)\b",
    re.IGNORECASE,
)


def is_copilot_long_task(instruction: str) -> bool:
    """Return True when instruction requests long multi-step Co-Pilot mode (20 steps / 90s)."""
    return bool(_COPILOT_LONG_TASK_RE.search(str(instruction or "")))


def run_pilot_task(
    instruction: str,
    max_steps: Optional[int] = None,
    total_timeout_s: Optional[float] = None,
) -> str:
    """Tool entrypoint to run a safe bounded Windows GUI Pilot/Co-Pilot task locally via UIA+OCR."""
    long_mode = is_copilot_long_task(instruction)
    chosen_steps = int(max_steps) if max_steps is not None else (20 if long_mode else 8)
    chosen_timeout = float(total_timeout_s) if total_timeout_s is not None else (90.0 if long_mode else 30.0)
    ctrl = PilotController(max_steps=chosen_steps, total_timeout_s=chosen_timeout)
    result = ctrl.run(instruction)
    return json.dumps(result, ensure_ascii=False)
