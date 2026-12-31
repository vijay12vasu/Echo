"""Regression tests for Wave 2:
1. Wave 1 live UX fixes (plain-text summaries never raw JSON, Z-order non-Echo targeting, WinRT OCR)
2. UIA-first + local WinRT OCR fallback screen inspector for Pilot (0 cloud screenshots)
3. Hard block on password fields, UAC/credential dialogs, password managers, banking/payment screens
4. Instant human-override kill switch (Escx2, mouse move > 45px, STOP pill)
5. High-risk confirmation gate for Send / Buy Now / Delete
6. Clean routing isolation from browser tabs, movies, brightness, clipboard, and Echo boxes
"""

import json
import os
from unittest.mock import MagicMock

from PySide6.QtWidgets import QApplication

from brain.ai.router import AIRouter
from brain.ai.tool_executor import ToolExecutor
from brain.brain import Brain
from brain.cognition.context_analyzer import ContextAnalyzer
from brain.cognition.intent_classifier import IntentClassifier
from brain.cognition.personality_engine import PersonalityEngine
from brain.cognition.profile_extractor import ProfileExtractor
from brain.memory.memory import Memory
from execution import applications as apps_mod
from execution import clipboard as clipboard_mod
from execution import pilot_mode as pilot_mod
from execution import pilot_screen as pilot_screen_mod
from execution import screen_vision as vision_mod
from interfaces.qt_pilot_overlay import PilotStatusPill


def _ensure_qapp():
    return QApplication.instance() or QApplication([])


def _make_brain(mem=None):
    b = object.__new__(Brain)
    b.running = True
    b.memory = mem or Memory()
    b.tool_executor = ToolExecutor()
    b.intent_classifier = IntentClassifier()
    b.context_analyzer = ContextAnalyzer(b.memory)
    b.personality = PersonalityEngine(b.memory)
    b.extractor = ProfileExtractor()
    b.conversation_state = MagicMock()
    b.observer = MagicMock()
    b.observer.get_snapshot.return_value.to_dict.return_value = {}
    b.observer.observe.return_value = {}
    b.context_builder = MagicMock()
    b.context_builder.build.return_value = {"vscode": None}
    b.summarizer = None
    b.orchestrator = None
    b.proactive_engine = None
    b._pending_action = None
    b._last_offered_action = None

    router = AIRouter.__new__(AIRouter)
    router.memory = b.memory
    router.conversation_state = None
    router.tool_executor = b.tool_executor
    router.force_local_mode = False
    router.online_provider_available = True
    router.override_provider = None
    router.last_used_provider = None
    router.last_used_status = None
    router._last_notified_route = None
    router._last_used_status = None
    router.on_status = None
    router._status_listeners = []
    router.providers = {}
    router.ollama = MagicMock(is_offline=True)
    router.consecutive_failures = 0
    router._fallback_idx = 0
    from brain.ai.health import ProviderHealthManager
    router.health = ProviderHealthManager()
    b.ai = router
    b.ai.generate_with_tools = MagicMock(side_effect=AssertionError("Cloud chat must NOT run unexpectedly!"))
    b.ai.generate = MagicMock(side_effect=AssertionError("Unexpected LLM call!"))
    return b


def test_wave1_live_fixes_plain_text_clipboard_screen_and_winrt_ocr_skipping_echo(tmp_path, monkeypatch):
    from PIL import Image
    shot_path = tmp_path / "chrome_target.png"
    Image.new("RGB", (200, 120), color=(255, 255, 255)).save(shot_path)

    b = _make_brain()

    # 1. Clipboard returns clean plain text (never {"success": ...} raw JSON)
    monkeypatch.setattr(clipboard_mod, "read_clipboard", lambda: "Project Handoff Checklist")
    clip_ans = b.think("what's in my clipboard?")
    assert not clip_ans.strip().startswith("{")
    assert '"success"' not in clip_ans
    assert "Project Handoff Checklist" in clip_ans

    # 2. Screen vision skips Echo PID, picks real non-Echo window, uses WinRT OCR first, returns clean text
    monkeypatch.setattr(
        vision_mod,
        "_get_topmost_non_echo_window",
        lambda exclude_pids=None: {
            "hwnd": 7777,
            "pid": 4321,
            "title": "Echo — Project Handoff Setup",
            "app": "chrome",
            "exe": "chrome.exe",
            "rect": (10, 10, 1210, 810),
        },
    )
    monkeypatch.setattr(vision_mod, "capture_screen_local", lambda hide_echo_window=True, bbox=None: str(shot_path))
    monkeypatch.setattr(vision_mod, "detect_ollama_vision_model", lambda host=vision_mod.OLLAMA_HOST: None)
    monkeypatch.setattr(
        vision_mod,
        "extract_winrt_ocr_lines",
        lambda image_path, timeout=3.0: [{"text": "Project Handoff Setup - Google Chrome", "bbox": [10, 10, 300, 35]}],
    )

    screen_ans = b.think("what's on my screen?")
    assert not screen_ans.strip().startswith("{")
    assert '"success"' not in screen_ans
    assert "pythonw" not in screen_ans.lower()
    assert "chrome — Echo — Project Handoff Setup" in screen_ans
    assert "Project Handoff Setup - Google Chrome" in screen_ans
    # No ollama pull nag when WinRT OCR succeeded cleanly
    assert "ollama pull" not in screen_ans.lower()


def test_pilot_uia_first_and_winrt_ocr_fallback_excludes_echo_and_never_uploads_screenshots(monkeypatch):
    # Test sparse UIA falling back cleanly to local WinRT OCR
    monkeypatch.setattr(
        pilot_screen_mod,
        "_find_window_by_title_or_topmost",
        lambda target_title=None, exclude_pids=None: {
            "hwnd": 8888,
            "pid": 9999,
            "title": "Custom Canvas App",
            "app": "canvas_app",
            "exe": "canvas_app.exe",
            "rect": (100, 100, 900, 700),
        },
    )

    class _EmptyUIA:
        @staticmethod
        def ControlFromHandle(_hwnd):
            return None

    class _FakeScope:
        def __enter__(self):
            return _EmptyUIA()

        def __exit__(self, *args):
            return False

    monkeypatch.setattr(pilot_screen_mod, "_uia_com_scope", lambda: _FakeScope())
    monkeypatch.setattr(pilot_screen_mod, "capture_screen_local", lambda hide_echo_window=True, bbox=None: "mock.png")
    monkeypatch.setattr(
        pilot_screen_mod,
        "extract_winrt_ocr_lines",
        lambda path, timeout=3.0: [
            {"text": "Connect Server", "bbox": [40, 60, 160, 90]},
            {"text": "Cancel", "bbox": [180, 60, 240, 90]},
        ],
    )

    res = pilot_screen_mod.inspect_active_window_elements(exclude_pids={os.getpid()})
    assert res["success"] is True
    assert res["used_ocr"] is True
    assert res["pid"] != os.getpid()
    assert len(res["elements"]) == 2
    assert res["elements"][0]["bbox"] == [140, 160, 260, 190]
    assert res["elements"][0]["source"] == "ocr"


def test_pilot_sensitive_context_hard_blocks_without_clicking_or_typing():
    # 1. Password field
    blocked, reason = pilot_screen_mod.detect_sensitive_context(
        "Sign in — Google Chrome",
        "https://accounts.example.com",
        [{"id": 1, "name": "Password", "control_type": "Edit", "is_password": True}],
    )
    assert blocked and "password" in reason.lower()

    # 2. Password manager / UAC / Banking
    for title, url in (
        ("Bitwarden Password Manager", ""),
        ("User Account Control", ""),
        ("Online Banking — Transfers", "https://chase.com/transfer"),
        ("Stripe Checkout", "https://checkout.stripe.com/pay/123"),
    ):
        blk, _ = pilot_screen_mod.detect_sensitive_context(title, url, [])
        assert blk is True, f"Expected hard block for {title}"

    # 3. PilotController refuses to run any clicks on sensitive window
    clicks = []
    ctrl = pilot_mod.PilotController(max_steps=4)
    res = ctrl.run(
        "click next",
        inspector_fn=lambda **_kw: {
            "success": True,
            "window_title": "1Password — Vault",
            "app": "1Password",
            "url": "",
            "elements": [{"id": 1, "name": "Unlock", "control_type": "Button", "bbox": [10, 10, 80, 40], "is_password": True}],
        },
        planner_fn=lambda **_kw: {"action": "click_element", "id": 1},
        click_fn=lambda *a, **kw: clicks.append((a, kw)),
        start_monitor=False,
    )
    assert res["success"] is False
    assert res.get("blocked") is True
    assert clicks == []


def test_pilot_emergency_kill_switch_esc_mouse_and_stop_pill():
    # 1. Double-Esc within 0.6s aborts immediately
    mon_esc = pilot_mod.PilotSafetyMonitor(double_esc_window_s=0.6)
    assert mon_esc.poll_once(now=10.0, esc_state=0x8000, cursor_pos=(0, 0)) is False  # 1st down
    assert mon_esc.poll_once(now=10.05, esc_state=0x0000, cursor_pos=(0, 0)) is False  # up
    assert mon_esc.poll_once(now=10.2, esc_state=0x8000, cursor_pos=(0, 0)) is True   # 2nd down
    assert mon_esc.abort_event.is_set()
    assert "Esc" in mon_esc.abort_reason

    # 2. Physical mouse move > 45 px aborts immediately
    mon_mouse = pilot_mod.PilotSafetyMonitor(mouse_threshold_px=45.0)
    mon_mouse.mark_expected_cursor(500, 500)
    assert mon_mouse.poll_once(now=1.0, esc_state=0, cursor_pos=(510, 510)) is False  # within jitter tolerance
    assert mon_mouse.poll_once(now=1.1, esc_state=0, cursor_pos=(560, 500)) is True   # 60 px > 45 px
    assert mon_mouse.abort_event.is_set()
    assert "mouse" in mon_mouse.abort_reason.lower()

    # 3. PilotStatusPill STOP button aborts live PilotController without touching clicks
    _ensure_qapp()
    ctrl = pilot_mod.PilotController(max_steps=5)
    pill = PilotStatusPill(stop_callback=lambda: ctrl.stop("Stopped via Pilot STOP pill."))
    clicks = []

    def _planner_clicks_after_stop(**_kw):
        pill.stop_btn.click()
        return {"action": "click_element", "id": 1}

    res = ctrl.run(
        "click Search",
        inspector_fn=lambda **_kw: {
            "success": True,
            "window_title": "Chrome",
            "app": "chrome",
            "url": "https://example.com",
            "elements": [{"id": 1, "name": "Search", "control_type": "Edit", "bbox": [100, 100, 300, 130], "is_password": False}],
        },
        planner_fn=_planner_clicks_after_stop,
        click_fn=lambda *a, **kw: clicks.append(a),
        start_monitor=False,
    )
    pill.close()
    assert res["success"] is False
    assert res.get("aborted") is True
    assert clicks == []


def test_pilot_high_risk_confirmation_gate_via_toolexecutor(monkeypatch):
    b = _make_brain()
    clicks = []

    monkeypatch.setattr(
        pilot_screen_mod,
        "inspect_active_window_elements",
        lambda **_kw: {
            "success": True,
            "window_title": "Compose Email — Mail",
            "app": "chrome",
            "url": "https://mail.example.com",
            "elements": [{"id": 1, "name": "Send", "control_type": "Button", "bbox": [400, 500, 460, 530], "is_password": False}],
        },
    )
    # Planner asks to click "Send" button
    b.ai.generate = MagicMock(return_value='{"action": "click_element", "id": 1}')

    from execution import mouse as mouse_mod
    monkeypatch.setattr(mouse_mod, "click", lambda *a, **kw: clicks.append(a) or "Clicked")

    reply = b.think("pilot: click the send button in mail")
    assert "confirmation required" in reply.lower()
    assert "send" in reply.lower()
    assert b._pending_action is not None
    assert b._pending_action["name"] == "pilot_confirm"
    assert clicks == []

    # User explicitly confirms -> executes the click step cleanly
    confirm_reply = b.think("yes")
    assert "confirmed and clicked" in confirm_reply.lower()
    assert len(clicks) == 1


def test_pilot_routing_isolation_from_browser_movies_brightness_clipboard_and_boxes(monkeypatch):
    b = _make_brain()
    pilot_calls = []

    tools_mod = __import__("brain.ai.tools", fromlist=["TOOL_FUNCTIONS"])
    monkeypatch.setitem(
        tools_mod.TOOL_FUNCTIONS,
        "run_pilot_task",
        lambda instruction, max_steps=8: pilot_calls.append(instruction) or json.dumps({"success": True, "summary": f"Pilot ran: {instruction}"}),
    )
    b.tool_executor = ToolExecutor()
    b.ai.tool_executor = b.tool_executor

    # Non-Pilot routes must NEVER route to Pilot
    seen_tools = []
    orig_exec = b.tool_executor.execute

    def _safe_exec(name, args=None):
        seen_tools.append(name)
        if name == "run_pilot_task":
            return orig_exec(name, args or {})
        return json.dumps({"success": True, "summary": f"OK:{name}"})

    monkeypatch.setattr(b.tool_executor, "execute", _safe_exec)

    from brain.ai.router import parse_casual_box_request, parse_temp_box_leader_command

    for non_pilot in (
        "list browser tabs",
        "how many movies do i have?",
        "set brightness to 50",
        "what's in my clipboard?",
        "close notepad",
        "what's on my screen?",
    ):
        b.think(non_pilot)

    for box_phrase in ("create 2 box", "close all box", "delete unused echochats"):
        assert (
            parse_casual_box_request(box_phrase) > 0
            or parse_temp_box_leader_command(box_phrase) is not None
        )
        assert b.ai._try_pilot_route(box_phrase, box_phrase, box_phrase) is None

    assert "run_pilot_task" not in seen_tools
    assert pilot_calls == []

    # Explicit Pilot request routes to run_pilot_task and outputs clean plain summary (not raw JSON)
    ans = b.think("pilot: click search bar and type echo")
    assert ans == "Pilot ran: click search bar and type echo"
    assert not ans.strip().startswith("{")
    assert pilot_calls == ["click search bar and type echo"]


def test_pilot_scroll_focuses_targets_safe_content_area_and_releases_lock():
    # Echo's visible window sits over the default 60%, 50% center (600, 400) inside Chrome's rect
    chrome_rect = (0, 0, 1200, 900)
    echo_rects = [(550, 350, 900, 600)]
    pt = pilot_screen_mod.compute_safe_content_point(chrome_rect, echo_rects)
    assert pt is not None
    assert 0 <= pt[0] <= 1200 and 0 <= pt[1] <= 900
    assert not (550 <= pt[0] <= 900 and 350 <= pt[1] <= 600)

    focused = []
    moved = []
    scrolled = []
    hidden = []

    ctrl = pilot_mod.PilotController(max_steps=8)
    res = ctrl.run(
        "scroll down in chrome",
        focus_fn=lambda app: focused.append(app) or True,
        inspector_fn=lambda **_kw: {
            "success": True,
            "window_title": "Project Page — Google Chrome",
            "app": "chrome",
            "url": "https://example.com",
            "rect": chrome_rect,
            "elements": [],
        },
        echo_rects_fn=lambda: echo_rects,
        move_fn=lambda x, y: moved.append((x, y)),
        scroll_fn=lambda direction, amount, x=None, y=None: scrolled.append((direction, amount, x, y)),
        on_hide=lambda: hidden.append("hide"),
        start_monitor=True,
    )
    assert res["success"] is True
    assert res["steps_executed"] == 1
    assert focused == ["chrome"]
    assert moved == [pt]
    assert scrolled == [("down", 5, pt[0], pt[1])]
    assert hidden == ["hide"]
    assert pilot_mod.get_active_pilot_controller() is None

    # A second Pilot scroll task must run immediately afterward without "already running" lockups
    ctrl2 = pilot_mod.PilotController(max_steps=8)
    res2 = ctrl2.run(
        "scroll up in chrome",
        focus_fn=lambda app: focused.append(app) or True,
        inspector_fn=lambda **_kw: {
            "success": True,
            "window_title": "Project Page — Google Chrome",
            "app": "chrome",
            "url": "https://example.com",
            "rect": chrome_rect,
            "elements": [],
        },
        echo_rects_fn=lambda: echo_rects,
        move_fn=lambda x, y: moved.append((x, y)),
        scroll_fn=lambda direction, amount, x=None, y=None: scrolled.append((direction, amount, x, y)),
        on_hide=lambda: hidden.append("hide2"),
        start_monitor=False,
    )
    assert res2["success"] is True
    assert scrolled[-1][0] == "up"
    assert pilot_mod.get_active_pilot_controller() is None


def test_pilot_timeout_and_exception_cleanup_releases_lock_and_hides_overlay():
    import threading
    import time

    hidden = []

    # 1. Crashing inspector -> cleans up lock, stops monitor, hides overlay
    ctrl_crash = pilot_mod.PilotController(max_steps=4)

    def _boom(**_kw):
        raise RuntimeError("UIA COM crash")

    res_crash = ctrl_crash.run(
        "click Save",
        inspector_fn=_boom,
        on_hide=lambda: hidden.append("crash_hide"),
        start_monitor=False,
    )
    assert res_crash["success"] is False
    assert "RuntimeError" in res_crash["summary"]
    assert hidden == ["crash_hide"]
    assert pilot_mod.get_active_pilot_controller() is None

    # 2. Planner exceeding hard deadline -> times out cleanly and releases lock
    ctrl_timeout = pilot_mod.PilotController(max_steps=4, step_timeout=0.5, total_timeout_s=1.0)
    ctrl_timeout.deadline_at = 0.0  # force clean timeout via slow router
    fake_router = MagicMock()
    fake_router.generate.side_effect = lambda *_a, **_kw: time.sleep(1.5) or '{"action":"done","summary":"late"}'
    res_to = ctrl_timeout.run(
        "click Search",
        ai_router=fake_router,
        inspector_fn=lambda **_kw: {
            "success": True,
            "window_title": "Notepad",
            "app": "notepad",
            "url": "",
            "rect": (0, 0, 800, 600),
            "elements": [{"id": 1, "name": "Search", "control_type": "Edit", "bbox": [10, 10, 100, 40], "is_password": False}],
        },
        on_hide=lambda: hidden.append("timeout_hide"),
        start_monitor=False,
    )
    assert res_to["success"] is False
    assert "timed out" in res_to["summary"].lower()
    assert "timeout_hide" in hidden
    assert pilot_mod.get_active_pilot_controller() is None

    # 3. Stale dead-thread lock guard: simulate orphaned controller from a crashed thread -> auto-cleared cleanly
    stale = pilot_mod.PilotController()
    dead_thread = threading.Thread(target=lambda: None)
    dead_thread.start()
    dead_thread.join()
    stale.owner_thread = dead_thread
    stale.deadline_at = time.monotonic() + 60.0
    pilot_mod._ACTIVE_PILOT_CONTROLLER = stale
    try:
        fresh = pilot_mod.PilotController()
        res_fresh = fresh.run(
            "click Done",
            inspector_fn=lambda **_kw: {
                "success": True,
                "window_title": "Chrome",
                "app": "chrome",
                "url": "https://example.com",
                "rect": (0, 0, 800, 600),
                "elements": [{"id": 1, "name": "Done", "control_type": "Button", "bbox": [10, 10, 60, 40], "is_password": False}],
            },
            planner_fn=lambda **_kw: {"action": "done", "summary": "Recovered stale lock."},
            start_monitor=False,
        )
        assert res_fresh["success"] is True
        assert res_fresh["summary"] == "Recovered stale lock."
    finally:
        pilot_mod._ACTIVE_PILOT_CONTROLLER = None


def test_failed_tool_json_responses_never_leak_raw_json(monkeypatch):
    b = _make_brain()
    tools_mod = __import__("brain.ai.tools", fromlist=["TOOL_FUNCTIONS"])
    monkeypatch.setitem(
        tools_mod.TOOL_FUNCTIONS,
        "run_pilot_task",
        lambda instruction, max_steps=8: json.dumps({
            "success": False,
            "summary": "Another Pilot task is already running. Say 'stop pilot' or press Esc twice to stop it.",
        }),
    )
    monkeypatch.setitem(
        tools_mod.TOOL_FUNCTIONS,
        "read_clipboard_text",
        lambda: json.dumps({
            "success": False,
            "error": "Clipboard access temporarily denied.",
        }),
    )
    b.tool_executor = ToolExecutor()
    b.ai.tool_executor = b.tool_executor

    pilot_fail = b.think("pilot: scroll down in chrome")
    assert not pilot_fail.strip().startswith("{")
    assert '"success"' not in pilot_fail
    assert "Another Pilot task is already running" in pilot_fail

    clip_fail = b.think("what's in my clipboard?")
    assert not clip_fail.strip().startswith("{")
    assert '"success"' not in clip_fail
    assert "Clipboard access temporarily denied." in clip_fail
