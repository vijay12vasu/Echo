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
    # 1. Single-Esc (held 0x8000 OR latched 0x0001) aborts immediately and triggers on_abort
    abort_signals = []
    mon_esc = pilot_mod.PilotSafetyMonitor(on_abort=lambda: abort_signals.append("abort"))
    assert mon_esc.poll_once(now=10.0, esc_state=0x8000, cursor_pos=(0, 0)) is True
    assert mon_esc.abort_event.is_set()
    assert "Esc" in mon_esc.abort_reason
    assert abort_signals == ["abort"]

    mon_latch = pilot_mod.PilotSafetyMonitor()
    assert mon_latch.poll_once(now=10.0, esc_state=0x0001, cursor_pos=(0, 0)) is True
    assert mon_latch.abort_event.is_set()

    # 2. Physical mouse move > 45 px aborts immediately
    mon_mouse = pilot_mod.PilotSafetyMonitor(mouse_threshold_px=45.0)
    mon_mouse.mark_expected_cursor(500, 500)
    assert mon_mouse.poll_once(now=1.0, esc_state=0, cursor_pos=(510, 510)) is False  # within jitter tolerance
    assert mon_mouse.poll_once(now=1.1, esc_state=0, cursor_pos=(560, 500)) is True   # 60 px > 45 px
    assert mon_mouse.abort_event.is_set()
    assert "mouse" in mon_mouse.abort_reason.lower()

    # 3. PilotStatusPill End button hides pill immediately and aborts live PilotController
    _ensure_qapp()
    ctrl = pilot_mod.PilotController(max_steps=5)
    pill = PilotStatusPill(stop_callback=lambda: ctrl.stop("Stopped via Pilot End pill."))
    pill.show_status("Pilot • Testing")
    clicks = []

    def _planner_clicks_after_stop(**_kw):
        pill.stop_btn.click()
        assert pill.isVisible() is False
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


def test_pilot_scroll_focuses_targets_safe_content_area_and_releases_lock(monkeypatch):
    # Echo's visible window sits over the default 60%, 50% center (600, 400) inside Chrome's rect
    chrome_rect = (0, 0, 1200, 900)
    echo_rects = [(550, 350, 900, 600)]
    pt = pilot_screen_mod.compute_safe_content_point(chrome_rect, echo_rects)
    assert pt is not None
    assert 0 <= pt[0] <= 1200 and 0 <= pt[1] <= 900
    assert not (550 <= pt[0] <= 900 and 350 <= pt[1] <= 600)

    monkeypatch.setattr(pilot_mod, "_get_cursor_pos_win", lambda: pt)
    monkeypatch.setattr(pilot_mod, "_esc_async_state_win", lambda: 0)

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
    assert len(scrolled) == 4
    assert all(s[0] == "down" and (s[2], s[3]) == pt for s in scrolled)
    assert sum(abs(s[1]) for s in scrolled) >= 1200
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


def test_pilot_natural_triggers_without_prefix_and_strict_exclusions(monkeypatch):
    b = _make_brain()
    tools_mod = __import__("brain.ai.tools", fromlist=["TOOL_FUNCTIONS"])
    calls = []

    for tname in ("run_pilot_task", "pause_pilot_task", "resume_pilot_task", "stop_pilot_task"):
        def _make_stub(name):
            def _stub(**kwargs):
                calls.append((name, kwargs))
                return json.dumps({"success": True, "summary": f"Stub {name}"})
            return _stub
        monkeypatch.setitem(tools_mod.TOOL_FUNCTIONS, tname, _make_stub(tname))

    b.tool_executor = ToolExecutor()
    b.ai.tool_executor = b.tool_executor

    # Natural triggers WITHOUT "pilot:" must route cleanly to Pilot
    natural_scroll_and_gui = [
        "scroll down",
        "scroll up",
        "scroll down in chrome",
        "scroll up in notepad",
        "scroll down more",
        "scroll down a little",
        "scroll to bottom",
        "scroll to top",
        "click the search bar and type echo",
        "type hello in notepad",
        "click on Save in Notepad",
    ]
    for q in natural_scroll_and_gui:
        calls.clear()
        b.ai.generate = MagicMock(return_value="should not use LLM")
        res = b.ai._deterministic_route(q)
        assert res is not None, f"Expected natural Pilot route for {q!r}"
        assert calls and calls[0][0] == "run_pilot_task", f"Expected run_pilot_task for {q!r}, got {calls}"

    # Explicit Pilot pause/resume/end control commands
    for q, expected_tool in [
        ("pause pilot", "pause_pilot_task"),
        ("resume pilot", "resume_pilot_task"),
        ("end pilot", "stop_pilot_task"),
        ("stop pilot", "stop_pilot_task"),
    ]:
        calls.clear()
        res = b.ai._deterministic_route(q)
        assert res is not None and calls == [(expected_tool, {})], (q, calls)

    # Bare pause/resume/stop/end must NOT hijack Pilot when NO Pilot task is active
    pilot_mod._ACTIVE_PILOT_CONTROLLER = None
    for q in ("pause", "resume", "stop", "end"):
        res_idle = b.ai._try_pilot_route(q, q, q)
        assert res_idle is None, f"Bare {q!r} should not match Pilot when idle"

    # Bare pause/resume/stop/end MUST control Pilot when a Pilot task IS active
    fake_ctrl = pilot_mod.PilotController()
    pilot_mod._ACTIVE_PILOT_CONTROLLER = fake_ctrl
    try:
        for q, expected_tool in [
            ("pause", "pause_pilot_task"),
            ("resume", "resume_pilot_task"),
            ("stop", "stop_pilot_task"),
            ("end", "stop_pilot_task"),
        ]:
            calls.clear()
            res_active = b.ai._deterministic_route(q)
            assert res_active is not None and calls == [(expected_tool, {})], (q, calls)
    finally:
        pilot_mod._ACTIVE_PILOT_CONTROLLER = None

    # Conceptual, Start button, Echo boxes, Chrome tabs, hardware, clipboard, screen, basic open/close MUST stay excluded
    excluded = [
        "how do I scroll in python?",
        "what does click mean?",
        "Click the Start button.",
        "create 2 box",
        "close all box",
        "delete unused echochats",
        "list browser tabs",
        "set brightness to 50",
        "what's in my clipboard?",
        "what's on my screen?",
        "open chrome",
        "close notepad",
    ]
    for q in excluded:
        calls.clear()
        p_low = q.lower().strip()
        p_clean = "".join(ch for ch in p_low if ch.isalnum() or ch.isspace())
        assert b.ai._try_pilot_route(q, p_low, p_clean) is None, f"Should exclude {q!r} from Pilot"


def test_pilot_scroll_distances_edge_keys_and_mid_burst_abort():
    # A little -> ~480 units (2 bursts x 240); More -> ~3000 units (6 bursts x 500)
    little_scrolled = []
    more_scrolled = []
    edge_keys = []

    res_little = pilot_mod.PilotController().run(
        "scroll down a little",
        focus_fn=lambda _a: True,
        inspector_fn=lambda **_kw: {"success": True, "window_title": "Chrome", "app": "chrome", "url": "", "rect": (0, 0, 1000, 800), "elements": []},
        echo_rects_fn=lambda: [],
        move_fn=lambda _x, _y: None,
        scroll_fn=lambda d, u, x=None, y=None: little_scrolled.append((d, u)),
        start_monitor=False,
    )
    assert res_little["success"] is True
    assert 400 <= sum(u for _, u in little_scrolled) <= 600

    res_more = pilot_mod.PilotController().run(
        "scroll down more in chrome",
        focus_fn=lambda _a: True,
        inspector_fn=lambda **_kw: {"success": True, "window_title": "Chrome", "app": "chrome", "url": "", "rect": (0, 0, 1000, 800), "elements": []},
        echo_rects_fn=lambda: [],
        move_fn=lambda _x, _y: None,
        scroll_fn=lambda d, u, x=None, y=None: more_scrolled.append((d, u)),
        start_monitor=False,
    )
    assert res_more["success"] is True
    assert sum(u for _, u in more_scrolled) >= 2500

    res_edge = pilot_mod.PilotController().run(
        "scroll to bottom",
        focus_fn=lambda _a: True,
        inspector_fn=lambda **_kw: {"success": True, "window_title": "Chrome", "app": "chrome", "url": "", "rect": (0, 0, 1000, 800), "elements": []},
        echo_rects_fn=lambda: [],
        move_fn=lambda _x, _y: None,
        key_fn=lambda k: edge_keys.append(k) or "OK",
        start_monitor=False,
    )
    assert res_edge["success"] is True
    assert edge_keys == ["ctrl+end"]

    # Mid-burst single-Esc abort stops remaining bursts immediately
    burst_ctrl = pilot_mod.PilotController()
    aborted_bursts = []

    def _scroll_and_abort(d, u, x=None, y=None):
        aborted_bursts.append((d, u))
        if len(aborted_bursts) == 1:
            burst_ctrl.monitor.poll_once(esc_state=0x8000, cursor_pos=(0, 0))

    res_mid_abort = burst_ctrl.run(
        "scroll down more",
        focus_fn=lambda _a: True,
        inspector_fn=lambda **_kw: {"success": True, "window_title": "Chrome", "app": "chrome", "url": "", "rect": (0, 0, 1000, 800), "elements": []},
        echo_rects_fn=lambda: [],
        move_fn=lambda _x, _y: None,
        scroll_fn=_scroll_and_abort,
        start_monitor=False,
    )
    assert res_mid_abort["success"] is False
    assert res_mid_abort.get("aborted") is True
    assert len(aborted_bursts) == 1


def test_pilot_pause_resume_and_end_pill_controls():
    import threading
    import time

    _ensure_qapp()
    statuses = []
    hidden = []
    ctrl = pilot_mod.PilotController(max_steps=5, total_timeout_s=2.0)

    # Wire real PilotStatusPill Pause/Resume & End buttons against ctrl
    pill = PilotStatusPill(
        pause_callback=ctrl.toggle_pause,
        stop_callback=lambda: (ctrl.stop("Ended via pill."), hidden.append("pill_hide")),
    )
    step_gate = threading.Event()
    paused_by_main = threading.Event()
    result_box = {}
    clicks = []

    def _inspector(**_kw):
        return {
            "success": True,
            "window_title": "Chrome",
            "app": "chrome",
            "url": "https://example.com",
            "rect": (0, 0, 1000, 800),
            "elements": [{"id": 1, "name": "Next", "control_type": "Button", "bbox": [100, 100, 180, 140], "is_password": False}],
        }

    step_calls = 0

    def _planner(**_kw):
        nonlocal step_calls
        step_calls += 1
        if step_calls == 1:
            return {"action": "click_element", "id": 1}
        return {"action": "done", "summary": "Completed after resume."}

    def _click(*args, **kwargs):
        clicks.append(args)
        step_gate.set()
        paused_by_main.wait(timeout=2.0)
        return "Clicked"

    t = threading.Thread(
        target=lambda: result_box.update(
            ctrl.run(
                "click Next then done",
                inspector_fn=_inspector,
                planner_fn=_planner,
                click_fn=_click,
                on_status=lambda s: statuses.append(s),
                on_hide=lambda: hidden.append("ctrl_hide"),
                start_monitor=False,
            )
        ),
        daemon=True,
    )
    t.start()
    assert step_gate.wait(timeout=3.0)

    # Pause from Qt main thread via pill button before step 2 starts
    pill.pause_btn.click()
    paused_by_main.set()
    time.sleep(0.05)

    # While paused: pill says "Resume", mouse movement does NOT abort, and deadline hasn't expired
    assert ctrl.is_paused is True
    assert pill.pause_btn.text() == "Resume"
    ctrl.monitor.mark_expected_cursor(140, 120)
    assert ctrl.monitor.poll_once(esc_state=0, cursor_pos=(800, 700)) is False
    before_deadline = ctrl.deadline_at

    # Wait briefly, then click Resume on pill -> extends deadline and completes step 2
    time.sleep(0.08)
    pill.pause_btn.click()
    t.join(timeout=3.0)
    assert result_box.get("success") is True
    assert ctrl.deadline_at > before_deadline
    assert pill.pause_btn.text() == "Pause"
    assert any(s.startswith("Paused") for s in statuses)
    assert pilot_mod.get_active_pilot_controller() is None

    # Test End while paused wakes immediately and releases active lock
    ctrl2 = pilot_mod.PilotController(max_steps=4, total_timeout_s=5.0)
    pill2 = PilotStatusPill(
        pause_callback=ctrl2.toggle_pause,
        stop_callback=lambda: ctrl2.stop("Ended while paused."),
    )
    pill2.show_status("Paused • Testing")
    gate2 = threading.Event()
    res2_box = {}

    def _planner_pause(**_kw):
        ctrl2.pause()
        gate2.set()
        return {"action": "done", "summary": "Should not reach"}

    t2 = threading.Thread(
        target=lambda: res2_box.update(
            ctrl2.run(
                "click Next",
                inspector_fn=_inspector,
                planner_fn=_planner_pause,
                on_status=lambda s: statuses.append(s),
                on_hide=lambda: hidden.append("end_hide"),
                start_monitor=False,
            )
        ),
        daemon=True,
    )
    t2.start()
    assert gate2.wait(timeout=3.0)
    time.sleep(0.05)
    assert ctrl2.is_paused is True
    pill2.stop_btn.click()
    assert pill2.isVisible() is False
    t2.join(timeout=2.0)
    pill.close()
    pill2.close()
    assert res2_box.get("success") is False
    assert res2_box.get("aborted") is True
    assert "end_hide" in hidden
    assert pilot_mod.get_active_pilot_controller() is None


def test_pilot_zero_repeat_typing_echoechoecho_guard():
    typed_calls = []
    prompts_seen = []

    def _buggy_repeating_planner(*, instruction, step, max_steps, screen, history):
        # Simulate a planner that keeps trying to type "echo" repeatedly on every step
        return {"action": "type_text", "id": 1, "text": "echo"}

    ctrl = pilot_mod.PilotController(max_steps=6)
    res = ctrl.run(
        "click the search bar and type echo",
        inspector_fn=lambda **_kw: {
            "success": True,
            "window_title": "Chrome",
            "app": "chrome",
            "url": "https://example.com",
            "rect": (0, 0, 1200, 900),
            "elements": [
                {"id": 1, "name": "Address and search bar", "control_type": "Edit", "bbox": [120, 45, 700, 80], "is_password": False}
            ],
        },
        planner_fn=_buggy_repeating_planner,
        click_fn=lambda *a, **kw: "Clicked",
        move_fn=lambda *a, **kw: None,
        type_fn=lambda txt: typed_calls.append(txt) or "Typed",
        start_monitor=False,
    )
    assert res["success"] is True
    assert typed_calls == ["echo"]
    assert res["steps_executed"] == 1
    assert 'Typed "echo"' in res["summary"]

    # Also verify router-backed _plan_next_step formats numbered COMPLETED STEPS SO FAR + compacts to <= 40 elements
    fake_router = MagicMock()
    fake_router.generate.side_effect = lambda _mode, prompt: prompts_seen.append(prompt) or '{"action": "done", "summary": "Finished."}'
    big_elements = [
        {"id": i, "name": f"Control item number {i} " + ("x" * 90), "control_type": "Text" if i < 20 else "Button", "bbox": [10, 10, 80, 40]}
        for i in range(1, 75)
    ]
    ctrl_prompt = pilot_mod.PilotController()
    ctrl_prompt._plan_next_step(
        instruction="click button",
        step=2,
        screen={"window_title": "App", "app": "chrome", "url": "https://example.com", "elements": big_elements},
        history=['Typed "echo" into "Search" (succeeded)'],
        ai_router=fake_router,
    )
    assert len(prompts_seen) == 1
    assert '1. Typed "echo" into "Search" (succeeded)' in prompts_seen[0]
    assert "Never repeat an action that already succeeded." in prompts_seen[0]
    element_lines = [ln for ln in prompts_seen[0].splitlines() if ln.startswith("#")]
    assert len(element_lines) <= 40


def test_pilot_fast_browser_shortcuts_new_tab_and_search_without_llm_planner():
    # Must complete natively via Ctrl+T / Ctrl+L without invoking LLM planner or timing out!
    focus_calls = []
    keys_calls = []
    typed_calls = []

    fake_router = MagicMock()
    fake_router.generate.side_effect = AssertionError("Fast browser shortcut must NOT hit LLM planner!")

    res_new_tab = pilot_mod.PilotController().run(
        "click search bar and type echo in new tab",
        ai_router=fake_router,
        focus_fn=lambda app: focus_calls.append(app) or True,
        inspector_fn=lambda **_kw: {"success": True, "window_title": "New Tab - Google Chrome", "app": "chrome", "url": "", "rect": (0, 0, 1200, 900), "elements": []},
        key_fn=lambda k: keys_calls.append(k) or "OK",
        type_fn=lambda t: typed_calls.append(t) or "OK",
        start_monitor=False,
    )
    assert res_new_tab["success"] is True
    assert keys_calls == ["ctrl+t"]
    assert typed_calls == ["echo"]
    assert "echo" in res_new_tab["summary"].lower()

    # Open a new tab and search python -> sends ctrl+t, types "python" once, AND presses enter
    keys_calls.clear()
    typed_calls.clear()
    res_search = pilot_mod.PilotController().run(
        "open a new tab and search python",
        ai_router=fake_router,
        focus_fn=lambda app: focus_calls.append(app) or True,
        inspector_fn=lambda **_kw: {"success": True, "window_title": "New Tab - Google Chrome", "app": "chrome", "url": "", "rect": (0, 0, 1200, 900), "elements": []},
        key_fn=lambda k: keys_calls.append(k) or "OK",
        type_fn=lambda t: typed_calls.append(t) or "OK",
        start_monitor=False,
    )
    assert res_search["success"] is True
    assert keys_calls == ["ctrl+t", "delete", "enter"]
    assert typed_calls == ["python"]

    # Current tab search in chrome -> uses ctrl+l -> ctrl+a -> backspace -> type -> delete -> enter cleanly
    keys_calls.clear()
    typed_calls.clear()
    res_addr = pilot_mod.PilotController().run(
        "search fastapi in chrome",
        ai_router=fake_router,
        focus_fn=lambda app: focus_calls.append(app) or True,
        inspector_fn=lambda **_kw: {"success": True, "window_title": "Docs - Google Chrome", "app": "chrome", "url": "https://example.com", "rect": (0, 0, 1200, 900), "elements": []},
        key_fn=lambda k: keys_calls.append(k) or "OK",
        type_fn=lambda t: typed_calls.append(t) or "OK",
        start_monitor=False,
    )
    assert res_addr["success"] is True
    assert keys_calls == ["ctrl+l", "ctrl+a", "backspace", "delete", "enter"]
    assert typed_calls == ["fastapi"]


def test_pilot_casual_scroll_phrasing_and_chat_safety(monkeypatch):
    b = _make_brain()
    tools_mod = __import__("brain.ai.tools", fromlist=["TOOL_FUNCTIONS"])
    pilot_calls = []
    monkeypatch.setitem(
        tools_mod.TOOL_FUNCTIONS,
        "run_pilot_task",
        lambda instruction, max_steps=8: pilot_calls.append(instruction) or json.dumps({"success": True, "summary": f"Pilot ran: {instruction}"}),
    )
    b.tool_executor = ToolExecutor()
    b.ai.tool_executor = b.tool_executor

    casual_scrolls = [
        "go down a bit",
        "move down",
        "scroll a little lower",
        "go to bottom",
        "page down",
        "go up",
        "move down on this page",
    ]
    for phrase in casual_scrolls:
        pilot_calls.clear()
        res = b.ai._deterministic_route(phrase)
        assert res is not None, f"Expected Pilot scroll route for {phrase!r}"
        assert pilot_calls == [phrase], (phrase, pilot_calls)

    # Topmost non-Echo window scroll check when no app is explicitly named
    moved = []
    scrolled = []
    res_topmost = pilot_mod.PilotController().run(
        "go down a bit",
        focus_fn=lambda _a: True,
        inspector_fn=lambda **_kw: {"success": True, "window_title": "Article — Edge", "app": "msedge", "url": "", "rect": (0, 0, 1000, 800), "elements": []},
        echo_rects_fn=lambda: [],
        move_fn=lambda x, y: moved.append((x, y)),
        scroll_fn=lambda d, u, x=None, y=None: scrolled.append((d, u)),
        start_monitor=False,
    )
    assert res_topmost["success"] is True
    assert len(scrolled) == 2 and all(d == "down" for d, _ in scrolled)

    # Emotional chat / status questions / CSS questions MUST stay normal chat (never trigger Pilot)
    safe_chat = [
        "i'm feeling down",
        "why did the server go down?",
        "my mood is down today",
        "how do i scroll in css?",
        "what happened earlier?",
    ]
    for q in safe_chat:
        pilot_calls.clear()
        assert b.ai._deterministic_route(q) is None, f"Chat phrase {q!r} must NOT hit deterministic Pilot route"
        assert pilot_calls == []


def test_unified_llm_tool_selection_exposes_pilot_only_for_casual_ui_requests():
    b = _make_brain()
    from brain.cognition.intent_classifier import Intent, IntentAssessment

    casual_ui_assess = IntentAssessment(Intent.CASUAL_CONVERSATION, 0.9)
    question_assess = IntentAssessment(Intent.GENERAL_QUESTION, 0.9)

    ui_tools = b._select_unified_tools("can you hit that next button on the webpage for me", casual_ui_assess)
    ui_names = {fn.__name__ for fn in ui_tools}
    assert "run_pilot_task" in ui_names

    qa_tools = b._select_unified_tools("what is Docker and how does it work?", question_assess)
    assert "run_pilot_task" not in {fn.__name__ for fn in qa_tools}

    movie_followup_tools = b._select_unified_tools("which of those movies are from 2024?", casual_ui_assess)
    assert "run_pilot_task" not in {fn.__name__ for fn in movie_followup_tools}

    box_tools = b._select_unified_tools("create 2 box", casual_ui_assess)
    assert "run_pilot_task" not in {fn.__name__ for fn in box_tools}

    chat_tools = b._select_unified_tools("i'm feeling down today", casual_ui_assess)
    assert "run_pilot_task" not in {fn.__name__ for fn in chat_tools}


def test_copilot_captcha_and_2fa_checkpoint_auto_pause_resume_and_budget():
    import threading
    import time

    # 1. Detector distinguishes CAPTCHA & 2FA checkpoints cleanly from hard-blocked passwords/banking
    hit_cap, reason_cap = pilot_screen_mod.detect_human_checkpoint(
        "Security Check — Google Chrome",
        "https://challenges.cloudflare.com/cdn-cgi/challenge",
        [{"id": 1, "name": "Verify you are human", "control_type": "CheckBox", "is_password": False}],
    )
    assert hit_cap is True and "captcha" in reason_cap.lower()

    hit_2fa, reason_2fa = pilot_screen_mod.detect_human_checkpoint(
        "Sign in verification — Edge",
        "https://example.com/mfa",
        [{"id": 1, "name": "Enter 6-digit code from Authenticator", "control_type": "Edit", "is_password": False}],
    )
    assert hit_2fa is True and "2fa" in reason_2fa.lower()

    # Password fields MUST remain strictly hard-blocked (NOT downgraded to a checkpoint)
    hit_pwd, _ = pilot_screen_mod.detect_human_checkpoint(
        "Account Sign In",
        "https://example.com/login",
        [{"id": 1, "name": "Password", "control_type": "Edit", "is_password": True}],
    )
    assert hit_pwd is False

    # 2. Co-Pilot budget supports max_steps=20, total_timeout_s=90.0 while defaults stay compact
    default_ctrl = pilot_mod.PilotController()
    assert default_ctrl.max_steps == 8 and default_ctrl.total_timeout_s == 30.0
    long_ctrl = pilot_mod.PilotController(max_steps=20, total_timeout_s=90.0)
    assert long_ctrl.max_steps == 20 and long_ctrl.total_timeout_s == 90.0
    assert pilot_mod.is_copilot_long_task("copilot: fill out application form step by step") is True

    # Router forwards "copilot: ..." with max_steps=20
    b = _make_brain()
    b.tool_executor.execute = MagicMock(return_value=json.dumps({"success": True, "summary": "Co-Pilot done"}))
    b.ai._try_pilot_route("copilot: fill out form", "copilot: fill out form", "copilot fill out form")
    b.tool_executor.execute.assert_called_once_with("run_pilot_task", {"instruction": "fill out form", "max_steps": 20})

    # 3. Mid-run CAPTCHA checkpoint auto-pauses, updates PilotStatusPill & notification callback, suspends mouse abort, preserves deadline, and resumes cleanly
    _ensure_qapp()
    statuses = []
    checkpoints = []
    clicks = []
    hidden = []
    ctrl = pilot_mod.PilotController(max_steps=20, total_timeout_s=90.0)
    pill = PilotStatusPill(
        pause_callback=ctrl.toggle_pause,
        stop_callback=lambda: ctrl.stop("Ended by user."),
    )
    ckpt_gate = threading.Event()
    res_box = {}
    inspect_count = 0

    def _inspector(**_kw):
        nonlocal inspect_count
        inspect_count += 1
        if inspect_count == 1:
            return {
                "success": True,
                "window_title": "Just a moment... — Chrome",
                "app": "chrome",
                "url": "https://example.com/cdn-cgi/challenge",
                "rect": (0, 0, 1200, 900),
                "elements": [{"id": 1, "name": "Verify you are human", "control_type": "CheckBox", "bbox": [200, 200, 240, 240], "is_password": False}],
            }
        return {
            "success": True,
            "window_title": "Dashboard — Chrome",
            "app": "chrome",
            "url": "https://example.com/dashboard",
            "rect": (0, 0, 1200, 900),
            "elements": [{"id": 2, "name": "Continue", "control_type": "Button", "bbox": [400, 300, 500, 340], "is_password": False}],
        }

    plan_calls = 0

    def _planner(**_kw):
        nonlocal plan_calls
        plan_calls += 1
        if plan_calls == 1:
            return {"action": "click_element", "id": 2}
        return {"action": "done", "summary": "Completed workflow after checkpoint."}

    t = threading.Thread(
        target=lambda: res_box.update(
            ctrl.run(
                "copilot: continue dashboard flow",
                inspector_fn=_inspector,
                planner_fn=_planner,
                click_fn=lambda *a, **kw: clicks.append(a) or "Clicked",
                move_fn=lambda *_a: None,
                on_status=lambda s: statuses.append(s),
                on_checkpoint=lambda r: (checkpoints.append(r), ckpt_gate.set()),
                on_hide=lambda: hidden.append("hide"),
                start_monitor=False,
            )
        ),
        daemon=True,
    )
    t.start()
    assert ckpt_gate.wait(timeout=3.0)
    time.sleep(0.05)

    assert ctrl.is_paused is True
    assert checkpoints and "captcha" in checkpoints[0].lower()
    assert any(s.startswith("Checkpoint •") for s in statuses)

    # Pill switches to paused amber "Resume" UI when shown the Checkpoint status string
    pill.show_status(statuses[-1])
    assert pill.pause_btn.text() == "Resume"

    # Mouse movement must NOT abort during checkpoint pause, whereas single-Esc remains armed on monitor
    ctrl.monitor.mark_expected_cursor(200, 200)
    assert ctrl.monitor.poll_once(esc_state=0, cursor_pos=(950, 850)) is False
    esc_only_mon = pilot_mod.PilotSafetyMonitor()
    esc_only_mon.set_paused(True)
    assert esc_only_mon.poll_once(esc_state=0x8000, cursor_pos=(950, 850)) is True

    before_deadline = ctrl.deadline_at
    time.sleep(0.10)
    # Click Resume on the pill -> re-inspects screen, advances deadline, clicks Continue, and finishes
    pill.pause_btn.click()
    t.join(timeout=3.0)
    pill.close()

    assert res_box.get("success") is True
    assert res_box.get("summary") == "Completed workflow after checkpoint."
    assert inspect_count >= 2
    assert len(clicks) == 1
    assert ctrl.deadline_at > before_deadline
    assert pilot_mod.get_active_pilot_controller() is None


def test_copilot_checkpoint_still_hard_blocks_password_uac_and_banking():
    clicks = []
    checkpoints = []

    for title, url, elems in [
        ("Sign In — 1Password", "https://1password.com", [{"id": 1, "name": "Verify you are human", "control_type": "Button", "bbox": [10, 10, 50, 30], "is_password": False}]),
        ("Checkout Payment", "https://checkout.stripe.com/pay", [{"id": 1, "name": "Enter OTP", "control_type": "Edit", "bbox": [10, 10, 50, 30], "is_password": False}]),
        ("Account Verify", "https://example.com", [{"id": 1, "name": "Master Password", "control_type": "Edit", "bbox": [10, 10, 50, 30], "is_password": True}]),
    ]:
        ctrl = pilot_mod.PilotController(max_steps=20, total_timeout_s=90.0)
        res = ctrl.run(
            "copilot: submit form",
            inspector_fn=lambda t=title, u=url, e=elems, **_kw: {
                "success": True,
                "window_title": t,
                "app": "chrome",
                "url": u,
                "rect": (0, 0, 1000, 700),
                "elements": e,
            },
            planner_fn=lambda **_kw: {"action": "click_element", "id": 1},
            click_fn=lambda *a, **kw: clicks.append(a),
            on_checkpoint=lambda r: checkpoints.append(r),
            start_monitor=False,
        )
        assert res["success"] is False
        assert res.get("blocked") is True

    assert clicks == []
    assert checkpoints == []


def test_pilot_sparse_browser_dom_assist_enriches_and_falls_back_cleanly(monkeypatch):
    # 1. Sparse Chrome UIA triggers local DOM assist when CDP port is open, returning non-password DOM items
    monkeypatch.setattr(
        pilot_screen_mod,
        "_find_window_by_title_or_topmost",
        lambda **_kw: {"hwnd": 77, "pid": 1234, "title": "Docs — Google Chrome", "app": "chrome", "rect": (100, 50, 1100, 850)},
    )

    class _FakeScope:
        def __enter__(self):
            return None
        def __exit__(self, *_a):
            return False

    monkeypatch.setattr(pilot_screen_mod, "_uia_com_scope", lambda: _FakeScope())
    monkeypatch.setattr(pilot_screen_mod, "_is_local_cdp_listening", lambda *_a, **_kw: True)

    class _FakePage:
        url = "https://docs.example.com"
        def title(self):
            return "Docs — Google Chrome"
        def evaluate(self, _script):
            return [
                {"name": "Get Started", "control_type": "Button", "bbox": [40, 120, 180, 160]},
                {"name": "Search docs", "control_type": "Edit", "bbox": [220, 20, 520, 54]},
                {"name": "User password secret", "control_type": "Edit", "bbox": [10, 10, 90, 40]},
            ]

    class _FakeCtx:
        pages = [_FakePage()]

    class _FakeBrowser:
        contexts = [_FakeCtx()]

    class _FakePW:
        class chromium:
            @staticmethod
            def connect_over_cdp(_url, timeout=2000):
                return _FakeBrowser()
        def stop(self):
            pass

    import playwright.sync_api as pw_sync
    monkeypatch.setattr(pw_sync, "sync_playwright", lambda: MagicMock(start=lambda: _FakePW()))
    ocr_called = []
    monkeypatch.setattr(pilot_screen_mod, "extract_window_ocr_elements", lambda *_a, **_kw: ocr_called.append(True) or [])

    res = pilot_screen_mod.inspect_active_window_elements()
    assert res["success"] is True
    assert res["used_dom"] is True
    assert res["used_ocr"] is False
    assert res["url"] == "https://docs.example.com"
    names = [e["name"] for e in res["elements"]]
    assert "Get Started" in names and "Search docs" in names
    assert "User password secret" not in names
    assert res["elements"][0]["bbox"] == [140, 246, 280, 286]
    assert ocr_called == []

    # 2. Without open CDP port, sparse browser falls back cleanly to local WinRT OCR (no timeout/hang)
    monkeypatch.setattr(pilot_screen_mod, "_is_local_cdp_listening", lambda *_a, **_kw: False)
    monkeypatch.setattr(
        pilot_screen_mod,
        "extract_window_ocr_elements",
        lambda *_a, **_kw: [{"id": 1, "name": "Read Docs", "control_type": "OCRText", "bbox": [150, 150, 260, 180], "is_password": False, "source": "ocr"}],
    )
    res_ocr = pilot_screen_mod.inspect_active_window_elements()
    assert res_ocr["used_dom"] is False
    assert res_ocr["used_ocr"] is True
    assert res_ocr["elements"][0]["name"] == "Read Docs"


def test_pilot_browser_dom_assist_skips_sensitive_and_scrubs_planner_text(monkeypatch):
    cdp_probes = []
    monkeypatch.setattr(pilot_screen_mod, "_is_local_cdp_listening", lambda *_a, **_kw: cdp_probes.append(True) or False)

    # Sensitive banking / password manager window MUST skip DOM assist completely
    monkeypatch.setattr(
        pilot_screen_mod,
        "_find_window_by_title_or_topmost",
        lambda **_kw: {"hwnd": 88, "pid": 4321, "title": "Online Banking Checkout — Google Chrome", "app": "chrome", "rect": (0, 0, 1000, 700)},
    )
    class _FakeScope:
        def __enter__(self):
            return None
        def __exit__(self, *_a):
            return False
    monkeypatch.setattr(pilot_screen_mod, "_uia_com_scope", lambda: _FakeScope())
    monkeypatch.setattr(pilot_screen_mod, "extract_window_ocr_elements", lambda *_a, **_kw: [])

    res = pilot_screen_mod.inspect_active_window_elements()
    assert res["used_dom"] is False
    assert cdp_probes == []

    # Planner must scrub secrets before passing text to router.generate()
    seen_prompts = []
    fake_router = MagicMock()
    fake_router.generate.side_effect = lambda _m, prompt: seen_prompts.append(prompt) or '{"action":"done","summary":"ok"}'
    ctrl = pilot_mod.PilotController()
    ctrl._plan_next_step(
        instruction="click Submit",
        step=1,
        screen={
            "window_title": "App sk-live-secret123456789012",
            "app": "chrome",
            "url": "https://example.com",
            "elements": [{"id": 1, "name": "Key sk-live-secret123456789012", "control_type": "Button", "bbox": [10, 10, 50, 30]}],
        },
        history=[],
        ai_router=fake_router,
    )
    assert len(seen_prompts) == 1
    assert "sk-live-secret123456789012" not in seen_prompts[0]


def test_copilot_multistep_checkpoint_resume_preserves_remaining_step_budget():
    import threading
    import time

    planner_steps_seen = []
    clicks = []
    ckpt_gate = threading.Event()
    res_box = {}
    ctrl = pilot_mod.PilotController(max_steps=20, total_timeout_s=90.0)

    inspect_calls = 0

    def _inspector(**_kw):
        nonlocal inspect_calls
        inspect_calls += 1
        if inspect_calls == 1:
            return {
                "success": True,
                "window_title": "Step 1 — Chrome",
                "app": "chrome",
                "url": "https://example.com/step1",
                "rect": (0, 0, 1200, 800),
                "elements": [{"id": 1, "name": "Next", "control_type": "Button", "bbox": [100, 100, 180, 140], "is_password": False}],
            }
        if inspect_calls == 2:
            # Step 2 hits CAPTCHA checkpoint before planning
            return {
                "success": True,
                "window_title": "Verify Human — Chrome",
                "app": "chrome",
                "url": "https://challenges.cloudflare.com/cdn-cgi/challenge",
                "rect": (0, 0, 1200, 800),
                "elements": [{"id": 1, "name": "Verify you are human", "control_type": "CheckBox", "bbox": [100, 100, 140, 140], "is_password": False}],
            }
        return {
            "success": True,
            "window_title": "Step 2 — Chrome",
            "app": "chrome",
            "url": "https://example.com/step2",
            "rect": (0, 0, 1200, 800),
            "elements": [{"id": 2, "name": "Confirm Step 2", "control_type": "Button", "bbox": [200, 200, 300, 240], "is_password": False}],
        }

    def _planner(*, step, max_steps, **_kw):
        planner_steps_seen.append((step, max_steps))
        if len(planner_steps_seen) == 1:
            return {"action": "click_element", "id": 1}
        if len(planner_steps_seen) == 2:
            return {"action": "click_element", "id": 2}
        return {"action": "done", "summary": "Completed multi-step task with full budget."}

    t = threading.Thread(
        target=lambda: res_box.update(
            ctrl.run(
                "copilot: finish multi-step flow",
                inspector_fn=_inspector,
                planner_fn=_planner,
                click_fn=lambda *a, **kw: clicks.append(a) or "Clicked",
                move_fn=lambda *_a: None,
                on_checkpoint=lambda _r: ckpt_gate.set(),
                start_monitor=False,
            )
        ),
        daemon=True,
    )
    t.start()
    assert ckpt_gate.wait(timeout=3.0)
    time.sleep(0.05)
    assert ctrl.is_paused is True
    ctrl.resume()
    t.join(timeout=3.0)

    assert res_box.get("success") is True
    # Checkpoint on step 2 did NOT consume a step: planner resumed on step 2 (19 remaining of 20)
    assert planner_steps_seen == [(1, 20), (2, 20), (3, 20)]
    assert res_box.get("steps_executed") == 2
    assert res_box.get("remaining_steps") == 18
    assert len(clicks) == 2


def test_copilot_preaction_hard_blocks_sensitive_instructions_before_focus():
    focus_calls = []
    inspect_calls = []

    ctrl = pilot_mod.PilotController(max_steps=20, total_timeout_s=90.0)
    res = ctrl.run(
        "copilot: open windows credential manager and fill my login",
        focus_fn=lambda a: focus_calls.append(a) or True,
        inspector_fn=lambda **_kw: inspect_calls.append(True) or {},
        start_monitor=False,
    )
    assert res["success"] is False
    assert res.get("blocked") is True
    assert "security" in res["summary"].lower()
    assert focus_calls == []
    assert inspect_calls == []

    # AIRouter also blocks before calling ToolExecutor
    b = _make_brain()
    b.tool_executor.execute = MagicMock(side_effect=AssertionError("Should NOT execute tool on blocked instruction"))
    route_res = b.ai._try_pilot_route(
        "copilot: open windows credential manager and fill my login",
        "copilot: open windows credential manager and fill my login",
        "copilot open windows credential manager and fill my login",
    )
    assert route_res is not None
    assert route_res[1] == ["pilot_security_block"]
    assert "blocked for your security" in route_res[0].lower()


def test_pilot_chained_search_strips_scroll_clause_and_dedups_glued_urls():
    keys_calls = []
    typed_calls = []
    scrolled = []
    moved = []

    fake_router = MagicMock()
    fake_router.generate.side_effect = AssertionError("Chained browser search+scroll shortcut must NOT invoke LLM planner!")

    res = pilot_mod.PilotController().run(
        "open a new tab, search for python asyncio docs, and scroll down a bit",
        ai_router=fake_router,
        focus_fn=lambda _a: True,
        inspector_fn=lambda **_kw: {
            "success": True,
            "window_title": "New Tab — Google Chrome",
            "app": "chrome",
            "url": "",
            "rect": (0, 0, 1200, 900),
            "elements": [],
        },
        echo_rects_fn=lambda: [],
        key_fn=lambda k: keys_calls.append(k) or "OK",
        type_fn=lambda t: typed_calls.append(t) or "OK",
        move_fn=lambda x, y: moved.append((x, y)),
        scroll_fn=lambda d, u, x=None, y=None: scrolled.append((d, u)),
        start_monitor=False,
    )
    assert res["success"] is True
    assert keys_calls == ["ctrl+t", "delete", "enter"]
    assert typed_calls == ["python asyncio docs"]
    assert len(scrolled) == 2 and all(d == "down" for d, _ in scrolled)

    # Glued URL concatenation protection
    assert pilot_mod._sanitize_single_navigation_text("https://a.comhttps://b.com") == "https://b.com"


def test_pilot_natural_multistep_routing_without_copilot_prefix():
    b = _make_brain()
    b.tool_executor.execute = MagicMock(return_value=json.dumps({"success": True, "summary": "Co-Pilot done"}))

    for cmd, expected_max in [
        ("scroll down to the bottom of this page and tell me the main headings", 20),
        ("copilot: scroll down to the bottom of this page and tell me the main headings", 20),
        ("open a new tab, search for python asyncio docs, and scroll down a bit", None),
    ]:
        b.tool_executor.execute.reset_mock()
        res = b.ai._deterministic_route(cmd)
        assert res is not None, f"Expected direct Co-Pilot/Pilot route for {cmd!r}"
        args = b.tool_executor.execute.call_args[0][1]
        if expected_max is not None:
            assert args.get("max_steps") == expected_max


def test_screen_capture_hide_restore_hook_guarantees_restore_on_error(monkeypatch, tmp_path):
    events = []
    monkeypatch.setattr(vision_mod, "_screenshots_dir", lambda: str(tmp_path))
    vision_mod.set_screen_capture_visibility_hooks(
        on_hide=lambda: events.append("hide") or True,
        on_restore=lambda: events.append("restore"),
    )
    try:
        import PIL.ImageGrab as ig
        monkeypatch.setattr(ig, "grab", lambda **_kw: (_ for _ in ()).throw(RuntimeError("Simulated grab failure")))
        import subprocess
        monkeypatch.setattr(
            subprocess,
            "run",
            lambda *_a, **_kw: MagicMock(returncode=1, stderr="pwsh err"),
        )
        try:
            vision_mod.capture_screen_local(hide_echo_window=True)
        except RuntimeError:
            pass
        assert events == ["hide", "restore"]
    finally:
        vision_mod.set_screen_capture_visibility_hooks(on_hide=None, on_restore=None)


def test_checkpoint_pause_clears_chat_thinking_status_immediately():
    _ensure_qapp()
    from interfaces.qt_app import EchoUIController
    from interfaces.qt_chat import ChatWindow
    from interfaces.qt_pilot_overlay import PilotStatusPill

    b = _make_brain()
    chat = ChatWindow(brain=b)
    chat.set_status("Thinking...")
    assert chat.status_label.text() == "Thinking..."
    assert chat.status_label.isHidden() is False

    dummy = EchoUIController.__new__(EchoUIController)
    dummy.chat = chat
    dummy.pilot_pill = PilotStatusPill()
    dummy.pilot_cursor_marker = MagicMock()
    dummy.notify_proactive = MagicMock()

    # Showing Checkpoint status clears chat "Thinking..." immediately and flips pill to Resume
    dummy._show_pilot_status_overlay("Checkpoint • Complete verification, then Resume")
    assert chat.status_label.text() == ""
    assert chat.status_label.isHidden() is True
    assert dummy.pilot_pill.pause_btn.text() == "Resume"

    chat.set_status("Thinking...")
    dummy._on_pilot_checkpoint_notice("CAPTCHA detected.")
    assert chat.status_label.text() == ""
    assert chat.status_label.isHidden() is True
    dummy.pilot_pill.close()
    chat.close()


def test_pilot_type_text_selects_all_and_clears_before_url():
    events = []
    ctrl = pilot_mod.PilotController(max_steps=4)
    res = ctrl.run(
        "navigate to recaptcha demo",
        inspector_fn=lambda **_kw: {
            "success": True,
            "window_title": "Gemini — Google Chrome",
            "app": "chrome",
            "url": "https://gemini.google.com/app",
            "rect": (0, 0, 1200, 800),
            "elements": [
                {"id": 1, "name": "Address and search bar", "control_type": "Edit", "bbox": [120, 42, 800, 74], "is_password": False}
            ],
        },
        planner_fn=lambda step, **_kw: (
            {"action": "type_text", "id": 1, "text": "https://www.google.com/recaptcha/api2/demo"}
            if step == 1
            else {"action": "done", "summary": "Navigated to demo."}
        ),
        move_fn=lambda *_a: None,
        click_fn=lambda x, y, **_kw: events.append(("click", x, y)),
        key_fn=lambda k: events.append(("key", k)) or "OK",
        type_fn=lambda t: events.append(("type", t)) or "OK",
        start_monitor=False,
    )
    assert res["success"] is True
    assert events == [
        ("click", 460, 58),
        ("key", "ctrl+a"),
        ("key", "backspace"),
        ("type", "https://www.google.com/recaptcha/api2/demo"),
    ]


def test_pilot_scroll_loop_cap_terminates_cleanly_and_pill_clears_thinking_on_start():
    scroll_calls = []
    ctrl = pilot_mod.PilotController(max_steps=10)
    res = ctrl.run(
        "scroll down to the bottom of this page and tell me the main headings",
        inspector_fn=lambda **_kw: {
            "success": True,
            "window_title": "Python Asyncio Docs — Chrome",
            "app": "chrome",
            "url": "https://docs.python.org/3/library/asyncio.html",
            "rect": (0, 0, 1200, 800),
            "elements": [
                {"id": 1, "name": "Coroutines and Tasks", "control_type": "Text", "bbox": [50, 120, 400, 150], "is_password": False},
                {"id": 2, "name": "Streams", "control_type": "Text", "bbox": [50, 180, 400, 210], "is_password": False},
            ],
        },
        planner_fn=lambda **_kw: {"action": "scroll", "direction": "down"},
        move_fn=lambda *_a: None,
        scroll_fn=lambda d, u, x=None, y=None: scroll_calls.append((d, u)),
        start_monitor=False,
    )
    assert res["success"] is True
    assert res["steps_executed"] == 2
    assert len(scroll_calls) == 8  # capped at 2 consecutive scroll steps (2 x 4 bursts)
    assert "Coroutines and Tasks" in res["summary"]

    # Active Pilot status also clears chat "Thinking..." immediately (not only Checkpoint/Paused)
    _ensure_qapp()
    from interfaces.qt_app import EchoUIController
    from interfaces.qt_chat import ChatWindow
    from interfaces.qt_pilot_overlay import PilotStatusPill

    b = _make_brain()
    chat = ChatWindow(brain=b)
    chat.set_status("Thinking...")
    dummy = EchoUIController.__new__(EchoUIController)
    dummy.chat = chat
    dummy.pilot_pill = PilotStatusPill()
    dummy.pilot_cursor_marker = MagicMock()

    dummy._show_pilot_status_overlay("Pilot • Scrolling down")
    assert chat.status_label.text() == ""
    assert chat.status_label.isHidden() is True
    dummy.pilot_pill.close()
    chat.close()


def test_pilot_status_pill_clamps_within_narrow_screen_bounds(monkeypatch):
    from PySide6.QtCore import QRect

    app = _ensure_qapp()
    from interfaces.qt_pilot_overlay import PilotStatusPill

    narrow_geom = QRect(0, 0, 360, 800)
    fake_screen = MagicMock()
    fake_screen.availableGeometry.return_value = narrow_geom
    monkeypatch.setattr(app, "primaryScreen", lambda: fake_screen)

    pill = PilotStatusPill()
    pill.show_status("Checkpoint • Complete verification, then Resume")
    pill.adjustSize()
    right_edge = pill.x() + pill.width()
    assert pill.x() >= narrow_geom.x() + 16
    if pill.width() + 32 <= narrow_geom.width():
        assert right_edge <= narrow_geom.x() + narrow_geom.width() - 16
    pill.close()


def test_direct_universal_hotkeys_question_guard_and_security_block(monkeypatch):
    dispatched = []
    monkeypatch.setattr(
        "execution.keyboard._win32_keybd_combo",
        lambda keys: dispatched.append(list(keys)) or True,
    )

    b = _make_brain()
    b.ai.generate_with_tools = MagicMock(return_value=("Win + 5 launches the 5th pinned taskbar app.", []))

    def _safe_exec(tool_name, args=None):
        if tool_name == "run_pilot_task":
            res = pilot_mod.PilotController().run(
                (args or {}).get("instruction", ""),
                inspector_fn=lambda **_kw: {"window_title": "Desktop", "url": "", "elements": []},
                start_monitor=False,
            )
            return json.dumps(res, ensure_ascii=False)
        return json.dumps({"success": False, "summary": f"unexpected {tool_name}"})

    b.tool_executor.execute = _safe_exec

    cases = [
        ("click window and 4", ["win", "4"], "Pressed Win + 4."),
        ("press win+d", ["win", "d"], "Pressed Win + D."),
        ("hit alt tab", ["alt", "tab"], "Pressed Alt + Tab."),
        ("press ctrl+shift+t", ["ctrl", "shift", "t"], "Pressed Ctrl + Shift + T."),
        ("press f5", ["f5"], "Pressed F5."),
    ]
    for phrase, expected_keys, expected_text in cases:
        dispatched.clear()
        out = b.think(phrase)
        assert expected_text in out, (phrase, out)
        assert dispatched == [expected_keys], (phrase, dispatched)

    # Pure question MUST stay answer-only and never press keys
    dispatched.clear()
    q_out = b.think("what does win+5 do?")
    assert "5th pinned taskbar app" in q_out
    assert dispatched == []

    # Dangerous Ctrl+Alt+Del shortcut MUST be hard-blocked before touching keyboard
    dispatched.clear()
    blocked_out = b.think("press ctrl+alt+del")
    assert "blocked" in blocked_out.lower()
    assert dispatched == []


def test_autonomous_look_tools_taskbar_list_and_win_slot_launch(monkeypatch, tmp_path):
    from brain.cognition.intent_classifier import Intent, IntentAssessment
    import execution.screen_vision as sv_mod

    # 1. Mock UIA Shell_TrayWnd taskbar buttons (system widgets like Start/Search excluded, sorted left-to-right by x)
    monkeypatch.setattr(
        sv_mod,
        "_inspect_uia_taskbar_buttons",
        lambda **_kw: [
            {"name": "Google Chrome", "x": 120},
            {"name": "Visual Studio Code", "x": 170},
            {"name": "File Explorer", "x": 220},
            {"name": "Spotify", "x": 270},
        ],
    )

    tb = sv_mod.list_taskbar_apps_local()
    assert tb["success"] is True
    assert tb["source"] == "uia_taskbar"
    assert [a["name"] for a in tb["apps"]] == ["Google Chrome", "Visual Studio Code", "File Explorer", "Spotify"]
    assert "4. Spotify" in tb["summary"]

    b = _make_brain()
    dispatched = []
    monkeypatch.setattr(
        "execution.keyboard._win32_keybd_combo",
        lambda keys: dispatched.append(list(keys)) or True,
    )

    orig_exec = b.tool_executor.execute

    def _exec_proxy(tool_name, args=None):
        if tool_name == "run_pilot_task":
            res = pilot_mod.PilotController().run(
                (args or {}).get("instruction", ""),
                inspector_fn=lambda **_kw: {"window_title": "Desktop", "url": "", "elements": []},
                start_monitor=False,
            )
            return json.dumps(res, ensure_ascii=False)
        if tool_name == "open_folder":
            raise AssertionError("Taskbar command must NEVER fall through to open_folder!")
        return orig_exec(tool_name, args)

    b.tool_executor.execute = _exec_proxy

    # 2. Deterministic "now list those apps in taskbar" returns numbered list without hitting LLM
    listed_out = b.think("now list those apps in taskbar")
    assert "1. Google Chrome" in listed_out
    assert "4. Spotify" in listed_out

    # 3. "open 4th app in taskbar" dispatches Win+4 quietly and never hits folder opener
    dispatched.clear()
    slot_out = b.think("open 4th app in taskbar")
    assert slot_out == "Opened taskbar app 4."
    assert dispatched == [["win", "4"]]

    # 4. "open Spotify from taskbar" resolves slot 4 via list_taskbar_apps_local() and dispatches Win+4
    dispatched.clear()
    named_out = b.think("open Spotify from taskbar")
    assert named_out == "Opened Spotify."
    assert dispatched == [["win", "4"]]

    # 5. Autonomous look_at_screen & list_taskbar_apps exposure for unified LLM + local privacy scrubbing
    assess = IntentAssessment(Intent.CASUAL_CONVERSATION, 0.9)
    tool_objs = b._select_unified_tools("go and look urself dummt", assess)
    tool_names = {t.__name__ for t in tool_objs}
    assert {"look_at_screen", "list_taskbar_apps"}.issubset(tool_names)

    # Restore original ToolExecutor to test read-only look_at_screen + list_taskbar_apps execution directly
    b.tool_executor.execute = orig_exec
    fake_shot = tmp_path / "look_screen.png"
    fake_shot.write_bytes(b"img")
    monkeypatch.setattr(
        sv_mod,
        "_get_topmost_non_echo_window",
        lambda **_kw: {"hwnd": 7, "app": "chrome", "title": "Docs — Chrome", "rect": (0, 0, 1200, 800)},
    )
    monkeypatch.setattr(sv_mod, "capture_screen_local", lambda **_kw: str(fake_shot))
    monkeypatch.setattr(
        sv_mod,
        "extract_ocr_text_local",
        lambda *_a, **_kw: "Visible desktop docs Token: sk-secret-1234567890abcdef",
    )

    look_raw = b.tool_executor.execute("look_at_screen", {})
    look_data = json.loads(look_raw)
    assert look_data["success"] is True
    assert "Visible desktop docs" in look_data["summary"]
    assert "sk-secret-1234567890abcdef" not in look_data["summary"]

    tb_raw = b.tool_executor.execute("list_taskbar_apps", {})
    tb_data = json.loads(tb_raw)
    assert tb_data["success"] is True
    assert tb_data["apps"][0]["name"] == "Google Chrome"

    # Sensitive screen must hard-block look_at_screen without calling OCR
    monkeypatch.setattr(
        sv_mod,
        "_get_topmost_non_echo_window",
        lambda **_kw: {"hwnd": 9, "app": "1Password", "title": "1Password Vault", "rect": (0, 0, 800, 600)},
    )
    blocked_look = json.loads(b.tool_executor.execute("look_at_screen", {}))
    assert blocked_look["success"] is False and blocked_look["blocked"] is True


def test_win11_xaml_taskbar_enumeration_pinned_and_running_left_to_right(monkeypatch):
    from contextlib import contextmanager
    import execution.browser_uia as buia_mod
    import execution.screen_vision as sv_mod

    class _Rect:
        def __init__(self, left, right):
            self.left = left
            self.right = right

    class _Node:
        def __init__(self, *, name="", cls="", aid="", ctype="ButtonControl", left=0, right=40, children=None):
            self.Name = name
            self.ClassName = cls
            self.AutomationId = aid
            self.ControlTypeName = ctype
            self.BoundingRectangle = _Rect(left, right)
            self._children = list(children or [])

        def GetChildren(self):
            return self._children

    # Out-of-order XAML buttons nested inside DesktopWindowContentBridge under Shell_TrayWnd
    xaml_host = _Node(
        ctype="PaneControl",
        cls="Windows.UI.Composition.DesktopWindowContentBridge",
        left=0,
        right=1920,
        children=[
            _Node(name="Start", aid="StartButton", left=10, right=48),
            _Node(name="Search", aid="SearchButton", left=50, right=90),
            _Node(name="Widgets", aid="WidgetsButton", left=95, right=135),
            _Node(
                name="WhatsApp - Pinned",
                cls="Taskbar.TaskListButtonAutomationPeer",
                aid="Appid:WhatsApp",
                left=400,
                right=444,
            ),
            _Node(
                name="Google Chrome - 2 running windows",
                cls="Taskbar.TaskListButtonAutomationPeer",
                aid="Appid:Chrome",
                left=250,
                right=294,
            ),
            _Node(
                name="Visual Studio Code - 1 running window",
                cls="Taskbar.TaskListButtonAutomationPeer",
                aid="Appid:VSCode",
                left=350,
                right=394,
            ),
            _Node(
                name="File Explorer",
                cls="Taskbar.TaskListButtonAutomationPeer",
                aid="Appid:Microsoft.Windows.Explorer",
                left=300,
                right=344,
            ),
        ],
    )
    tray_root = _Node(ctype="PaneControl", cls="Shell_TrayWnd", left=0, right=1920, children=[])

    class _FakeWin32Gui:
        @staticmethod
        def FindWindow(cls_name, _title):
            return 100 if cls_name == "Shell_TrayWnd" else 0

        @staticmethod
        def EnumChildWindows(parent, cb, _extra):
            if parent == 100:
                cb(200, None)
                cb(201, None)

        @staticmethod
        def GetClassName(hwnd):
            return {
                100: "Shell_TrayWnd",
                200: "Windows.UI.Composition.DesktopWindowContentBridge",
                201: "Windows.UI.Input.InputSite.WindowClass",
            }.get(hwnd, "")

    class _FakeAuto:
        @staticmethod
        def ControlFromHandle(hwnd):
            if hwnd in (200, 201):
                return xaml_host
            if hwnd == 100:
                return tray_root
            return None

    @contextmanager
    def _noop_scope():
        yield

    monkeypatch.setattr(sv_mod.os, "name", "nt")
    monkeypatch.setitem(__import__("sys").modules, "win32gui", _FakeWin32Gui)
    monkeypatch.setitem(__import__("sys").modules, "uiautomation", _FakeAuto)
    monkeypatch.setattr(buia_mod, "_uia_com_scope", _noop_scope)
    monkeypatch.setattr(
        sv_mod,
        "_enum_visible_window_apps",
        lambda **_kw: (_ for _ in ()).throw(AssertionError("Must NOT fall back to open windows when UIA finds buttons!")),
    )

    tb = sv_mod.list_taskbar_apps_local()
    assert tb["success"] is True
    assert tb["source"] == "uia_taskbar"
    assert [a["name"] for a in tb["apps"]] == [
        "Google Chrome",
        "File Explorer",
        "Visual Studio Code",
        "WhatsApp",
    ]
    assert [a["slot"] for a in tb["apps"]] == [1, 2, 3, 4]
    assert "4. WhatsApp" in tb["summary"]


def test_direct_open_taskbar_app_and_open_it_pronoun_resolution(monkeypatch):
    import execution.screen_vision as sv_mod

    monkeypatch.setattr(
        sv_mod,
        "_inspect_uia_taskbar_buttons",
        lambda **_kw: [
            {"name": "Google Chrome", "x": 120, "appid": "Appid:Chrome"},
            {"name": "Brave", "x": 170, "appid": "Appid:Brave"},
            {"name": "Eclipse", "x": 220, "appid": "Appid:Eclipse"},
            {"name": "WhatsApp pinned", "x": 270, "appid": "Appid:WhatsApp"},
        ],
    )

    dispatched = []
    monkeypatch.setattr(
        "execution.keyboard._win32_keybd_combo",
        lambda keys: dispatched.append(list(keys)) or True,
    )

    b = _make_brain()
    orig_exec = b.tool_executor.execute

    def _exec_proxy(tool_name, args=None):
        if tool_name == "run_pilot_task":
            res = pilot_mod.PilotController().run(
                (args or {}).get("instruction", ""),
                inspector_fn=lambda **_kw: {"window_title": "Desktop", "url": "", "elements": []},
                start_monitor=False,
            )
            return json.dumps(res, ensure_ascii=False)
        return orig_exec(tool_name, args)

    b.tool_executor.execute = _exec_proxy

    # 1. "now open whatsapp" matches slot 4 ("WhatsApp pinned") locally -> Win + 4 (never Groq)
    out_wa = b.think("now open whatsapp")
    assert out_wa == "Opened WhatsApp."
    assert dispatched == [["win", "4"]]

    # 2. Save a WhatsApp exchange, then "open it" MUST NOT reply "Which file would you like me to open?"
    b.memory.conversation.save("whatsapp is in my taskbar", "Got it.")
    dispatched.clear()
    out_it = b.think("open it")
    assert "Which file would you like me to open?" not in out_it
    assert out_it == "Opened WhatsApp."
    assert dispatched == [["win", "4"]]

    # 3. Even when no app name appears in recent history, "open it" routes through unified turn (never hardcoded file prompt)
    with open(b.memory.conversation.file, "w", encoding="utf-8") as fh:
        fh.write("[]")
    b.memory.conversation.save("nothing specific earlier", "Okay.")
    captured_tools = []
    b.ai.generate_with_tools = lambda prompt, **kw: (
        captured_tools.extend([t.__name__ for t in (kw.get("tools") or [])]) or ("Need a name or slot to open.", [])
    )
    out_cold_it = b.think("open it")
    assert "Which file would you like me to open?" not in out_cold_it
    assert "open_taskbar_app" in captured_tools

    # 4. Direct ToolExecutor calls to open_taskbar_app work cleanly for both app name and slot
    monkeypatch.setattr("execution.windows_master.run_pilot_task", None, raising=False)
    monkeypatch.setattr(
        pilot_mod,
        "run_pilot_task",
        lambda instr, **_kw: json.dumps(
            pilot_mod.PilotController().run(
                instr,
                inspector_fn=lambda **_k: {"window_title": "Desktop", "url": "", "elements": []},
                start_monitor=False,
            )
        ),
    )
    dispatched.clear()
    tool_by_name = json.loads(orig_exec("open_taskbar_app", {"app_or_slot": "WhatsApp"}))
    assert tool_by_name["success"] is True and tool_by_name["slot"] == 4
    assert dispatched == [["win", "4"]]

    dispatched.clear()
    tool_by_slot = json.loads(orig_exec("open_taskbar_app", {"app_or_slot": "4"}))
    assert tool_by_slot["success"] is True and tool_by_slot["slot"] == 4
    assert dispatched == [["win", "4"]]
