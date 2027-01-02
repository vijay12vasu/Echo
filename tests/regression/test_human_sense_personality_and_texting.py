"""Regression tests for Echo human-sense persona, adaptive style profile, casual routing, reply wingman & texting UX."""

from __future__ import annotations

import json
import os
import sys
from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest
from PySide6.QtCore import Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication

from brain.ai.health import ProviderHealthManager
from brain.ai.router import AIRouter
from brain.ai.tool_executor import ToolExecutor
from brain.brain import Brain
from brain.cognition.context_analyzer import ContextAnalyzer
from brain.cognition.intent_classifier import IntentClassifier
from brain.cognition.personality_engine import PersonalityEngine
from brain.cognition.profile_extractor import ProfileExtractor
from brain.memory.memory import Memory
from brain.memory.style_profile import StyleProfile
from interfaces.qt_chat import ChatWindow
from interfaces.qt_composer import ChatComposer


def _ensure_qapp():
    app = QApplication.instance()
    if app is None:
        app = QApplication(sys.argv[:1])
    return app


def _make_brain():
    b = object.__new__(Brain)
    b.running = True
    b.memory = Memory()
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
    router.online_provider_available = False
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
    router.health = ProviderHealthManager()
    router.generate = MagicMock(return_value="Got it.")
    router.generate_stream = MagicMock(return_value="Got it.")
    router.generate_with_tools = MagicMock(return_value=("Got it.", []))
    b.ai = router
    return b


def test_zero_bot_talk_persona_and_adaptive_style_profile(tmp_path):
    sp_path = str(tmp_path / "style_profile.json")
    sp = StyleProfile(filepath=sp_path)

    # Passive observation tracks shorthand + relaxed vibe quietly
    assert sp.observe_turn("yo check my lap real quick") is None
    data = sp.load()
    assert data["uses_shorthand"] is True
    assert "lap" in data["shorthand_examples"]
    assert data["lowercase_casual"] is True

    # Silent direct vibe feedback updates locally with concise in-character acks
    assert "tight" in (sp.observe_turn("too long") or "").lower()
    assert sp.load()["length_pref"] == "terse"
    assert "straight" in (sp.observe_turn("be straight") or "").lower()
    assert sp.load()["tone_mode"] == "straight"
    assert "chill" in (sp.observe_turn("chill") or "").lower()
    assert sp.load()["tone_mode"] == "chill"
    assert sp.observe_turn("don't be clingy") is not None
    assert sp.load()["anti_clingy"] is True
    assert sp.observe_turn("more detail") is not None
    assert sp.load()["length_pref"] == "detailed"

    block = sp.format_prompt_block()
    assert block.startswith("=== USER STYLE PROFILE ===")
    assert len(block.splitlines()) <= 4

    # Verify Brain prompt injects style profile + banned bot-cliche rules and handles standalone feedback
    b = _make_brain()
    feedback_reply = b.think("be straight")
    assert "straight" in feedback_reply.lower()
    assert b.memory.style.load()["tone_mode"] == "straight"

    captured_prompts = []

    def _capture(prompt, **_kw):
        captured_prompts.append(prompt)
        return ("rough one? want to vent or just get distracted?", [])

    b.ai.generate_with_tools = _capture
    mood_reply = b.think("i'm feeling down")
    assert "distracted" in mood_reply.lower()
    assert captured_prompts
    p0 = captured_prompts[0]
    assert "BANNED CLICHES" in p0
    assert "I'm sorry you're feeling" in p0
    assert "I'd be happy to help!" in p0
    assert "=== USER STYLE PROFILE ===" in p0


def test_whole_echo_casual_phrasing_and_chat_safety(monkeypatch):
    b = _make_brain()
    tools_mod = __import__("brain.ai.tools", fromlist=["TOOL_FUNCTIONS"])
    calls = []

    monkeypatch.setitem(
        tools_mod.TOOL_FUNCTIONS,
        "get_brightness_status",
        lambda: json.dumps({"success": True, "brightness_percent": 65}),
    )
    monkeypatch.setitem(
        tools_mod.TOOL_FUNCTIONS,
        "set_brightness",
        lambda level: calls.append(("set_brightness", level)) or json.dumps({"success": True, "brightness_percent": level, "summary": f"Brightness set to {level}%."}),
    )
    monkeypatch.setitem(
        tools_mod.TOOL_FUNCTIONS,
        "set_mute",
        lambda muted=True: calls.append(("set_mute", muted)) or json.dumps({"success": True, "muted": muted, "summary": "Muted audio."}),
    )
    monkeypatch.setitem(
        tools_mod.TOOL_FUNCTIONS,
        "close_application",
        lambda app_name: calls.append(("close_application", app_name))
        or (
            f"Refused to close protected system or Echo process: {app_name}."
            if app_name.lower() in {"explorer", "explorer.exe"}
            else f"Closed {app_name}."
        ),
    )

    b.tool_executor = ToolExecutor()
    b.ai.tool_executor = b.tool_executor

    bright_res = b.think("too bright bro")
    assert calls == [("set_brightness", 50)]
    assert "50%" in bright_res

    calls.clear()
    mute_res = b.think("make it quiet")
    assert calls == [("set_mute", True)]
    assert "muted" in mute_res.lower()

    calls.clear()
    kill_notepad = b.think("kill notepad")
    assert calls == [("close_application", "notepad")]
    assert "closed notepad" in kill_notepad.lower()

    calls.clear()
    kill_explorer = b.think("kill explorer")
    assert calls == [("close_application", "explorer")]
    assert "refused to close protected" in kill_explorer.lower()

    # Normal chat phrases containing "down" or "bright" must NEVER trigger hardware/Pilot/close tools
    calls.clear()
    for chat_phrase in ("i'm feeling down", "what's the bright side of this?"):
        assert b.ai._deterministic_route(chat_phrase) is None
    assert calls == []


def test_reply_wingman_local_context_privacy_and_style(monkeypatch, tmp_path):
    b = _make_brain()
    b.memory.style.observe_turn("be straight")
    b.memory.style.observe_turn("bro alr lap")

    tools_mod = __import__("brain.ai.tools", fromlist=["TOOL_FUNCTIONS"])
    monkeypatch.setitem(
        tools_mod.TOOL_FUNCTIONS,
        "read_clipboard_text",
        lambda: json.dumps({
            "success": True,
            "summary": "Clipboard content:\nHey can we move the call to 5pm? My key is sk-live-secret999999999999.",
        }),
    )
    b.tool_executor = ToolExecutor()
    b.ai.tool_executor = b.tool_executor

    # Stub local non-Echo screen capture + OCR without touching desktop
    fake_shot = tmp_path / "shot.png"
    fake_shot.write_bytes(b"fake")
    import execution.screen_vision as sv_mod
    monkeypatch.setattr(sv_mod, "_get_topmost_non_echo_window", lambda **_kw: {"hwnd": 10, "app": "chrome", "title": "Chat", "rect": (0, 0, 800, 600)})
    monkeypatch.setattr(sv_mod, "capture_screen_local", lambda **_kw: str(fake_shot))
    monkeypatch.setattr(sv_mod, "extract_ocr_text_local", lambda *_a, **_kw: "Let me know if 5pm works.")

    captured_wingman = []
    b.ai.generate = MagicMock(
        side_effect=lambda _mode, prompt: captured_wingman.append(prompt) or "1. 5pm works, see you then.\n2. Yeah 5pm is solid."
    )

    reply = b.think("give me a reply for this")
    assert "5pm works" in reply
    assert captured_wingman
    wp = captured_wingman[0]
    assert "=== USER STYLE PROFILE ===" in wp
    assert "sk-live-secret999999999999" not in wp
    assert "Hey can we move the call to 5pm?" in wp
    assert "Let me know if 5pm works." in wp


def test_texting_ux_up_recall_quote_reply_copy_and_interrupt(monkeypatch):
    app = _ensure_qapp()
    fake_clip_box = {"text": ""}
    fake_clip = SimpleNamespace(
        setText=lambda txt: fake_clip_box.__setitem__("text", str(txt)),
        text=lambda: fake_clip_box["text"],
    )
    monkeypatch.setattr(QApplication, "clipboard", staticmethod(lambda: fake_clip))

    b = _make_brain()
    chat = ChatWindow(brain=b)
    submitted = []
    chat.message_sent.connect(lambda msg: submitted.append(msg))

    # 1. Up-arrow recall when empty, and must NOT overwrite active draft
    composer: ChatComposer = chat.composer
    composer.input_field.setText("first message")
    composer.submit()
    assert submitted[-1] == "first message"
    assert composer.input_field.text() == ""

    QTest.keyClick(composer.input_field, Qt.Key_Up)
    assert composer.input_field.text() == "first message"
    QTest.keyClick(composer.input_field, Qt.Key_Down)
    assert composer.input_field.text() == ""

    composer.input_field.setText("unsent draft")
    QTest.keyClick(composer.input_field, Qt.Key_Up)
    assert composer.input_field.text() == "unsent draft"
    composer.input_field.clear()

    # 2. Hover bubble actions: Copy to clipboard + Reply quote bar attach & clear
    chat.receive_response("Docker packages apps into containers.", gen=chat._conversation_gen)
    asst_bubble = chat._last_assistant_bubble
    assert asst_bubble is not None
    assert asst_bubble.actions_widget.isHidden() is True

    copied_signals = []
    asst_bubble.copy_requested.connect(lambda t: copied_signals.append(t))
    asst_bubble.enterEvent(None)
    assert asst_bubble.actions_widget.isHidden() is False
    asst_bubble.copy_btn.click()
    assert fake_clip_box["text"] == "Docker packages apps into containers."
    assert copied_signals == ["Docker packages apps into containers."]

    asst_bubble.reply_btn.click()
    asst_bubble.leaveEvent(None)
    assert asst_bubble.actions_widget.isHidden() is True
    assert not composer.quote_bar.isHidden()
    assert "Docker packages" in composer.quote_label.text()

    # Clear quote bar cleanly
    composer.quote_close_btn.click()
    assert composer.quote_bar.isHidden()
    assert composer.active_quote() is None

    # Set quote again and submit -> attaches quoted snippet cleanly
    asst_bubble.reply_btn.click()
    composer.input_field.setText("make that simpler")
    composer.submit()
    assert submitted[-1].startswith('[Replying to Echo: "Docker packages apps into containers."]')
    assert "make that simpler" in submitted[-1]
    assert composer.quote_bar.isHidden()

    # 3. Clean interrupt-by-typing: stale chunks/responses from superseded gen never interleave
    gen1 = chat._conversation_gen
    chat.receive_chunk("Partial old response ", gen=gen1)
    assert gen1 in chat._streaming_bubbles

    # User immediately types a new message interrupting gen1
    composer.input_field.setText("new question")
    composer.submit()
    gen2 = chat._conversation_gen
    assert gen2 == gen1 + 1
    assert chat._streaming_bubbles == {}

    # Late chunk & final response for gen1 are dropped silently
    chat.receive_chunk("stale trailing chunk", gen=gen1)
    chat.receive_response("Stale complete reply", gen=gen1)
    assert chat._last_assistant_bubble is None

    chat.receive_response("Fresh answer for gen2.", gen=gen2)
    assert chat._last_assistant_bubble is not None
    assert chat._last_assistant_bubble._text == "Fresh answer for gen2."
    chat.close()


def test_deictic_this_mail_auto_attaches_local_winrt_ocr_and_scrubs_secrets(monkeypatch, tmp_path):
    from brain.ai.router import needs_active_screen_context
    import execution.screen_vision as sv_mod

    assert needs_active_screen_context("so..what do i do with this mail?") is True
    assert needs_active_screen_context("is this legit?") is True
    assert needs_active_screen_context("explain this error") is True
    assert needs_active_screen_context("summarize this page") is True
    assert needs_active_screen_context('[Replying to Echo: "prior"] ok') is False

    fake_shot = tmp_path / "mail_screen.png"
    fake_shot.write_bytes(b"fake")
    ocr_calls = []

    monkeypatch.setattr(
        sv_mod,
        "_get_topmost_non_echo_window",
        lambda **_kw: {"hwnd": 42, "app": "chrome", "title": "Inbox - URGENT Prize Winner", "rect": (0, 0, 1200, 800)},
    )
    monkeypatch.setattr(sv_mod, "capture_screen_local", lambda **_kw: str(fake_shot))
    monkeypatch.setattr(
        sv_mod,
        "extract_ocr_text_local",
        lambda path, **_kw: ocr_calls.append(path) or "Click here to claim $5000! Token: sk-test-secret1234567890.",
    )

    b = _make_brain()
    captured_prompts = []
    captured_messages = []

    def _capture(prompt, *, tools=None, messages=None, **_kw):
        captured_prompts.append((prompt, tools))
        captured_messages.append(messages)
        return ("Looks like spam/phishing — delete it without clicking that link.", [])

    b.ai.generate_with_tools = _capture
    ans = b.think("so..what do i do with this mail?")
    assert "phishing" in ans.lower() or "spam" in ans.lower()
    assert len(ocr_calls) == 1
    assert captured_prompts
    p_text, p_tools = captured_prompts[0]
    assert p_tools == []
    assert "=== ACTIVE SCREEN CONTEXT (LOCAL OCR) ===" in p_text
    assert "Inbox - URGENT Prize Winner" in p_text
    assert "Click here to claim $5000!" in p_text
    assert "sk-test-secret1234567890" not in p_text
    assert "=== ACTIVE SCREEN CONTEXT (LOCAL OCR) ===" in captured_messages[0][-1]["content"]

    # Sensitive window (1Password / UAC) must skip OCR completely
    ocr_calls.clear()
    monkeypatch.setattr(
        sv_mod,
        "_get_topmost_non_echo_window",
        lambda **_kw: {"hwnd": 99, "app": "1Password", "title": "1Password Vault Unlock", "rect": (0, 0, 800, 600)},
    )
    assert sv_mod.capture_active_screen_context_local() == ""
    assert ocr_calls == []


def test_question_vs_work_guard_blocks_mutating_actions_keeps_read_lookups(monkeypatch):
    from brain.ai.router import is_pure_question_not_action
    from brain.cognition.intent_classifier import Intent, IntentAssessment

    b = _make_brain()
    tools_mod = __import__("brain.ai.tools", fromlist=["TOOL_FUNCTIONS"])
    tool_calls = []

    for name in (
        "get_brightness_status", "set_brightness", "get_audio_status", "set_volume", "set_mute",
        "close_application", "run_pilot_task", "scan_user_files_by_category",
        "describe_screen_locally", "read_clipboard_text",
    ):
        def _stub_factory(n):
            def _stub(*args, **kwargs):
                tool_calls.append((n, args, kwargs))
                if n == "get_brightness_status":
                    return json.dumps({"success": True, "brightness_percent": 60})
                return json.dumps({"success": True, "summary": f"Stub {n} ok"})
            return _stub
        monkeypatch.setitem(tools_mod.TOOL_FUNCTIONS, name, _stub_factory(name))

    b.tool_executor = ToolExecutor()
    b.ai.tool_executor = b.tool_executor

    # 1. Pure questions MUST stay answer-only (0 mutating/deterministic tool calls & empty _select_unified_tools)
    pure_questions = [
        "why is my screen so bright?",
        "how do i kill a frozen app?",
        "can you scroll in chrome?",
        "should i mute my laptop?",
    ]
    assess_q = IntentAssessment(Intent.GENERAL_QUESTION, 0.9)
    for pq in pure_questions:
        assert is_pure_question_not_action(pq) is True, pq
        tool_calls.clear()
        assert b.ai._deterministic_route(pq) is None, f"Should NOT run tool for {pq!r}"
        assert tool_calls == [], (pq, tool_calls)
        assert b._select_unified_tools(pq, assess_q) == []

    # 2. Genuine read-only lookups & direct imperatives MUST still work normally
    expected_routes = [
        ("how many movies i have in my lap?", "scan_user_files_by_category"),
        ("what's on my screen?", "describe_screen_locally"),
        ("what's in my clipboard?", "read_clipboard_text"),
        ("too bright bro", "set_brightness"),
        ("kill notepad", "close_application"),
        ("go down a bit", "run_pilot_task"),
    ]
    for cmd, expected_tool in expected_routes:
        assert is_pure_question_not_action(cmd) is False, cmd
        tool_calls.clear()
        res = b.ai._deterministic_route(cmd)
        assert res is not None, f"Expected deterministic route for {cmd!r}"
        assert any(t[0] == expected_tool for t in tool_calls), (cmd, tool_calls)


def test_self_awareness_manifest_and_resourceful_problem_solving_injected():
    from brain.cognition.intent_classifier import Intent, IntentAssessment
    from brain.memory.unified_context import UnifiedMemoryContextBuilder

    b = _make_brain()
    builder = UnifiedMemoryContextBuilder(b.memory)

    prompt_text = builder.build_prompt("open youtube from taskbar", intent_label="conversation")
    msgs = builder.build_messages("open youtube from taskbar", intent_label="conversation")
    sys_msg = msgs[0]["content"]

    for rendered in (prompt_text, sys_msg):
        assert "=== ECHO REAL CAPABILITIES & PROBLEM-SOLVING ===" in rendered
        assert "WinRT OCR" in rendered
        assert "Win+1..9" in rendered
        assert "Pilot/Co-Pilot" in rendered
        assert "Playbook" in rendered
        assert "Resourceful Problem-Solving Rule" in rendered
        assert "ZERO Hallucinated Actions" in rendered
        assert "never touch passwords, Credential Manager, UAC, or banking/payment screens" in rendered

    assess = IntentAssessment(Intent.CASUAL_CONVERSATION, 0.9)
    taskbar_tools = {t.__name__ for t in b._select_unified_tools("its in taskbar..use that", assess)}
    assert "open_taskbar_app" in taskbar_tools
    assert "list_taskbar_apps" in taskbar_tools
