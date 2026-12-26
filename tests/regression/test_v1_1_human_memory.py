import json
import os
import sqlite3
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest.mock import MagicMock

import pytest
from PySide6.QtWidgets import QApplication

from brain.brain import Brain
from brain.cognition.conversation_state import ConversationState
from brain.cognition.personality_engine import PersonalityEngine
from brain.memory.conversation_memory import ConversationMemory
from brain.memory.knowledge_base import (
    KnowledgeBase,
    compute_memory_importance,
    compute_memory_strength,
)
from brain.memory.profile_memory import ProfileMemory
from execution.documents import SecureDocumentReader
from interfaces.qt_chat import ChatWindow


def _ensure_qapp():
    app = QApplication.instance()
    if app is None:
        app = QApplication([])
    return app


# ── SECTION 1: v1.0.1 Audit Fixes ─────────────────────────────────────────────

def test_main_startup_log_path_uses_portable_root():
    main_py = Path(__file__).resolve().parents[2] / "main.py"
    header = "\n".join(main_py.read_text(encoding="utf-8").splitlines()[:35])
    assert "D:\\PROJECTS###\\echo_structure\\echo" not in header
    assert "_ROOT_DIR" in header
    assert "test_startup.log" in header


def test_annotate_latest_selection_preserves_up_to_50_entries(tmp_path):
    conv_file = tmp_path / "conversations.json"
    entries = [
        {
            "user": f"turn {i}",
            "assistant": f"reply {i}",
            "time": datetime.now().isoformat(),
            "session_id": "s1",
        }
        for i in range(35)
    ]
    entries[-1]["tool_results"] = [
        {
            "tool": "find_files",
            "list_result": True,
            "summary": "files",
            "entities": [{"id": "file_1", "name": "a.txt"}, {"id": "file_2", "name": "b.txt"}],
        }
    ]
    conv_file.write_text(json.dumps(entries), encoding="utf-8")

    mem = ConversationMemory(file_path=str(conv_file), archive=False)
    assert mem.annotate_latest_selection("file_2") is True

    saved = json.loads(conv_file.read_text(encoding="utf-8"))
    assert len(saved) == 35
    assert saved[-1]["tool_results"][0]["selected_entity"]["id"] == "file_2"


def test_secure_document_reader_allows_non_system_drive_and_blocks_sensitive_paths(monkeypatch):
    # Safe local data drive paths are allowed (even when not inside C:\Users)
    assert SecureDocumentReader._is_safe_path(r"D:\Work\notes.txt") is True
    assert SecureDocumentReader._is_safe_path(os.path.join(os.path.expanduser("~"), "Documents", "todo.md")) is True

    # UNC network paths, traversal, protected OS dirs, and credential stores are blocked
    assert SecureDocumentReader._is_safe_path(r"\\fileserver\share\secret.txt") is False
    assert SecureDocumentReader._is_safe_path(r"D:\Work\..\..\Windows\System32\drivers\etc\hosts") is False
    assert SecureDocumentReader._is_safe_path(r"C:\Windows\System32\config\SAM") is False
    assert SecureDocumentReader._is_safe_path(r"C:\Program Files\App\config.json") is False
    assert SecureDocumentReader._is_safe_path(r"C:\ProgramData\secret.txt") is False
    assert SecureDocumentReader._is_safe_path(r"C:\Users\test\AppData\Local\tokens.json") is False
    assert SecureDocumentReader._is_safe_path(r"C:\Users\test\.ssh\id_rsa") is False
    assert SecureDocumentReader._is_safe_path(r"D:\Work\.env") is False


def test_qt_idle_timer_triggers_idle_reset_when_visible():
    qapp = _ensure_qapp()
    chat = ChatWindow()
    try:
        assert chat._idle_check_timer.interval() == 60_000
        chat.show()
        qapp.processEvents()
        assert chat._idle_check_timer.isActive() is True

        called = []
        chat.apply_idle_reset_if_expired = lambda: called.append(True)
        chat._idle_check_timer.timeout.emit()
        qapp.processEvents()
        assert len(called) == 1

        chat.hide()
        qapp.processEvents()
        assert chat._idle_check_timer.isActive() is False
    finally:
        chat.close()
        qapp.processEvents()


# ── SECTION 2: Chat Continuity & Topic Tracking ───────────────────────────────

def test_conversation_state_tracks_topics_and_preserves_across_pronoun_followups(tmp_path, monkeypatch):
    monkeypatch.setattr("brain.cognition.conversation_state.DATABASE_DIR", str(tmp_path))
    cs = ConversationState(ai_router=None, project_memory=None)

    cs._apply_deterministic_updates("Explain Docker", "Docker packages apps in containers.", None, 100.0)
    assert cs.state["current_topic"] == "Docker"

    cs._apply_deterministic_updates("How do I install it?", "Install Docker Desktop.", None, 101.0)
    assert cs.state["current_topic"] == "Docker"

    cs._apply_deterministic_updates("What about on Windows?", "Enable WSL2 first.", None, 102.0)
    assert cs.state["current_topic"] == "Docker"

    cs._apply_deterministic_updates("Explain Kubernetes", "Kubernetes orchestrates containers.", None, 103.0)
    assert cs.state["current_topic"] == "Kubernetes"
    assert cs.state["previous_topic"] == "Docker"


def test_think_fast_conversation_expands_pronoun_queries_and_scales_budget_online():
    brain = Brain.__new__(Brain)
    brain.ai = MagicMock()
    brain.ai.force_local_mode = True
    brain.ai.online_provider_available = False
    brain.ai.generate_with_tools.return_value = ("Install Docker Desktop on Windows.", [])
    brain.memory = MagicMock()
    brain.memory.profile.preferences.return_value = []
    brain.memory.profile.load.return_value = {}
    brain.memory.conversation.load.return_value = [
        {
            "user": f"turn {i} " + ("u" * 240),
            "assistant": f"reply {i} " + ("a" * 300),
            "time": datetime.now().isoformat(),
            "session_id": "s1",
            "intent": "CASUAL_CONVERSATION",
        }
        for i in range(9)
    ]
    brain.memory.conversation.save.return_value = ("s1", None)
    brain.memory.knowledge.search_conversations.return_value = []
    brain.memory.knowledge.recent_summaries.return_value = []
    brain.conversation_state = MagicMock()
    brain.conversation_state.state = {
        "current_topic": "Docker",
        "previous_topic": "Linux",
        "recent_decisions": ["Use Alpine base image"],
        "unresolved_issues": [],
    }
    brain.summarizer = None
    brain.orchestrator = None
    brain.personality = PersonalityEngine(brain.memory)

    brain._think_fast_conversation("How do I install it?")

    search_query = brain.memory.knowledge.search_conversations.call_args.args[0]
    assert "Docker" in search_query
    offline_prompt = brain.ai.generate_with_tools.call_args.args[0]
    assert "=== ACTIVE CONVERSATION THREAD ===" in offline_prompt
    assert "Current topic: Docker" in offline_prompt
    assert "turn 2 " not in offline_prompt  # 9 total -> last 6 offline (turns 3..8)
    assert "turn 3 " in offline_prompt
    assert "u" * 180 not in offline_prompt  # capped at 160 offline

    # Switch to confirmed online mode -> expands up to 10 turns and wider truncation caps
    brain.ai.force_local_mode = False
    brain.ai.online_provider_available = True
    brain._think_fast_conversation("How do I install it?")
    online_prompt = brain.ai.generate_with_tools.call_args.args[0]
    assert "turn 0 " in online_prompt  # 9 total fits inside 10 online window (turns 0..8)
    assert "u" * 180 in online_prompt


def test_cross_session_carryover_within_24h_and_summarizer_triggered_on_rollover():
    now = datetime.now()
    brain = Brain.__new__(Brain)
    brain.ai = MagicMock()
    brain.ai.force_local_mode = True
    brain.ai.online_provider_available = False
    brain.ai.generate_with_tools.return_value = ("Continuing our Rust discussion.", [])
    brain.memory = MagicMock()
    brain.memory.profile.preferences.return_value = []
    brain.memory.profile.load.return_value = {}
    brain.memory.conversation.load.return_value = [
        {
            "user": "Very old topic from last week",
            "assistant": "Old reply",
            "time": (now - timedelta(days=3)).isoformat(),
            "session_id": "s_ancient",
            "intent": "CASUAL_CONVERSATION",
        },
        {
            "user": "We compared Rust vs Go earlier",
            "assistant": "Rust gives zero-cost abstractions.",
            "time": (now - timedelta(hours=5)).isoformat(),
            "session_id": "s_old",
            "intent": "CASUAL_CONVERSATION",
        },
        {
            "user": "Back again now",
            "assistant": "Welcome back!",
            "time": now.isoformat(),
            "session_id": "s_new",
            "intent": "FAST_CONVERSATION",
        },
    ]
    brain.memory.conversation.save.return_value = ("s_new", "s_old")
    brain.memory.knowledge.search_conversations.return_value = []
    brain.conversation_state = MagicMock()
    brain.conversation_state.state = {}
    brain.summarizer = MagicMock()
    brain.orchestrator = None
    brain.personality = PersonalityEngine(brain.memory)

    brain._think_fast_conversation("What were we comparing?")

    prompt = brain.ai.generate_with_tools.call_args.args[0]
    assert "We compared Rust vs Go earlier" in prompt
    assert "Very old topic from last week" not in prompt
    brain.summarizer.summarize_session_async.assert_called_once_with("s_old", None)


def test_temporal_recall_surfaces_recent_summaries():
    brain = Brain.__new__(Brain)
    brain.ai = MagicMock()
    brain.ai.force_local_mode = True
    brain.ai.online_provider_available = False
    brain.ai.generate_with_tools.return_value = ("Earlier we discussed Echo v1.1 memory.", [])
    brain.memory = MagicMock()
    brain.memory.profile.preferences.return_value = []
    brain.memory.profile.load.return_value = {}
    brain.memory.conversation.load.return_value = []
    brain.memory.conversation.save.return_value = ("s1", None)
    brain.memory.knowledge.search_conversations.return_value = []
    brain.memory.knowledge.recent_summaries.return_value = [
        {
            "session_id": "s_prev",
            "project": "echo",
            "summary_text": "Designed Ebbinghaus decay curves for Echo v1.1 memory.",
            "timestamp": "2026-12-02T18:00:00",
        }
    ]
    brain.conversation_state = MagicMock()
    brain.conversation_state.state = {}
    brain.summarizer = None
    brain.orchestrator = None
    brain.personality = PersonalityEngine(brain.memory)

    brain._think_fast_conversation("What were we talking about earlier?")
    prompt = brain.ai.generate_with_tools.call_args.args[0]
    assert "=== RELEVANT PAST CONVERSATIONS (RETRIEVED) ===" in prompt
    assert "Designed Ebbinghaus decay curves for Echo v1.1 memory." in prompt


# ── SECTION 3: Human-Brain Memory Decay & Reinforcement ──────────────────────

def test_ebbinghaus_decay_importance_and_reinforcement_curves():
    imp_pref = compute_memory_importance("Remember that my favorite IDE is VS Code")
    imp_task = compute_memory_importance("Fixing the audio driver bug")
    imp_trivial = compute_memory_importance("hi", "hello")
    assert imp_pref >= 0.85
    assert imp_task >= 0.65
    assert imp_trivial <= 0.25

    for days in (1.0, 7.0, 30.0):
        s_high = compute_memory_strength(imp_pref, 0, days)
        s_low = compute_memory_strength(imp_trivial, 0, days)
        s_reinf = compute_memory_strength(imp_pref, 3, days)
        assert s_high > s_low
        assert s_reinf > s_high

    assert compute_memory_strength(0.20, 0, 365.0, pinned=True) == 1.0


def test_knowledge_base_reinforces_on_retrieval_and_prunes_faded_trivial_rows(tmp_path, monkeypatch):
    import brain.memory.knowledge_base as kb_mod

    monkeypatch.setattr(kb_mod, "DATABASE_DIR", str(tmp_path))
    kb = KnowledgeBase(start_background=False)

    now = datetime.now()
    old_45d = (now - timedelta(days=45)).isoformat()
    old_2d = (now - timedelta(days=2)).isoformat()

    kb.add_conversation_exchange("s1", "echo", "hi", "hello alpha", old_45d, intent="GREETING")
    kb.add_conversation_exchange(
        "s1", "echo", "Remember that my favorite language is Rust", "Got it, Rust.", old_45d, intent="PREFERENCE"
    )
    kb.add_conversation_exchange(
        "s1", "echo", "quick status check note", "Status nominal alpha", old_45d, intent="CASUAL_CONVERSATION", importance=0.20, pinned=True
    )
    kb.add_conversation_exchange("s2", "echo", "Docker compose setup", "Use compose v2", old_2d, intent="TASK")

    # Search recent Docker exchange -> reinforces it in SQLite
    hits = kb.search_conversations("Docker compose", limit=3, now_ts=now)
    assert len(hits) == 1
    assert hits[0]["reinforcement_count"] == 1

    # Old trivial unreinforced greeting should be pruned; important & pinned entries survive
    deleted = kb.prune_faded_memories(min_age_days=30, strength_threshold=0.08, now_ts=now)
    assert deleted == 1

    with sqlite3.connect(kb.db_path) as conn:
        rows = conn.execute("SELECT user_msg FROM conversation_history ORDER BY rowid").fetchall()
        users = [r[0] for r in rows]
        assert "hi" not in users
        assert "Remember that my favorite language is Rust" in users
        assert "quick status check note" in users
        assert "Docker compose setup" in users


def test_profile_memory_reinforcement_and_legacy_compatibility(tmp_path, monkeypatch):
    profile_file = tmp_path / "profile.json"
    future = (datetime.now(timezone.utc) + timedelta(days=10)).isoformat()
    # Seed legacy entry without reinforcement_count or last_accessed_at
    profile_file.write_text(
        json.dumps(
            {
                ProfileMemory._RESERVED: [
                    {
                        "key": "favorite_language",
                        "value": "Java",
                        "source": "explicit",
                        "confidence": 1.0,
                        "updated_at": datetime.now(timezone.utc).isoformat(),
                        "expires_at": future,
                    }
                ]
            }
        ),
        encoding="utf-8",
    )

    monkeypatch.setattr("brain.memory.profile_memory.PROFILE_FILE", str(profile_file))
    pm = ProfileMemory()
    prefs = pm.preferences()
    assert len(prefs) == 1 and prefs[0]["value"] == "Java"

    touched = pm.touch_preferences(["favorite_language"])
    assert touched == 1
    updated_prefs = pm.preferences()
    assert updated_prefs[0]["reinforcement_count"] == 1
    assert "last_accessed_at" in updated_prefs[0]

    assert pm.remember_preference("editor", "VS Code") is True
    assert any(p["key"] == "editor" and p["reinforcement_count"] == 0 for p in pm.preferences())


# ── Live Regression Fixes (Online Transition, Substantive Recall, Text-Only UI) ─

def test_offline_to_online_transition_recovers_and_prefers_ready_cloud_provider(monkeypatch):
    from brain.ai.health import HealthState
    from brain.ai.router import AIRouter
    from brain.memory.semantic_cache import SemanticCache

    router = AIRouter.__new__(AIRouter)
    groq_mock = MagicMock()
    groq_mock.model = "qwen/qwen3.8-27b"
    groq_mock.api_key = "test-groq-key"
    groq_mock.CAPABILITIES = {"chat": True, "tools": True, "fast": True, "cloud": True}
    groq_mock.is_healthy.return_value = True
    groq_mock.generate_stream = MagicMock(side_effect=lambda *a, **kw: iter(["Docker is containerized isolation."]))

    gemini_mock = MagicMock()
    gemini_mock.model = "gemini-2.5-flash"
    gemini_mock.api_key = "test-gemini-key"
    gemini_mock.CAPABILITIES = {"chat": True, "tools": True, "complex": True, "cloud": True}
    gemini_mock.is_healthy.return_value = True

    local_mock = MagicMock()
    local_mock.model = "local_qwen"
    local_mock.CAPABILITIES = {"chat": True, "tools": True, "cloud": False}
    local_mock.is_healthy.return_value = True

    router.providers = {"groq": groq_mock, "gemini": gemini_mock, "local_qwen": local_mock}
    router.ollama = MagicMock(is_offline=True, CAPABILITIES={"chat": True, "tools": False})
    router.phi4_mini = MagicMock(is_offline=True, CAPABILITIES={"chat": True, "tools": False})

    from brain.ai.health import ProviderHealthManager
    router.health = ProviderHealthManager()
    for pname, p in router.providers.items():
        router.health.register_provider(pname, p.CAPABILITIES)

    # Simulate earlier offline cooldown on cloud providers
    router.health.get_health("groq").state = HealthState.UNAVAILABLE
    router.health.get_health("groq").cooldown_until = time.time() + 120.0
    router.health.get_health("gemini").state = HealthState.UNAVAILABLE
    router.health.get_health("gemini").cooldown_until = time.time() + 120.0

    router.force_local_mode = False
    router.override_provider = None
    router.online_provider_available = False
    router.last_used_provider = "local_qwen"
    router.last_used_status = None
    router.consecutive_failures = 0
    router._fallback_idx = 0
    router.on_status = None
    router.on_progress = None
    router.orchestrator = None
    router.tool_executor = None

    monkeypatch.setattr("brain.ai.router._has_internet", lambda timeout=1.5: True)
    assert router._sample_network_availability() is True
    assert router.online_provider_available is True

    # Even FAST_RESPONSE must select recovered cloud over local_qwen once online
    chain = router._get_provider_chain("FAST_RESPONSE", requires_tools=False, local_only=False)
    assert chain[0][0] in ("groq", "gemini")

    # Pronoun follow-ups and temporal recall never hit stale semantic cache
    assert SemanticCache.is_cache_safe(SemanticCache, "How do I install it on Windows?") is False
    assert SemanticCache.is_cache_safe(SemanticCache, "What were we talking about earlier?") is False


def test_deterministic_volume_and_math_do_not_clobber_substantive_topic_or_temporal_recall(tmp_path, monkeypatch):
    monkeypatch.setattr("brain.cognition.conversation_state.DATABASE_DIR", str(tmp_path))
    monkeypatch.setattr("brain.memory.knowledge_base.DATABASE_DIR", str(tmp_path))
    monkeypatch.setattr("brain.memory.conversation_memory.CONVERSATIONS_FILE", str(tmp_path / "conversations.json"))

    cs = ConversationState(ai_router=None, project_memory=None)
    cs._apply_deterministic_updates("Explain Docker in 2 short sentences", "Docker runs apps in containers.", None, 100.0)
    assert cs.state["current_topic"] == "Docker"

    # Ephemeral OS / math checks must preserve Docker as current_topic
    cs._apply_deterministic_updates("what is my volume?", "Volume is 50%.", None, 101.0)
    cs._apply_deterministic_updates("what is 15 * 14?", "210", None, 102.0)
    cs._apply_deterministic_updates("What were we talking about earlier?", "", None, 103.0)
    assert cs.state["current_topic"] == "Docker"

    kb = KnowledgeBase(start_background=False)
    now_iso = datetime.now().isoformat()
    kb.add_conversation_exchange("s1", "unknown", "Explain Docker in 2 short sentences", "Docker isolates apps in containers.", now_iso, intent="GENERAL_QUESTION")
    kb.add_conversation_exchange("s1", "unknown", "what is my volume?", "Volume is 50%.", now_iso, intent="DETERMINISTIC")
    kb.add_conversation_exchange("s1", "unknown", "what is 15 * 14?", "210", now_iso, intent="DETERMINISTIC")

    brain = Brain.__new__(Brain)
    brain.ai = MagicMock()
    brain.ai.force_local_mode = False
    brain.ai.online_provider_available = True
    brain.ai.generate_with_tools.return_value = ("We were discussing Docker.", [])
    brain.memory = MagicMock()
    brain.memory.profile.preferences.return_value = []
    brain.memory.profile.load.return_value = {}
    brain.memory.knowledge = kb
    brain.memory.conversation = ConversationMemory(file_path=str(tmp_path / "conversations.json"), archive=False)
    brain.memory.conversation.save("Explain Docker in 2 short sentences", "Docker isolates apps in containers.", intent="GENERAL_QUESTION")
    brain.memory.conversation.save("what is my volume?", "Volume is 50%.", intent="DETERMINISTIC")
    brain.memory.conversation.save("what is 15 * 14?", "210", intent="DETERMINISTIC")
    brain.conversation_state = cs
    brain.summarizer = None
    brain.orchestrator = None
    brain.personality = PersonalityEngine(brain.memory)

    # _try_deterministic_route must NOT enqueue async state overwrite on ephemeral turns
    brain.ai._deterministic_route.return_value = ("210", [])
    brain.tool_executor = MagicMock()
    brain.tool_executor.take_pending.return_value = None
    brain.conversation_state = MagicMock(wraps=cs)
    brain._try_deterministic_route("what is 15 * 14?")
    brain.conversation_state.trigger_background_update.assert_not_called()

    brain.conversation_state = cs
    brain._think_fast_conversation("What were we talking about earlier?")
    prompt = brain.ai.generate_with_tools.call_args.args[0]
    assert "Current topic: Docker" in prompt
    assert "Explain Docker in 2 short sentences" in prompt
    assert "what is 15 * 14?" not in prompt
    assert prompt.index("=== RELEVANT RECENT CHAT ===") < prompt.index("=== USER MESSAGE ===")


def test_text_only_chat_composer_has_no_mic_button():
    from interfaces.qt_composer import ChatComposer

    _ensure_qapp()
    composer = ChatComposer()
    try:
        assert not hasattr(composer, "voice_btn")
        assert not hasattr(composer, "voice_manager")
        assert composer.plus_btn.text() == "+"
        assert composer.send_btn.text() == "↑"
    finally:
        composer.deleteLater()


def test_cerebras_streaming_think_filter_label_and_attachment_isolation(monkeypatch):
    from brain.ai.cerebras import CerebrasModel
    from brain.ai.health import HealthState, ProviderHealthManager
    from brain.ai.router import AIRouter

    class FakeHttpResponse:
        def __init__(self, lines):
            self._lines = iter(lines)
            self.status = 200

        def readline(self):
            return next(self._lines, b"")

        def __enter__(self):
            return self

        def __exit__(self, *args):
            return False

    provider = CerebrasModel.__new__(CerebrasModel)
    provider.model = "qwen-3.8-27b"
    provider.api_key = "test-cerebras-key"
    provider.url = "https://api.cerebras.ai/v1/chat/completions"

    # Missing key raises cleanly without crashing init
    no_key = CerebrasModel(model="qwen-3.8-27b")
    no_key.api_key = None
    with pytest.raises(ValueError, match="CEREBRAS_API_KEY"):
        no_key.generate("hi")

    captured_payloads = []

    def fake_urlopen(req, timeout=None):
        captured_payloads.append(json.loads(req.data.decode("utf-8")))
        sse = [
            f"data: {json.dumps({'choices': [{'delta': {'content': '<think>hidden'}}]})}\n".encode("utf-8"),
            f"data: {json.dumps({'choices': [{'delta': {'content': '</think>Hello '}}]})}\n".encode("utf-8"),
            f"data: {json.dumps({'choices': [{'delta': {'content': 'Cerebras'}}]})}\n".encode("utf-8"),
            b"data: [DONE]\n",
        ]
        return FakeHttpResponse(sse)

    chunks = []
    monkeypatch.setattr("urllib.request.urlopen", fake_urlopen)
    out = "".join(provider.generate_stream("Explain Docker", on_chunk=chunks.append, timeout=5.0))
    assert chunks == ["Hello ", "Cerebras"]
    assert out == "Hello Cerebras"
    assert captured_payloads[0]["reasoning_effort"] == "none"

    # Router checks: label + chain ordering + attachment isolation
    router = AIRouter.__new__(AIRouter)
    groq_mock = MagicMock(client=object(), model="qwen/qwen3.8-27b", CAPABILITIES={"chat": True, "tools": True, "cloud": True})
    gemini_mock = MagicMock(client=object(), model="gemini-2.5-flash", CAPABILITIES={"chat": True, "tools": True, "cloud": True})
    cerebras_mock = MagicMock(api_key="csk-test", model="qwen-3.8-27b", CAPABILITIES=CerebrasModel.CAPABILITIES)
    cerebras_mock.generate.side_effect = AssertionError("Cerebras must never receive private attachments")
    local_mock = MagicMock(is_offline=False, model="qwen2.5", CAPABILITIES={"chat": True, "tools": True, "offline": True})
    local_mock.is_healthy.return_value = True
    local_mock.generate.return_value = "Local private summary"

    router.providers = {
        "groq": groq_mock,
        "cerebras": cerebras_mock,
        "gemini": gemini_mock,
        "local_qwen": local_mock,
    }
    router.ollama = MagicMock(is_offline=True, CAPABILITIES={"chat": True, "tools": False})
    router.phi4_mini = MagicMock(is_offline=True, CAPABILITIES={"chat": True, "tools": False})
    router.health = ProviderHealthManager()
    for name, prov in router.providers.items():
        router.health.register_provider(name, prov.CAPABILITIES)
        router.health.get_health(name).state = HealthState.HEALTHY

    router.force_local_mode = False
    router.override_provider = None
    router.online_provider_available = True
    router.last_used_provider = None
    router.last_used_status = None
    router.consecutive_failures = 0
    router._fallback_idx = 0
    router.on_status = None
    router.on_progress = None
    router.orchestrator = None
    router.tool_executor = None

    # Even though Cerebras model name contains "qwen", label must always be Online • Cerebras
    assert router._used_route_label("cerebras", cerebras_mock) == "Online • Cerebras"

    # Chat/General priority: groq -> cerebras -> gemini -> local
    chat_chain = [n for n, _ in router._get_provider_chain("SIMPLE_CHAT", requires_tools=False)]
    assert chat_chain[:4] == ["groq", "cerebras", "gemini", "local_qwen"]

    # Reasoning/Coding priority: gemini -> cerebras -> groq -> local
    reason_chain = [n for n, _ in router._get_provider_chain("REASONING", requires_tools=False)]
    assert reason_chain[:4] == ["gemini", "cerebras", "groq", "local_qwen"]

    # Attachments must block all cloud providers (including cerebras)
    reply = router.generate("SIMPLE_CHAT", "Read this\n\n=== ATTACHMENTS ===\nsecret")
    assert reply == "Local private summary"
    cerebras_mock.generate.assert_not_called()


# ── v1.1.0 Release Fixes (Max 2 Bubbles, Silent Text-Only, Cloud Models & Cold Start) ──

def test_chat_window_never_shows_more_than_one_bubble_while_thinking_or_two_with_reply():
    qapp = _ensure_qapp()
    chat = ChatWindow()
    try:
        chat.show()
        chat.append_restart_notice("I'm back! Restart complete.")
        qapp.processEvents()
        assert chat.messages_layout.count() == 1

        # Sending a new message clears the restart notice immediately (1 bubble while thinking)
        chat.input_field.setText("Explain Docker in 2 short sentences")
        chat.submit_message()
        qapp.processEvents()
        assert chat.messages_layout.count() == 1
        assert chat.messages_layout.itemAt(0).widget().text_label.text() == "Explain Docker in 2 short sentences"

        # Receiving reply keeps exactly 2 bubbles (You + Echo)
        chat.receive_response("Docker runs apps in lightweight containers.")
        qapp.processEvents()
        assert chat.messages_layout.count() == 2

        # Sending another follow-up clears both previous bubbles immediately -> 1 bubble again
        chat.input_field.setText("How do I install it on Windows?")
        chat.submit_message()
        qapp.processEvents()
        assert chat.messages_layout.count() == 1
        assert chat.messages_layout.itemAt(0).widget().text_label.text() == "How do I install it on Windows?"
    finally:
        chat.close()
        qapp.processEvents()


def test_echo_notifications_are_silent_and_voice_input_module_removed():
    from unittest.mock import patch
    from interfaces.notifications import NotificationManager
    import config.settings as settings

    repo_root = Path(__file__).resolve().parents[2]
    assert not (repo_root / "interfaces" / "voice_input.py").exists()

    with patch.object(settings, "DESKTOP_NOTIFICATIONS_ENABLED", True):
        mgr = NotificationManager()
        shown_toasts = []
        mgr._toaster.show_toast = lambda t: shown_toasts.append(t)
        mgr.notify_response_completed("Docker question", "Done", is_focused=False)
        mgr.notify_task_update("Task finished", is_focused=False)

    assert len(shown_toasts) == 2
    assert all(getattr(t.audio, "silent", False) is True for t in shown_toasts)


def test_local_llm_cold_start_retry_and_cloud_verified_model_defaults(monkeypatch):
    from unittest.mock import patch
    from brain.ai.cerebras import CerebrasModel
    from brain.ai.gemini import GeminiModel
    from brain.ai.groq import GroqModel
    from brain.ai.local_llm import LocalInferenceManager, LocalLLMProvider

    # Verify verified production default model IDs across all 3 cloud adapters
    assert GroqModel().model == "openai/gpt-oss-120b"
    assert CerebrasModel().model == "gpt-oss-120b"
    assert GeminiModel().model == "gemini-3.5-flash-lite"

    # Cerebras gpt-oss-120b uses reasoning_effort="low" for fast chat responses
    cerebras = CerebrasModel(model="gpt-oss-120b")
    payload = cerebras._build_payload([{"role": "user", "content": "hi"}])
    assert payload["reasoning_effort"] == "low"

    # Post-restart cold-start recovery: first spawn crashes while old server releases port, retry succeeds
    LocalInferenceManager._instance = None
    try:
        provider = LocalLLMProvider()
        crashed_proc = MagicMock()
        crashed_proc.poll.return_value = 1
        healthy_proc = MagicMock()
        healthy_proc.poll.return_value = None

        health_ok = MagicMock(status=200)
        health_ok.__enter__.return_value = health_ok
        health_ok.__exit__.return_value = None

        monkeypatch.setattr("time.sleep", lambda _s: None)
        with patch("os.path.exists", return_value=True), \
             patch("subprocess.Popen", side_effect=[crashed_proc, healthy_proc]) as mock_popen, \
             patch("urllib.request.urlopen", side_effect=[ConnectionResetError(), ConnectionResetError(), health_ok]):
            provider.manager.start()

        assert mock_popen.call_count == 2
        assert provider.manager._process is healthy_proc
    finally:
        LocalInferenceManager._instance = None


def test_first_turn_after_startup_probes_online_and_holds_402_quota_errors(monkeypatch):
    from unittest.mock import patch
    from brain.ai.health import HealthState, ProviderHealthManager
    from brain.ai.router import AIRouter

    router = AIRouter.__new__(AIRouter)
    groq_mock = MagicMock(client=object(), model="openai/gpt-oss-120b", CAPABILITIES={"chat": True, "tools": True, "cloud": True})
    gemini_mock = MagicMock(client=object(), model="gemini-3.5-flash-lite", CAPABILITIES={"chat": True, "tools": True, "cloud": True})
    local_mock = MagicMock(is_offline=False, model="qwen2.5", CAPABILITIES={"chat": True, "tools": True, "offline": True})
    local_mock.is_healthy.return_value = True

    router.providers = {"groq": groq_mock, "gemini": gemini_mock, "local_qwen": local_mock}
    router.ollama = MagicMock(is_offline=True, CAPABILITIES={"chat": True, "tools": False})
    router.phi4_mini = MagicMock(is_offline=True, CAPABILITIES={"chat": True, "tools": False})
    router.health = ProviderHealthManager()
    for name, prov in router.providers.items():
        router.health.register_provider(name, prov.CAPABILITIES)
        router.health.get_health(name).state = HealthState.HEALTHY

    router.force_local_mode = False
    router.override_provider = None
    router.online_provider_available = None
    router.last_used_provider = None
    router.last_used_status = None
    router.consecutive_failures = 0
    router._fallback_idx = 0
    router.on_status = None
    router.on_progress = None
    router.orchestrator = None
    router.tool_executor = None

    with patch("brain.ai.router._has_internet", return_value=True):
        chain = [n for n, _ in router._get_provider_chain("SIMPLE_CHAT", requires_tools=False)]
    assert router.online_provider_available is True
    assert chain[0] == "groq"

    # Offline startup fallback works cleanly with zero crash
    router.online_provider_available = None
    with patch("brain.ai.router._has_internet", return_value=False):
        offline_chain = [n for n, _ in router._get_provider_chain("SIMPLE_CHAT", requires_tools=False)]
    assert router.online_provider_available is False
    assert offline_chain == ["local_qwen"]

    # HTTP 402 payment_required / 404 model_not_found enter AUTH_ERROR hold (not cleared on reconnect)
    router.health.record_failure("gemini", "SIMPLE_CHAT", "HTTP Error 402: payment_required")
    assert router.health.get_health("gemini").state == HealthState.AUTH_ERROR
    router._recover_online_providers()
    assert router.health.get_health("gemini").state == HealthState.AUTH_ERROR
