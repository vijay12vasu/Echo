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

_OUTBOUND_CONTEXT_RE = re.compile(
    r"\b(?:compose|reply|comment|message|tweet|post|email|checkout|payment|send)\b",
    re.IGNORECASE,
)

_PILOT_PLANNER_PROMPT = """You are Echo's Safe Windows GUI Pilot.
Look at ONLY the text-only UIA/OCR elements of the user's open desktop window and choose the NEXT single step toward the goal.

Reply with ONE compact JSON object ONLY (no markdown, no explanation outside JSON):
Allowed actions:
- {{"action": "focus_window", "title_query": "<app or title>"}}
- {{"action": "click_element", "id": <int>, "button": "left", "clicks": 1}}
- {{"action": "type_text", "id": <int or null>, "text": "<string>"}}
- {{"action": "press_keys", "keys": "<e.g. enter | ctrl+t | ctrl+l | pagedown>"}}
- {{"action": "scroll", "direction": "down|up", "amount": 3}}
- {{"action": "done", "summary": "<concise summary of completed result>"}}

Rules:
- Reuse already-open windows first before looking elsewhere.
- Only use element ids that appear in ELEMENTS below.
- Never enter passwords, PINs, OTPs, or payment details.
- Stop cleanly with action="done" as soon as the goal is achieved on screen.

USER GOAL: {instruction}
STEP: {step}/{max_steps}
RECENT ACTIONS: {history}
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
) -> None:
    """Register Qt GUI-thread-safe overlay callbacks controlled by EchoUIController."""
    with _UI_CALLBACKS_LOCK:
        _UI_CALLBACKS["on_status"] = on_status
        _UI_CALLBACKS["on_cursor"] = on_cursor
        _UI_CALLBACKS["on_hide"] = on_hide
        _UI_CALLBACKS["on_finished"] = on_finished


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
    """Instant human-override watcher: aborts on Escx2, unexpected cursor delta > 45 px, or STOP pill."""

    def __init__(
        self,
        *,
        mouse_threshold_px: float = 45.0,
        double_esc_window_s: float = 0.6,
        poll_interval_s: float = 0.025,
    ):
        self.abort_event = threading.Event()
        self.abort_reason = ""
        self.mouse_threshold_px = float(mouse_threshold_px)
        self.double_esc_window_s = float(double_esc_window_s)
        self.poll_interval_s = float(poll_interval_s)
        self.expected_cursor: Optional[Tuple[int, int]] = None
        self._pilot_moving = False
        self._esc_presses: List[float] = []
        self._esc_was_down = False
        self._stop_polling = threading.Event()
        self._thread: Optional[threading.Thread] = None
        self._lock = threading.Lock()

    def trigger_abort(self, reason: str) -> None:
        with self._lock:
            if not self.abort_reason:
                self.abort_reason = str(reason or "Stopped by user.")
            self.abort_event.set()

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

        cur_time = time.monotonic() if now is None else float(now)

        # 1. Double-Esc check (rising edge within double_esc_window_s)
        raw_esc = _esc_async_state_win() if esc_state is None else int(esc_state)
        is_down = bool(raw_esc & 0x8000)
        pressed_since_last = bool(raw_esc & 0x0001)
        rising = (is_down and not self._esc_was_down) or (not self._esc_was_down and pressed_since_last)
        if rising:
            self._esc_presses = [t for t in self._esc_presses if (cur_time - t) <= self.double_esc_window_s]
            self._esc_presses.append(cur_time)
            if len(self._esc_presses) >= 2:
                self.trigger_abort("Stopped: Esc pressed twice.")
                return True
        self._esc_was_down = is_down

        # 2. Physical human mouse movement check (> 45 px away from Pilot's expected cursor)
        with self._lock:
            moving = self._pilot_moving
            exp = self.expected_cursor
        if not moving and exp is not None:
            cx, cy = _get_cursor_pos_win() if cursor_pos is None else (int(cursor_pos[0]), int(cursor_pos[1]))
            dist = math.hypot(cx - exp[0], cy - exp[1])
            if dist > self.mouse_threshold_px:
                self.trigger_abort("Stopped: Human mouse movement detected.")
                return True

        return False

    def start(self) -> None:
        if self._thread is not None and self._thread.is_alive():
            return
        # Flush stale pre-run Esc latch cleanly
        _esc_async_state_win()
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


def _parse_simple_scroll_command(instruction: str) -> Optional[Dict[str, Any]]:
    """Detect unambiguous single-step scroll commands so they execute directly in <1s without multi-step LLM hangs."""
    raw = " ".join(str(instruction or "").strip().split())
    if not raw:
        return None
    low = raw.lower().rstrip(".!?")
    # Multi-clause commands go through normal planner loop
    if re.search(r"\b(?:then|and|click|type|open|close|search)\b", low):
        return None

    m = re.fullmatch(
        r"(?:please\s+)?scroll\s+(?:(to\s+(?:the\s+)?bottom|to\s+(?:the\s+)?top)|"
        r"(down|up)(?:\s+(more|a\s+lot|farther|further))?)"
        r"(?:\s+(?:more|a\s+lot))?"
        r"(?:\s+(?:in|on)\s+(?:the\s+)?(.+?))?",
        low,
    )
    if not m:
        return None

    edge = m.group(1)
    if edge:
        direction = "down" if "bottom" in edge else "up"
        amount = 25
    else:
        direction = str(m.group(2) or "down").lower()
        boost = bool(m.group(3) or re.search(r"\b(?:more|a\s+lot)\b", low))
        amount = 10 if boost else 5

    target_app = (m.group(4) or "").strip() or None
    return {"direction": direction, "amount": amount, "target_app": target_app}


def _default_key_press(keys_str: str) -> str:
    from execution.keyboard import hotkey, press_key
    parts = [p.strip().lower() for p in str(keys_str or "").split("+") if p.strip()]
    if not parts:
        return "No keys provided."
    if len(parts) == 1:
        return press_key(parts[0])
    return hotkey(parts)


class PilotController:
    """Bounded, step-by-step safe GUI automation runner."""

    def __init__(
        self,
        *,
        max_steps: int = 8,
        step_timeout: float = 8.0,
        total_timeout_s: float = 25.0,
        monitor: Optional[PilotSafetyMonitor] = None,
    ):
        self.max_steps = max(1, min(int(max_steps or 8), 8))
        self.step_timeout = max(0.5, min(float(step_timeout or 8.0), 15.0))
        self.total_timeout_s = max(1.0, min(float(total_timeout_s or 25.0), 60.0))
        self.monitor = monitor or PilotSafetyMonitor()
        self._preferred_target_title: Optional[str] = None
        self._last_plan_timed_out = False
        self.owner_thread: Optional[threading.Thread] = None
        self.deadline_at: float = 0.0

    def is_alive(self) -> bool:
        """Return True only if owner thread is still live and before the hard deadline."""
        if self.deadline_at > 0 and time.monotonic() >= self.deadline_at:
            return False
        t = self.owner_thread
        if t is not None and not t.is_alive():
            return False
        return True

    def stop(self, reason: str = "Stopped by user.") -> None:
        self.monitor.trigger_abort(reason)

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
        lines = []
        for el in elements[:60]:
            if not isinstance(el, dict):
                continue
            eid = el.get("id")
            name = str(el.get("name") or "").replace("\n", " ").strip()[:80]
            ctype = str(el.get("control_type") or "Control")
            bbox = el.get("bbox") or []
            src = el.get("source") or "uia"
            pwd_tag = " [PASSWORD]" if el.get("is_password") else ""
            lines.append(f"#{eid} {ctype}: \"{name}\" rect={bbox} ({src}){pwd_tag}")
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

        prompt = _PILOT_PLANNER_PROMPT.format(
            instruction=instruction,
            step=step,
            max_steps=self.max_steps,
            history=", ".join(history[-4:]) if history else "none",
            window_title=str(screen.get("window_title") or ""),
            app=str(screen.get("app") or ""),
            url=str(screen.get("url") or ""),
            elements_text=self._format_elements_for_planner(screen.get("elements") or []),
        )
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
        worker = threading.Thread(target=_call_router, name="EchoPilotPlanner", daemon=True)
        worker.start()
        worker.join(timeout=wait_budget)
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
        start_monitor: bool = True,
    ) -> Dict[str, Any]:
        global _ACTIVE_PILOT_CONTROLLER
        from execution.pilot_screen import (
            compute_safe_content_point,
            detect_sensitive_context,
            focus_target_window,
            get_echo_window_rects,
            inspect_active_window_elements,
        )
        from execution.keyboard import type_text as _default_type
        from execution.mouse import click as _default_click, move_cursor as _default_move, scroll as _default_scroll

        inspect = inspector_fn or inspect_active_window_elements
        do_click = click_fn or _default_click
        do_type = type_fn or _default_type
        do_keys = key_fn or _default_key_press
        do_move = move_fn or _default_move
        do_echo_rects = echo_rects_fn or get_echo_window_rects
        do_scroll = scroll_fn or (
            lambda direction, amount=5, x=None, y=None: _default_scroll(
                -abs(int(amount)) if str(direction).lower() == "down" else abs(int(amount)),
                x=x,
                y=y,
            )
        )
        do_focus = focus_fn or _default_focus_window

        with _UI_CALLBACKS_LOCK:
            ui_status = on_status or _UI_CALLBACKS.get("on_status")
            ui_cursor = on_cursor or _UI_CALLBACKS.get("on_cursor")
            ui_hide = on_hide or _UI_CALLBACKS.get("on_hide")
            ui_finished = _UI_CALLBACKS.get("on_finished")

        def _emit_status(msg: str) -> None:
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
                        "summary": "Another Pilot task is already running. Say 'stop pilot' or press Esc twice to stop it.",
                    }
                # Stale / expired previous controller: clear cleanly so Echo never wedges
                try:
                    prev.monitor.trigger_abort("Replaced by new Pilot task.")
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
        if start_monitor:
            self.monitor.start()

        try:
            # Fast 1-step direct path for unambiguous scroll requests ("scroll down in chrome", "scroll up")
            simple_scroll = _parse_simple_scroll_command(instruction) if planner_fn is None else None
            if simple_scroll is not None:
                direction = simple_scroll["direction"]
                amount = simple_scroll["amount"]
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
                self._invoke_scroll(do_scroll, direction, amount, cx, cy)
                target_label = str(screen_meta.get("app") or target_app or win_title or "window")
                summary = f"Scrolled {direction} in {target_label}."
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
            for step in range(1, self.max_steps + 1):
                if time.monotonic() >= self.deadline_at:
                    return {
                        "success": False,
                        "timed_out": True,
                        "operation": "run_pilot_task",
                        "summary": "Pilot timed out cleanly and stopped.",
                    }
                if self.monitor.abort_event.is_set():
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
                        "summary": "I couldn't inspect any controls on the target window.",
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

                plan = self._plan_next_step(
                    instruction=instruction,
                    step=step,
                    screen=screen,
                    history=history,
                    ai_router=ai_router,
                    planner_fn=planner_fn,
                )
                if not plan or not isinstance(plan, dict):
                    did_timeout = bool(self._last_plan_timed_out or time.monotonic() >= self.deadline_at)
                    msg = (
                        "Pilot timed out while planning the next step."
                        if did_timeout
                        else "Pilot could not determine the next safe GUI step."
                    )
                    return {
                        "success": False,
                        "timed_out": did_timeout,
                        "operation": "run_pilot_task",
                        "summary": msg,
                    }

                if self.monitor.abort_event.is_set():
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

                # Execute atomic action
                if action == "focus_window":
                    tq = str(plan.get("title_query") or plan.get("text") or "").strip()
                    _emit_status(f"Pilot • Focusing \"{tq}\"")
                    if do_focus(tq):
                        self._preferred_target_title = tq
                        history.append(f"focused {tq}")
                    else:
                        history.append(f"focus failed for {tq}")
                elif action == "click_element":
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
                    _emit_status(f"Pilot • Clicking \"{label}\"")
                    btn = str(plan.get("button") or "left").lower()
                    clicks = max(1, min(2, int(plan.get("clicks") or 1)))
                    do_click(cx, cy, button=btn, clicks=clicks)
                    self.monitor.record_pilot_cursor(cx, cy)
                    history.append(f"clicked {label}")
                elif action == "type_text":
                    txt = str(plan.get("text") or "")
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
                    _emit_status("Pilot • Typing text")
                    do_type(txt)
                    history.append(f"typed into #{eid or 'active'}")
                elif action == "press_keys":
                    keys = str(plan.get("keys") or "")
                    if not keys:
                        continue
                    _emit_status(f"Pilot • Pressing {keys}")
                    do_keys(keys)
                    history.append(f"pressed {keys}")
                elif action == "scroll":
                    direction = str(plan.get("direction") or "down").lower()
                    amount = max(5, min(25, int(plan.get("amount") or 5)))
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
                    self._invoke_scroll(do_scroll, direction, amount, cx, cy)
                    history.append(f"scrolled {direction}")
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


def run_pilot_task(instruction: str, max_steps: int = 8) -> str:
    """Tool entrypoint to run a safe bounded Windows GUI Pilot task locally via UIA+OCR."""
    ctrl = PilotController(max_steps=max_steps)
    result = ctrl.run(instruction)
    return json.dumps(result, ensure_ascii=False)
