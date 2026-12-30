import json
import os
from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest


def _make_isolated_memory():
    from brain.memory.conversation_memory import ConversationMemory
    from brain.memory.event_memory import EventMemory
    from brain.memory.knowledge_base import KnowledgeBase
    from brain.memory.profile_memory import ProfileMemory
    from brain.memory.project_memory import ProjectMemory
    from brain.memory.task_memory import TaskMemory

    mem = SimpleNamespace()
    mem.conversation = ConversationMemory()
    mem.profile = ProfileMemory()
    mem.projects = ProjectMemory()
    mem.events = EventMemory()
    mem.tasks = TaskMemory()
    mem.knowledge = KnowledgeBase(start_background=False)
    return mem


def test_exact_screenshot_movies_offer_yes_flow(tmp_path, monkeypatch):
    from brain.ai.router import AIRouter
    from brain.ai.tool_executor import ToolExecutor
    import brain.ai.tools as tools_mod
    from brain.brain import Brain
    from brain.cognition.context_analyzer import ContextAnalyzer
    from brain.cognition.intent_classifier import IntentClassifier
    from brain.cognition.personality_engine import PersonalityEngine
    from brain.cognition.profile_extractor import ProfileExtractor
    import execution.files as files_mod

    quick_calls = []
    deep_calls = []

    def _fake_scan(category="movies", scope="all", max_results=50, min_size_mb=None, deep=False):
        if deep:
            deep_calls.append((category, scope, deep))
            return json.dumps({
                "success": True,
                "operation": "scan_user_files_by_category",
                "category": "movies",
                "scope": "This PC",
                "deep": True,
                "total_count": 7,
                "count": 7,
                "truncated": False,
                "items": [{"name": f"Movie_{i}.mkv", "path": str(tmp_path / f"D_Movies/Movie_{i}.mkv"), "size_mb": 900.0, "size_bytes": 900 * 1024 * 1024, "modified_at": "2026-12-30 10:00"} for i in range(1, 8)],
                "summary": "Found 7 movies (>= 100 MB) in This PC (6.15 GB total):\n1. `Movie_1.mkv` (900.0 MB) — `D_Movies`",
            })
        quick_calls.append((category, scope, deep))
        return json.dumps({
            "success": True,
            "operation": "scan_user_files_by_category",
            "category": "movies",
            "scope": "This PC",
            "deep": False,
            "total_count": 2,
            "count": 2,
            "truncated": True,
            "items": [
                {"name": "Movie_1.mkv", "path": str(tmp_path / "D_Movies/Movie_1.mkv"), "size_mb": 900.0, "size_bytes": 900 * 1024 * 1024, "modified_at": "2026-12-30 10:00"},
                {"name": "Movie_2.mkv", "path": str(tmp_path / "D_Movies/Movie_2.mkv"), "size_mb": 850.0, "size_bytes": 850 * 1024 * 1024, "modified_at": "2026-12-30 10:00"},
            ],
            "summary": "Found 2 movies (>= 100 MB) in This PC (1.71 GB total):\n1. `Movie_1.mkv` (900.0 MB) — `D_Movies`\n2. `Movie_2.mkv` (850.0 MB) — `D_Movies`\nQuick scan reached its 4s limit — reply 'yes' or say 'run a deeper scan' to search all drives thoroughly.",
        })

    monkeypatch.setattr(files_mod, "scan_user_files_by_category", _fake_scan)
    monkeypatch.setitem(tools_mod.TOOL_FUNCTIONS, "scan_user_files_by_category", _fake_scan)

    mem = _make_isolated_memory()
    executor = ToolExecutor()
    seen_messages = []

    b = object.__new__(Brain)
    b.running = True
    b._last_offered_action = None
    b._pending_action = None
    b.memory = mem
    b.personality = PersonalityEngine(mem)
    b.tool_executor = executor
    b.intent_classifier = IntentClassifier()
    b.context_analyzer = ContextAnalyzer(mem)
    b.extractor = ProfileExtractor()
    b.conversation_state = None
    b.summarizer = None
    b.orchestrator = None
    b.proactive_engine = None
    b.ai = AIRouter.__new__(AIRouter)
    b.ai.tool_executor = executor
    b.ai.providers = {}
    b.ai.memory = mem
    b.ai.conversation_state = None
    b.ai.on_status = None
    b.ai.on_progress = None
    b.ai.force_local_mode = False
    b.ai.online_provider_available = True
    b.ai.last_used_provider = "groq"

    def _fake_generate(prompt, tools=None, is_planning=False, on_chunk=None, on_reset=None, messages=None):
        seen_messages.append(messages)
        return "The quick 4-second scan only found 2 before timing out. Want me to run a deeper scan to find the rest?", []

    b.ai.generate_with_tools = _fake_generate

    # Turn 1: quick scan returning truncated 2 movies
    t1 = b.think("how many movies i have in my lap?")
    assert "Found 2 movies" in t1
    assert len(quick_calls) == 1

    # Turn 2: natural question sees exact Turn 1 output in multi-turn messages and offers deeper scan
    t2 = b.think("what only 2? i have so much movies")
    assert "deeper scan" in t2.lower()
    assert seen_messages and isinstance(seen_messages[-1], list)
    msg_roles = [m["role"] for m in seen_messages[-1]]
    assert msg_roles[0] == "system"
    assert "assistant" in msg_roles
    assert any("Found 2 movies" in m["content"] for m in seen_messages[-1] if m["role"] == "assistant")

    # Turn 3: user replies bare "yes" -> NEVER "What were you answering yes to?" -> runs deep scan!
    t3 = b.think("yes")
    assert "what were you answering yes to" not in t3.lower()
    assert "Found 7 movies" in t3
    assert deep_calls == [("movies", "all", True)]


def test_multiturn_messages_builder_and_no_blind_yes_no_blocker(monkeypatch):
    from brain.ai.router import AIRouter
    from brain.ai.tool_executor import ToolExecutor
    from brain.brain import Brain
    from brain.cognition.context_analyzer import ContextAnalyzer
    from brain.cognition.intent_classifier import IntentClassifier
    from brain.cognition.personality_engine import PersonalityEngine
    from brain.cognition.profile_extractor import ProfileExtractor
    from brain.memory.unified_context import UnifiedMemoryContextBuilder

    mem = _make_isolated_memory()
    mem.conversation.save("list startup apps", "1. OneDrive (User Registry)", intent="DETERMINISTIC")
    mem.conversation.save("Want to check display settings too?", "Want to check display settings too?", intent="CASUAL_CONVERSATION")

    router = AIRouter.__new__(AIRouter)
    router.force_local_mode = False
    router.online_provider_available = True

    builder = UnifiedMemoryContextBuilder(memory=mem, ai_router=router)
    msgs = builder.build_messages("no", intent_label="TASK_CONTINUATION", include_tool_rules=True)
    assert msgs[0]["role"] == "system"
    assert any(m["role"] == "user" and m["content"] == "list startup apps" for m in msgs)
    assert any(m["role"] == "assistant" and "OneDrive" in m["content"] for m in msgs)
    assert msgs[-1] == {"role": "user", "content": "no"}

    # With _pending_action = None, both "yes" and "no" flow into unified turn cleanly
    executor = ToolExecutor()
    b = object.__new__(Brain)
    b.running = True
    b._last_offered_action = None
    b._pending_action = None
    b.memory = mem
    b.personality = PersonalityEngine(mem)
    b.tool_executor = executor
    b.intent_classifier = IntentClassifier()
    b.context_analyzer = ContextAnalyzer(mem)
    b.extractor = ProfileExtractor()
    b.conversation_state = None
    b.summarizer = None
    b.orchestrator = None
    b.proactive_engine = None

    captured_calls = []

    class _FakeRouter:
        online_provider_available = True
        force_local_mode = False
        last_used_provider = "gemini"

        def _notify(self, _lbl):
            pass

        def _deterministic_route(self, _p):
            return None

        def generate_with_tools(self, prompt, tools=None, on_chunk=None, on_reset=None, messages=None):
            captured_calls.append({"prompt": prompt, "tools": tools, "messages": messages})
            return "Got it — skipping display settings.", []

    b.ai = _FakeRouter()
    r_no = b.think("no")
    assert "no pending action" not in r_no.lower()
    assert "what were you answering" not in r_no.lower()
    assert len(captured_calls) == 1 and isinstance(captured_calls[0]["messages"], list)
    # Non-trivial follow-up exposes bounded tool list
    assert len(captured_calls[0]["tools"]) >= 5

    r_yes = b.think("yes")
    assert "what were you answering yes to" not in r_yes.lower()
    assert len(captured_calls) == 2


def test_unified_loop_executes_tool_via_toolexecutor_and_preserves_destructive_confirmation(tmp_path):
    from brain.ai.groq import GroqModel
    from brain.ai.tool_executor import ToolExecutor
    from brain.brain import Brain
    from brain.cognition.context_analyzer import ContextAnalyzer
    from brain.cognition.intent_classifier import IntentClassifier
    from brain.cognition.personality_engine import PersonalityEngine
    from brain.cognition.profile_extractor import ProfileExtractor

    # Verify destructive confirmation gate on self._pending_action still works identically
    mem = _make_isolated_memory()
    executor = ToolExecutor()
    b = object.__new__(Brain)
    b.running = True
    b._last_offered_action = None
    b._pending_action = {"name": "delete_folder", "arguments": {"path": str(tmp_path / "target_dir")}}
    b.memory = mem
    b.personality = PersonalityEngine(mem)
    b.tool_executor = executor
    b.intent_classifier = IntentClassifier()
    b.context_analyzer = ContextAnalyzer(mem)
    b.extractor = ProfileExtractor()
    b.conversation_state = None
    b.summarizer = None
    b.orchestrator = None
    b.proactive_engine = None
    b.ai = MagicMock()

    cancel_reply = b.think("no")
    assert "cancelled deleting" in cancel_reply.lower()
    assert b._pending_action is None

    # Now set pending action again and confirm with "yes" -> routes to run_pending
    b.tool_executor = MagicMock()
    b.tool_executor.run_pending.return_value = "Deleted folder cleanly."
    b._pending_action = {"name": "delete_folder", "arguments": {"path": str(tmp_path / "target_dir")}}
    b.observer = MagicMock()
    b.observer.get_snapshot.return_value = MagicMock(to_dict=lambda: {})
    b.context_builder = MagicMock()
    b.context_builder.build.return_value = {}
    b.summarizer = MagicMock()
    b.conversation_state = MagicMock()

    confirm_reply = b.think("yes")
    assert confirm_reply == "Deleted folder cleanly."
    b.tool_executor.run_pending.assert_called_once()

    # Verify provider messages multi-turn tool call loop through ToolExecutor
    g = object.__new__(GroqModel)
    g.model = "openai/gpt-oss-120b"
    g.REQUEST_TIMEOUT_SECONDS = 10

    mock_tool_call = SimpleNamespace(
        id="call_1",
        function=SimpleNamespace(name="get_display_settings", arguments="{}"),
    )
    resp1 = SimpleNamespace(choices=[SimpleNamespace(message=SimpleNamespace(content=None, tool_calls=[mock_tool_call]), finish_reason="tool_calls")])
    resp2 = SimpleNamespace(choices=[SimpleNamespace(message=SimpleNamespace(content="Your display is 1920x1200 @ 60 Hz.", tool_calls=None), finish_reason="stop")])

    seen_reqs = []

    class _FakeCompletions:
        def create(self, **kwargs):
            seen_reqs.append(kwargs["messages"])
            return resp1 if len(seen_reqs) == 1 else resp2

    g.client = SimpleNamespace(chat=SimpleNamespace(completions=_FakeCompletions()))
    out_text, used = g.chat_with_tools(
        "fallback",
        [],
        executor,
        messages=[{"role": "system", "content": "sys"}, {"role": "user", "content": "what resolution?"}],
    )
    assert used == ["get_display_settings"]
    assert "1920x1200" in out_text
    assert seen_reqs[0][0]["role"] == "system"


def test_drive_priority_d_before_crossdevice_and_deep_routing(tmp_path, monkeypatch):
    import execution.files as files_mod
    from brain.ai.router import parse_file_category_query

    fake_home = tmp_path / "Home"
    cross_dev = fake_home / "CrossDevice" / "Phone" / "Movies"
    videos_lib = fake_home / "Videos"
    d_drive = tmp_path / "D_Drive"
    d_movies = d_drive / "Movies"
    cross_dev.mkdir(parents=True)
    videos_lib.mkdir(parents=True)
    d_movies.mkdir(parents=True)

    d_film = d_movies / "D_Film.mkv"
    cd_film = cross_dev / "Phone_Film.mp4"
    for p, mb in ((d_film, 180), (cd_film, 160)):
        with open(p, "wb") as f:
            f.seek(mb * 1024 * 1024 - 1)
            f.write(b"\0")

    monkeypatch.setattr(os.path, "expanduser", lambda _p: str(fake_home))

    # Simulate _get_category_scan_roots order cleanly on fake Windows layout
    class _FakePart:
        def __init__(self, mp):
            self.mountpoint = mp
            self.opts = "rw,fixed"

    import psutil
    monkeypatch.setattr(psutil, "disk_partitions", lambda all=False: [_FakePart(str(d_drive))])
    monkeypatch.setenv("SystemDrive", "C:")

    _label_q, quick_roots = files_mod._get_category_scan_roots("all", deep=False)
    assert quick_roots[0] == str(d_drive)
    assert all("CrossDevice" not in r for r in quick_roots)

    _label_d, deep_roots = files_mod._get_category_scan_roots("all", deep=True)
    assert deep_roots[0] == str(d_drive)
    assert deep_roots[-1] == str(fake_home / "CrossDevice")

    # Quick scan returns D_Film.mkv without wasting budget on CrossDevice
    quick_payload = json.loads(files_mod.scan_user_files_by_category("movies", scope="all", deep=False))
    quick_names = {i["name"] for i in quick_payload["items"]}
    assert "D_Film.mkv" in quick_names
    assert "Phone_Film.mp4" not in quick_names

    # Deep scan finishes D:\, libraries, AND deferred CrossDevice at the end
    deep_payload = json.loads(files_mod.scan_user_files_by_category("movies", scope="all", deep=True))
    deep_names = {i["name"] for i in deep_payload["items"]}
    assert {"D_Film.mkv", "Phone_Film.mp4"} <= deep_names

    assert parse_file_category_query("run a deeper scan for movies") == {"category": "movies", "scope": "all", "deep": True}
    assert parse_file_category_query("deep scan my movies") == {"category": "movies", "scope": "all", "deep": True}


def test_privacy_and_echo_box_isolation_preserved():
    from brain.ai.router import (
        _contains_private_attachments,
        is_personal_or_private_query,
        parse_casual_box_request,
        parse_chrome_intent,
        parse_temp_box_leader_command,
    )

    assert _contains_private_attachments("=== ATTACHMENTS ===\nsecret.txt") is True
    assert is_personal_or_private_query("What do you know about me?") is True
    assert parse_casual_box_request("create 3 box") == 3
    assert parse_temp_box_leader_command("close all box") == {"action": "close_all"}
    assert parse_temp_box_leader_command("delete unused echochats") == {"action": "close_unused"}
    for box_cmd in ("create 3 box", "close all box", "delete unused echochats"):
        assert parse_chrome_intent(box_cmd) is None
