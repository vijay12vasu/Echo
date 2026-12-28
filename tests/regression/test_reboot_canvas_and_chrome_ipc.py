import json
import os
import sqlite3
import time

import pytest


def test_get_windows_boot_timestamp_fallback(monkeypatch):
    import interfaces.qt_chat as qt_chat

    monkeypatch.setattr(qt_chat.psutil, "boot_time", lambda: (_ for _ in ()).throw(RuntimeError("psutil error")))
    ts = qt_chat.get_windows_boot_timestamp()
    assert isinstance(ts, int)
    assert ts >= 0


def test_reboot_fresh_canvas_3_cases_and_long_term_memory_preserved(ensure_qapplication, tmp_path, monkeypatch):
    from brain.memory.conversation_memory import ConversationMemory
    from brain.memory.event_memory import EventMemory
    from brain.memory.knowledge_base import KnowledgeBase
    from brain.memory.profile_memory import ProfileMemory
    from brain.memory.project_memory import ProjectMemory
    import interfaces.qt_chat as qt_chat
    from interfaces.qt_chat import ChatWindow

    conv_mem = ConversationMemory()
    profile_mem = ProfileMemory()
    proj_mem = ProjectMemory()
    evt_mem = EventMemory()
    kb = KnowledgeBase(start_background=False)

    profile_mem.remember("name", "Vijay")
    conv_mem.save("Remind me of my project", "You are building Echo.")
    proj_mem.remember("Echo Desktop")
    evt_mem.add({"type": "reminder", "message": "Stand up and stretch"})
    kb.add_conversation_exchange("session-1", "Echo Desktop", "User likes local-first privacy.", "Saved locally.", "2026-12-27T07:00:00")

    class _Mem:
        pass

    mem = _Mem()
    mem.conversation = conv_mem
    mem.profile = profile_mem
    mem.projects = proj_mem
    mem.events = evt_mem
    mem.knowledge = kb

    fake_brain = type("FakeBrain", (), {"memory": mem})()
    ui_state_path = str(tmp_path / "ui_state.json")

    boot0 = 1_700_000_000
    t0 = 1_700_005_000.0
    monkeypatch.setattr(qt_chat, "get_windows_boot_timestamp", lambda: boot0)

    # Case 1: Hide / Reopen in same boot session keeps visible bubbles intact
    win1 = ChatWindow(fake_brain, ui_state_file=ui_state_path)
    try:
        win1._ensure_latest_exchange_loaded()
        assert win1.messages_layout.count() == 2
        win1.record_interaction(now=t0, boot_time=boot0)
        assert win1.apply_idle_reset_if_expired(now=t0 + 120.0, boot_time=boot0) is False
        assert win1.messages_layout.count() == 2
    finally:
        win1.close()

    # Case 2: In-session Echo self-restart (--replacement-for / same boot within +-60s) restores bubbles
    monkeypatch.setattr(qt_chat, "get_windows_boot_timestamp", lambda: boot0 + 25)
    win2 = ChatWindow(fake_brain, ui_state_file=ui_state_path, is_self_restart=True)
    try:
        win2.apply_idle_reset_if_expired(now=t0 + 150.0, boot_time=boot0 + 25)
        win2._ensure_latest_exchange_loaded()
        assert win2.messages_layout.count() == 2
    finally:
        win2.close()

    # Case 3: New Windows Boot (>60s difference) starts visible ChatWindow clean while DBs stay intact
    boot1 = boot0 + 3600
    monkeypatch.setattr(qt_chat, "get_windows_boot_timestamp", lambda: boot1)
    win3 = ChatWindow(fake_brain, ui_state_file=ui_state_path)
    try:
        assert win3._history_loaded is True
        win3._ensure_latest_exchange_loaded()
        assert win3.messages_layout.count() == 0

        with open(ui_state_path, "r", encoding="utf-8") as f:
            state = json.load(f)
        assert state["windows_boot_time"] == boot1
        assert state["visible_bubbles"] == []

        # All long-term memories untouched on Windows reboot
        assert profile_mem.load()["name"] == "Vijay"
        assert len(conv_mem.load()) == 1
        assert "Echo Desktop" in proj_mem.load()
        assert len(evt_mem.load()) == 1
        assert len(kb.list_recent_memories()) >= 1
    finally:
        win3.close()


def test_chrome_ipc_server_allowlist_and_default_timeout():
    from brain.chrome.ipc_server import ChromeIPCServer

    ipc = ChromeIPCServer()
    for action in ("list_tabs", "get_active_tab_content", "new_tab", "switch_tab", "activate_tab", "close_tab", "get_state"):
        assert action in ipc.ALLOWED_ACTIONS
    with pytest.raises(RuntimeError):
        ipc.send_request("list_tabs")


def test_chrome_tools_disconnected_fast_fallback(monkeypatch):
    import execution.chrome_native as cn
    import execution.browser_uia as bu

    monkeypatch.setattr(cn, "_get_brain_instance", lambda: None)
    monkeypatch.setattr(cn, "_active_chrome_ipc", None)
    monkeypatch.setattr(bu, "uia_list_browser_tabs", lambda **_kw: [])
    monkeypatch.setattr(bu, "uia_get_active_browser_page", lambda **_kw: {"ok": False, "no_browser": True, "error": cn.NO_BROWSER_MSG})
    monkeypatch.setattr(bu, "uia_switch_browser_tab", lambda *_a, **_kw: {"ok": False, "no_browser": True, "error": cn.NO_BROWSER_MSG})
    monkeypatch.setattr(bu, "uia_close_browser_tab", lambda **_kw: {"ok": False, "no_browser": True, "error": cn.NO_BROWSER_MSG})

    t0 = time.perf_counter()
    assert cn.chrome_list_tabs() == cn.NO_BROWSER_MSG
    assert cn.chrome_get_active_page(include_content=True) == cn.NO_BROWSER_MSG
    assert cn.chrome_switch_tab(query="github") == cn.NO_BROWSER_MSG
    assert cn.chrome_close_tab(query="github") == cn.NO_BROWSER_MSG
    assert (time.perf_counter() - t0) < 1.0


def test_chrome_tools_connected_behavior_and_security(monkeypatch):
    import execution.chrome_native as cn

    calls = []

    class FakeIPC:
        active_pipe = object()
        active_session_id = "chrome-ext-session"

        def send_request(self, action, payload=None, timeout=3.0):
            calls.append((action, payload or {}, timeout))
            if action == "list_tabs":
                return {
                    "ok": True,
                    "result": [
                        {"id": 10, "index": 0, "title": "GitHub Dashboard", "url": "https://github.com/dashboard", "active": False, "windowId": 1},
                        {"id": 11, "index": 1, "title": "GitHub Docs", "url": "https://docs.github.com", "active": False, "windowId": 1},
                        {"id": 12, "index": 2, "title": "YouTube Music", "url": "https://music.youtube.com", "active": True, "windowId": 1},
                    ],
                }
            if action == "new_tab":
                return {"ok": True, "result": {"id": 25, "title": "Example", "url": payload["url"]}}
            if action == "activate_tab":
                return {"ok": True, "result": {"id": payload["tab_id"], "title": "GitHub Dashboard", "url": "https://github.com/dashboard"}}
            if action == "close_tab":
                return {"ok": True, "result": {"id": payload.get("tab_id", 12)}}
            if action == "get_active_tab_content":
                return {
                    "ok": True,
                    "result": {
                        "id": 12,
                        "title": "Echo Docs",
                        "url": "https://example.com/echo",
                        "text": "A" * 15000,
                    },
                }
            return {"ok": False, "error": "unexpected action"}

    fake_ipc = FakeIPC()
    monkeypatch.setattr(cn, "_get_chrome_ipc", lambda: fake_ipc)

    listed = cn.chrome_list_tabs()
    assert "ID: 10 - GitHub Dashboard (https://github.com/dashboard)" in listed
    assert "[*] ID: 12 - YouTube Music" in listed

    # URL validation blocks restricted/unsafe schemes
    assert "Blocked URL scheme" in cn.chrome_open_tab("javascript:alert(1)")
    assert "Blocked URL scheme" in cn.chrome_open_tab("file:///C:/Windows/win.ini")
    assert "Blocked URL scheme" in cn.chrome_open_tab("chrome://settings")
    opened = cn.chrome_open_tab("example.com")
    assert "https://example.com" in opened

    # Switch tab matches case-insensitively and preserves timeout=3.0
    switched = cn.chrome_switch_tab(query="dashboard")
    assert "Switched to Chrome tab 10" in switched

    # Close tab refuses bulk-close on ambiguous query (>1 matches)
    ambig = cn.chrome_close_tab(query="github")
    assert "Multiple Chrome tabs matched" in ambig
    assert not any(c[0] == "close_tab" for c in calls)

    # Close single matched tab works
    closed = cn.chrome_close_tab(query="youtube")
    assert "Closed Chrome tab" in closed
    assert ("close_tab", {"tab_id": 12}, 3.0) in calls

    # Active page content enforces 12,000 char cap
    page_json = json.loads(cn.chrome_get_active_page(include_content=True))
    assert page_json["success"] is True
    assert len(page_json["text"]) == 12000

    # Restricted URL sanitizer blocks chrome://, edge://, chrome-extension://, file://
    for restricted in (
        "chrome://settings",
        "edge://flags",
        "chrome-extension://angppalmaijbefalhikbcinoniplhome/popup.html",
        "file:///C:/Users/vijay/secret.txt",
    ):
        res = cn.sanitize_chrome_page_data("Secret", restricted, "sensitive")
        assert res["ok"] is False


def test_chrome_manifest_and_extension_contract():
    repo_root = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", ".."))
    manifest_path = os.path.join(repo_root, "chrome_host", "extension", "manifest.json")
    bg_path = os.path.join(repo_root, "chrome_host", "extension", "background.js")

    with open(manifest_path, "r", encoding="utf-8") as f:
        manifest = json.load(f)
    assert manifest["manifest_version"] == 3
    assert set(manifest["permissions"]) == {"nativeMessaging", "tabs", "activeTab", "scripting"}

    with open(bg_path, "r", encoding="utf-8") as f:
        bg = f.read()
    assert "get_active_tab_content" in bg
    assert "switch_tab" in bg
    assert 'input[type="password"]' in bg
    assert "12000" in bg


def test_chrome_tools_registered_and_isolated_from_echo_boxes():
    from brain.ai.registry import CapabilityRegistry
    from brain.ai.router import (
        parse_casual_box_request,
        parse_chrome_intent,
        parse_chrome_page_qa_intent,
        parse_temp_box_leader_command,
    )
    from brain.ai.tools import TOOL_FUNCTIONS

    for tool_name in ("chrome_list_tabs", "chrome_get_active_page", "chrome_open_tab", "chrome_switch_tab", "chrome_close_tab"):
        assert tool_name in TOOL_FUNCTIONS

    reg = CapabilityRegistry()
    browser_cap = reg.capabilities["browser"]
    for tool_name in ("chrome_list_tabs", "chrome_get_active_page", "chrome_open_tab", "chrome_switch_tab", "chrome_close_tab"):
        assert tool_name in browser_cap.tools

    # Echo box commands remain 100% isolated from Chrome
    assert parse_casual_box_request("create 3 box") == 3
    for echo_cmd in ("create 3 box", "close all box", "close box 2", "delete unused echochats"):
        assert parse_chrome_intent(echo_cmd) is None
        assert parse_chrome_page_qa_intent(echo_cmd) is False
    assert parse_temp_box_leader_command("close all box") == {"action": "close_all"}

    # Chrome routing commands parse cleanly
    assert parse_chrome_intent("list chrome tabs") == {"action": "chrome_list_tabs", "args": {}}
    assert parse_chrome_intent("show open chrome tabs") == {"action": "chrome_list_tabs", "args": {}}
    assert parse_chrome_intent("what tabs are open in chrome") == {"action": "chrome_list_tabs", "args": {}}
    assert parse_chrome_intent("what page am i on") == {"action": "chrome_get_active_page", "args": {"include_content": False}}
    assert parse_chrome_intent("what tab is open in chrome") == {"action": "chrome_get_active_page", "args": {"include_content": False}}
    assert parse_chrome_intent("what website is open") == {"action": "chrome_get_active_page", "args": {"include_content": False}}
    assert parse_chrome_intent("open github.com in chrome") == {"action": "chrome_open_tab", "args": {"url": "https://github.com"}}
    assert parse_chrome_intent("open a new chrome tab https://example.com") == {"action": "chrome_open_tab", "args": {"url": "https://example.com"}}
    assert parse_chrome_intent("switch to chrome tab github") == {"action": "chrome_switch_tab", "args": {"query": "github"}}
    assert parse_chrome_intent("go to youtube tab in chrome") == {"action": "chrome_switch_tab", "args": {"query": "youtube"}}
    assert parse_chrome_intent("close chrome tab github") == {"action": "chrome_close_tab", "args": {"query": "github"}}
    assert parse_chrome_intent("close current chrome tab") == {"action": "chrome_close_tab", "args": {}}

    for qa in (
        "summarize this page",
        "summarize the chrome tab",
        "explain this page",
        "what is on this page",
        "read my active chrome tab",
    ):
        assert parse_chrome_page_qa_intent(qa) is True


def test_brain_chrome_page_summarization_and_disconnected_fallback(tmp_path, monkeypatch):
    from brain.ai.router import AIRouter
    from brain.ai.tool_executor import ToolExecutor
    from brain.brain import Brain
    from brain.cognition.context_analyzer import ContextAnalyzer
    from brain.cognition.intent_classifier import IntentClassifier
    from brain.memory.conversation_memory import ConversationMemory
    from brain.memory.event_memory import EventMemory
    from brain.memory.knowledge_base import KnowledgeBase
    from brain.memory.profile_memory import ProfileMemory
    from brain.memory.project_memory import ProjectMemory
    from brain.memory.task_memory import TaskMemory
    from brain.cognition.personality_engine import PersonalityEngine
    import execution.chrome_native as cn

    class _FakeMem:
        def __init__(self):
            self.conversation = ConversationMemory()
            self.profile = ProfileMemory()
            self.projects = ProjectMemory()
            self.events = EventMemory()
            self.tasks = TaskMemory()
            self.knowledge = KnowledgeBase(start_background=False)

    captured_prompts = []

    b = object.__new__(Brain)
    b.running = False
    b.memory = _FakeMem()
    b.personality = PersonalityEngine(b.memory)
    b.tool_executor = ToolExecutor()
    b.intent_classifier = IntentClassifier()
    b.context_analyzer = ContextAnalyzer(b.memory)
    b.conversation_state = None
    b.orchestrator = None
    b.proactive_engine = None
    b._pending_action = None

    class _FakeAI:
        online_provider_available = True
        force_local_mode = False

        def _notify(self, _label):
            pass

        def _deterministic_route(self, _prompt):
            return None

        def generate_with_tools(self, prompt, tools=None, on_chunk=None, on_reset=None):
            captured_prompts.append(prompt)
            return "Summary: Echo Phase 31 Chrome IPC guide.", []

    b.ai = _FakeAI()

    # Also verify AIRouter._deterministic_route end-to-end with ToolExecutor for Chrome tab tools
    import execution.browser_uia as bu
    monkeypatch.setattr(bu, "uia_list_browser_tabs", lambda **_kw: [])
    monkeypatch.setattr(bu, "uia_get_active_browser_page", lambda **_kw: {"ok": False, "no_browser": True, "error": cn.NO_BROWSER_MSG})
    router = AIRouter.__new__(AIRouter)
    router.tool_executor = b.tool_executor
    router.providers = {}
    router.memory = b.memory
    router.conversation_state = None
    router.on_status = None
    router.on_progress = None
    router.force_local_mode = False
    router.online_provider_available = True
    monkeypatch.setattr(cn, "_get_chrome_ipc", lambda: None)
    det_res, det_tools = router._deterministic_route("list chrome tabs")
    assert det_tools == ["chrome_list_tabs"]
    assert det_res == cn.NO_BROWSER_MSG
    det_res2, det_tools2 = router._deterministic_route("what page am i on")
    assert det_tools2 == ["chrome_get_active_page"]
    assert det_res2 == cn.NO_BROWSER_MSG

    # Connected Chrome -> injects === ACTIVE CHROME PAGE === cleanly
    class _ConnectedIPC:
        active_pipe = object()
        active_session_id = "chrome-ext-session"

        def send_request(self, action, payload=None, timeout=3.0):
            return {
                "ok": True,
                "result": {
                    "id": 7,
                    "title": "Echo Docs",
                    "url": "https://example.com/docs",
                    "text": "Echo uses a DACL-secured Windows named pipe for Chrome control.",
                },
            }

    monkeypatch.setattr(cn, "_get_chrome_ipc", lambda: _ConnectedIPC())
    reply = b.think("summarize this page", ephemeral=True)
    assert "Echo Phase 31" in reply
    assert captured_prompts
    assert "=== ACTIVE CHROME PAGE ===" in captured_prompts[-1]
    assert "DACL-secured Windows named pipe" in captured_prompts[-1]

    # Disconnected Chrome with zero open browsers -> fast clean UIA fallback with 0 LLM calls
    before_count = len(captured_prompts)
    monkeypatch.setattr(cn, "_get_chrome_ipc", lambda: None)
    monkeypatch.setattr(bu, "uia_get_active_browser_page", lambda **_kw: {"ok": False, "no_browser": True, "error": cn.NO_BROWSER_MSG})
    fallback = b.think("summarize the chrome tab", ephemeral=True)
    assert fallback == cn.NO_BROWSER_MSG
    assert len(captured_prompts) == before_count
