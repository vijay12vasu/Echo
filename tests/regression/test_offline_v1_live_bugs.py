from unittest.mock import MagicMock

import pytest
from PySide6.QtCore import Qt
from PySide6.QtWidgets import QApplication

from brain.ai.router import (
    AIRouter,
    _evaluate_math_prompt,
    _extract_delete_target,
    requires_internet,
)
from brain.brain import Brain
from brain.cognition.intent_classifier import Intent, IntentClassifier
from brain.cognition.personality_engine import PersonalityEngine
from brain.memory.semantic_cache import SemanticCache
from interfaces.qt_chat import ChatWindow, MessageBubble


@pytest.fixture(scope="module")
def qapp():
    app = QApplication.instance()
    if app is None:
        app = QApplication([])
    return app


def _make_brain_with_real_router(mock_executor, *, offline=True):
    router = AIRouter.__new__(AIRouter)
    router.tool_executor = mock_executor
    router.providers = {}
    router.ollama = MagicMock(is_offline=True, model="")
    router.phi4_mini = None
    router.override_provider = None
    router.force_local_mode = offline
    router.online_provider_available = False if offline else True
    router.last_used_provider = None
    router.last_used_status = None
    router.consecutive_failures = 0
    router.on_status = None
    router.on_progress = None
    router.memory = MagicMock()
    router.conversation_state = MagicMock()

    statuses = []
    router.on_status = statuses.append

    brain = Brain.__new__(Brain)
    brain.ai = router
    brain.tool_executor = mock_executor
    brain.memory = MagicMock()
    brain.memory.profile.preferences.return_value = []
    brain.memory.conversation.load.return_value = []
    brain.memory.conversation.save.return_value = ("sess-1", None)
    brain.memory.knowledge.search_conversations.return_value = []
    brain.conversation_state = MagicMock()
    brain.orchestrator = None
    brain.personality = PersonalityEngine(brain.memory)
    brain.extractor = MagicMock()
    brain.extractor.preference_to_forget.return_value = None
    brain.extractor.extract.return_value = None
    brain._pending_action = None
    brain._answer_proactive_history = lambda _m: None
    return brain, statuses


def test_math_question_evaluates_deterministically_offline():
    executor = MagicMock()
    executor.take_pending.return_value = None
    executor.get_turn_records.return_value = []
    brain, statuses = _make_brain_with_real_router(executor, offline=True)
    brain.ai.generate_with_tools = MagicMock(side_effect=AssertionError("LLM must not be called for arithmetic"))

    reply = brain.think("What is 485 * 37?")

    assert reply == "17945"
    assert all("Internet required" not in s for s in statuses)
    assert statuses == ["Offline • Local • Tools"]


@pytest.mark.parametrize(
    "prompt,expected",
    [
        ("What is 485 * 37?", "17945"),
        ("485 * 37", "17945"),
        ("Calculate (12 + 8) * 3", "60"),
        ("How much is 144 divided by 12?", "12"),
        ("2026-12-02", None),
        ("5 / 0", None),
    ],
)
def test_evaluate_math_prompt_edge_cases(prompt, expected):
    assert _evaluate_math_prompt(prompt) == expected


def test_semantic_cache_blocks_math_hardware_identity_and_number_mismatches(tmp_path, monkeypatch):
    monkeypatch.setattr("brain.memory.semantic_cache.DATABASE_DIR", str(tmp_path))
    cache = SemanticCache()
    cache.clear()

    assert not cache.is_cache_safe("What is 485 * 37?")
    assert not cache.is_cache_safe("What are my laptop specifications?")
    assert not cache.is_cache_safe("How much battery do I have left?")
    assert not cache.is_cache_safe("Which apps are using the most RAM right now?")
    assert not cache.is_cache_safe("Hey Echo, who are you?")

    # Even if an unrelated Q&A or another arithmetic query was stored earlier,
    # lookup must never return it for "What is 485 * 37?".
    cache.store("What is the capital of France?", "The capital of France is Paris.", "ollama")
    cache.store("What is 10 * 20?", "200", "ollama")
    assert cache.lookup("What is 485 * 37?") is None


def test_mixed_greeting_identity_question_not_swallowed_and_ignores_greeting_history():
    ic = IntentClassifier()
    assert ic.classify("Hey Echo").intent == Intent.GREETING
    assert ic.classify("Hey Echo, who are you?").intent == Intent.GENERAL_QUESTION

    brain = Brain.__new__(Brain)
    brain.ai = MagicMock()
    brain.ai.online_provider_available = False
    brain.ai.force_local_mode = True
    brain.ai._deterministic_route.return_value = None
    brain.ai.generate_with_tools.return_value = ("I'm Echo, your offline-first desktop companion.", [])
    brain.tool_executor = MagicMock()
    brain.tool_executor.take_pending.return_value = None
    brain.tool_executor.get_turn_records.return_value = []
    brain.memory = MagicMock()
    brain.memory.profile.preferences.return_value = []
    brain.memory.conversation.load.return_value = [
        {"user": "hey", "assistant": "Hey there! Good to see you back.", "intent": "FAST_CONVERSATION", "session_id": "s1"}
    ]
    brain.memory.conversation.save.return_value = ("s1", None)
    brain.conversation_state = MagicMock()
    brain.orchestrator = None
    brain.personality = PersonalityEngine(brain.memory)
    brain.extractor = MagicMock()
    brain.extractor.preference_to_forget.return_value = None
    brain.extractor.extract.return_value = None
    brain._pending_action = None
    brain._answer_proactive_history = lambda _m: None

    response = brain.think("Hey Echo, who are you?")

    assert "Echo" in response
    prompt = brain.ai.generate_with_tools.call_args.args[0]
    assert "=== ECHO IDENTITY ===" in prompt
    assert "Hey there! Good to see you back." not in prompt


@pytest.mark.parametrize(
    "query,expected_tool,expected_args",
    [
        ("What are my laptop specifications?", "get_system_information", {}),
        ("How much battery do I have left?", "get_live_system_state", {}),
        ("Which apps are using the most RAM right now?", "get_top_memory_processes", {"limit": 10}),
    ],
)
def test_live_hardware_battery_ram_queries_call_windows_tools_offline(query, expected_tool, expected_args):
    executor = MagicMock()
    executor.take_pending.return_value = None
    executor.get_turn_records.return_value = []
    executor.execute.return_value = '{"success": true}'
    brain, statuses = _make_brain_with_real_router(executor, offline=True)
    brain.memory.conversation.load.return_value = [
        {"user": "old", "assistant": "total storage **229.3 GB** battery **27%**", "session_id": "s1"}
    ]
    brain.ai.generate_with_tools = MagicMock(side_effect=AssertionError("LLM fallback must not answer live hardware query"))

    brain.think(query)

    executor.execute.assert_called_once_with(expected_tool, expected_args)
    assert all("Internet required" not in s for s in statuses)


def test_delete_natural_language_desktop_folder_parses_clean_target_with_confirmation():
    assert _extract_delete_target("Delete the EchoTest folder on my Desktop.") == "Desktop\\EchoTest"
    assert _extract_delete_target("Delete folder EchoTest on Desktop") == "Desktop\\EchoTest"
    assert _extract_delete_target("Delete EchoTest in Downloads") == "Downloads\\EchoTest"
    assert _extract_delete_target("Delete EchoTest") == "Desktop\\EchoTest"
    assert _extract_delete_target("Delete C:\\Users\\vijay\\Desktop\\EchoTest") == "C:\\Users\\vijay\\Desktop\\EchoTest"
    assert _extract_delete_target("Delete it") is None

    executor = MagicMock()
    executor.take_pending.return_value = {"tool": "delete_folder", "args": {"path": "Desktop\\EchoTest"}}
    executor.get_turn_records.return_value = []
    executor.execute.return_value = "Confirmation required: delete Desktop\\EchoTest. Nothing has been deleted yet."
    brain, _ = _make_brain_with_real_router(executor, offline=True)

    reply = brain.think("Delete the EchoTest folder on my Desktop.")

    executor.execute.assert_called_once_with("delete_folder", {"path": "Desktop\\EchoTest"})
    assert "Desktop\\EchoTest" in reply
    assert brain._pending_action == {"tool": "delete_folder", "args": {"path": "Desktop\\EchoTest"}}


def test_local_current_and_live_queries_do_not_require_internet():
    assert not requires_internet("What is my current battery level?")
    assert not requires_internet("Which apps are currently using the most RAM?")
    assert not requires_internet("Show live CPU usage")
    assert requires_internet("Search Google for the latest news")


def test_message_bubble_and_chat_window_render_markdown_bold_without_raw_asterisks(qapp):
    bubble = MessageBubble("Your laptop has **229.3 GB** and **27%** battery.")
    assert bubble.text_label.textFormat() == Qt.RichText
    assert "**" not in bubble.text_label.text()
    assert "<b>229.3 GB</b>" in bubble.text_label.text()
    assert "<b>27%</b>" in bubble.text_label.text()

    plain = MessageBubble("Plain response without markdown")
    assert plain.text_label.textFormat() == Qt.PlainText
    assert plain.text_label.text() == "Plain response without markdown"

    chat = ChatWindow()
    gen = chat._conversation_gen
    chat.receive_chunk("Storage: **229", gen)
    chat.receive_chunk(".3 GB**", gen)
    chat.receive_response("Storage: **229.3 GB** free.", gen)
    rendered = chat._last_assistant_bubble.text_label.text()
    assert "<b>229.3 GB</b>" in rendered
    assert "**" not in rendered
    chat.close()


@pytest.mark.parametrize(
    "query",
    [
        "Remember that my favorite programming language is java",
        "What is my favorite programming language?",
    ],
)
def test_programming_language_memory_never_triggers_ram_process_tool(query):
    executor = MagicMock()
    executor.take_pending.return_value = None
    executor.get_turn_records.return_value = []
    brain, _ = _make_brain_with_real_router(executor, offline=True)
    brain.ai.generate_with_tools = MagicMock(return_value=("Got it — Java.", []))

    brain.think(query)

    executor.execute.assert_not_called()
    brain.ai.generate_with_tools.assert_called_once()


def test_focused_battery_query_returns_only_battery_line():
    full_state = (
        "CPU Usage: 8.7%\n"
        "RAM Usage: 93.7% (0.99 GB available)\n"
        "Storage (C:) Free: 23.92 GB (89.6% used)\n"
        "Battery: 69% (Not Charging, 229 minutes remaining)"
    )
    executor = MagicMock()
    executor.take_pending.return_value = None
    executor.get_turn_records.return_value = []
    executor.execute.return_value = full_state
    brain, statuses = _make_brain_with_real_router(executor, offline=True)

    reply = brain.think("How much battery do I have left?")

    executor.execute.assert_called_once_with("get_live_system_state", {})
    assert reply == "Battery: 69% (Not Charging, 229 minutes remaining)"
    assert "CPU Usage" not in reply
    assert "RAM Usage" not in reply
    assert "Storage" not in reply
    assert statuses == ["Offline • Local • Tools"]


def test_offline_deterministic_and_background_state_extraction_never_emit_internet_required(qapp):
    from interfaces.qt_app import BrainBridge

    class ChatStub:
        _conversation_gen = 5

        def __init__(self):
            self.statuses = []

        def set_status(self, text):
            self.statuses.append(text)

        def receive_response(self, text, gen):
            pass

    chat = ChatStub()
    bridge = BrainBridge(chat)

    executor = MagicMock()
    executor.take_pending.return_value = None
    executor.get_turn_records.return_value = []
    executor.execute.return_value = "Battery: 69% (Not Charging, 229 minutes remaining)"
    brain, _ = _make_brain_with_real_router(executor, offline=True)
    brain.ai.on_status = bridge.publish_status

    # Foreground deterministic math / battery / specs emit retained local status
    bridge.set_request_generation(5)
    for query in (
        "What is 485 * 37?",
        "How much battery do I have left?",
        "What are my laptop specifications?",
    ):
        reply = brain.think(query)
        assert reply
    bridge.clear_request_generation()

    # Background ConversationState extraction prompt containing "current" must NOT
    # require internet or emit "Offline • Internet required" onto the UI bridge.
    bg_prompt = (
        'Extract the current conversation state based on these new exchanges.\n'
        'New Exchanges:\nUser: What is 485 * 37?\nEcho: 17945\n'
        'Rules:\n1. Update "current_topic" right now.'
    )
    assert not requires_internet(bg_prompt)
    mock_local = MagicMock()
    mock_local.is_offline = False
    mock_local.generate.return_value = '{"current_topic": "math"}'
    brain.ai.providers = {"local_qwen": mock_local}
    brain.ai.health = MagicMock()
    brain.ai.health.get_health.return_value = MagicMock(
        is_available=lambda: True,
        state=MagicMock(name="HEALTHY"),
        cooldown_until=0.0,
        stats={},
    )
    brain.ai.generate("fast_response", bg_prompt)

    qapp.processEvents()
    assert chat.statuses
    assert all("Internet required" not in s for s in chat.statuses)
    assert all(s == "Offline • Local • Tools" for s in chat.statuses)


def test_local_llm_reuses_healthy_server_without_duplicate_spawn_and_stops_on_brain_shutdown():
    import json
    from unittest.mock import patch
    from brain.ai.local_llm import LocalInferenceManager, LocalLLMProvider

    LocalInferenceManager._instance = None
    try:
        provider = LocalLLMProvider()
        health_ok = MagicMock(status=200)
        health_ok.__enter__.return_value = health_ok
        health_ok.__exit__.return_value = None

        with patch("subprocess.Popen") as mock_popen, \
             patch("os.path.exists", return_value=True), \
             patch("urllib.request.urlopen", return_value=health_ok):
            assert provider.manager.is_ready() is True
            provider.manager.start()
            mock_popen.assert_not_called()

        # Verify Brain.shutdown stops a spawned llama-server process cleanly
        mock_proc = MagicMock()
        mock_proc.poll.return_value = None
        provider.manager._process = mock_proc

        brain = Brain.__new__(Brain)
        brain.running = True
        brain.ai = MagicMock()
        brain.ai.local_qwen = provider
        brain.chrome_ipc = MagicMock()
        brain.self_model = MagicMock()

        brain.shutdown()

        mock_proc.terminate.assert_called_once()
        mock_proc.wait.assert_called_once()
        assert provider.manager._process is None
    finally:
        LocalInferenceManager._instance = None


def test_local_llm_sse_streaming_and_chat_window_incremental_updates(qapp):
    import io
    import json
    from unittest.mock import patch
    from brain.ai.local_llm import LocalInferenceManager, LocalLLMProvider

    LocalInferenceManager._instance = None
    try:
        provider = LocalLLMProvider()
        provider.manager.is_ready = lambda: True

        sse_lines = [
            b'data: {"choices": [{"delta": {"content": "<thi"}}]}\n',
            b'data: {"choices": [{"delta": {"content": "nk>secret</think>Your "}}]}\n',
            b'data: {"choices": [{"delta": {"content": "favorite "}}]}\n',
            b'data: {"choices": [{"delta": {"content": "language "}}]}\n',
            b'data: {"choices": [{"delta": {"content": "is Java."}}]}\n',
            b"data: [DONE]\n",
        ]

        class _FakeSSEResponse:
            def __init__(self, lines):
                self._lines = list(lines)

            def readline(self):
                return self._lines.pop(0) if self._lines else b""

            def __enter__(self):
                return self

            def __exit__(self, exc_type, exc, tb):
                return False

        received = []
        with patch("urllib.request.urlopen", return_value=_FakeSSEResponse(sse_lines)):
            chunks = list(provider.generate_stream("What is my favorite language?", on_chunk=received.append))

        assert received == ["Your ", "favorite ", "language ", "is Java."]
        assert chunks == received
        assert "<think>" not in "".join(received)
        assert "secret" not in "".join(received)

        # Verify ChatWindow renders chunks live as tokens arrive
        chat = ChatWindow()
        gen = chat._conversation_gen
        chat.receive_chunk("Your ", gen)
        assert chat._last_assistant_bubble.text_label.text() == "Your "
        chat.receive_chunk("favorite language is Java.", gen)
        assert chat._last_assistant_bubble.text_label.text() == "Your favorite language is Java."
        chat.receive_response("Your favorite language is Java.", gen)
        assert chat._last_assistant_bubble.text_label.text() == "Your favorite language is Java."
        chat.close()
    finally:
        LocalInferenceManager._instance = None


def test_ollama_stream_filters_think_tags(monkeypatch):
    from types import SimpleNamespace
    from brain.ai import ollama as ollama_module
    from brain.ai.ollama import OllamaModel

    class FakeStreamClient:
        def __init__(self, timeout, host=None):
            pass

        def list(self):
            return {"models": [{"name": "qwen3:4b", "model": "qwen3:4b"}]}

        def chat(self, **kwargs):
            return iter([
                {"message": {"content": "<think>internal reasoning</think>Hello"}},
                {"message": {"content": " world!"}},
            ])

    monkeypatch.setattr(ollama_module, "ollama", SimpleNamespace(Client=FakeStreamClient))
    model = OllamaModel()
    seen = []
    out = list(model.generate_stream("Hi", on_chunk=seen.append))
    assert out == ["Hello", " world!"]
    assert seen == ["Hello", " world!"]


def test_offline_keeps_warm_local_qwen_primary_over_phi4_mini():
    from brain.ai.health import HealthState

    router = AIRouter.__new__(AIRouter)
    router.tool_executor = MagicMock()
    router.override_provider = None
    router.force_local_mode = True
    router.online_provider_available = False
    router.last_used_provider = "local_qwen"
    router.health = MagicMock()
    router.health.get_health.return_value = MagicMock(is_available=lambda: True, state=HealthState.HEALTHY, stats={})

    local_qwen = MagicMock()
    local_qwen.is_healthy.return_value = True
    local_qwen.CAPABILITIES = {"chat": True, "tools": True, "offline": True}

    phi = MagicMock()
    phi.is_offline = False
    phi.model = "phi4-mini:latest"
    phi.CAPABILITIES = {"chat": True, "tools": False, "offline": True}

    strong_ollama = MagicMock()
    strong_ollama.is_offline = False
    strong_ollama.model = "qwen3:4b"
    strong_ollama.CAPABILITIES = {"chat": True, "tools": True, "offline": True}

    router.local_qwen = local_qwen
    router.phi4_mini = phi
    router.ollama = strong_ollama
    router.providers = {
        "local_qwen": local_qwen,
        "phi4_mini": phi,
        "ollama": strong_ollama,
    }

    assert router._classify("", "What is my favorite programming language?", has_tools=False) == "SIMPLE_CHAT"
    for cls in ("SIMPLE_CHAT", "FAST_RESPONSE", "LOCAL_FACT"):
        chain = router._get_provider_chain(cls, requires_tools=False)
        assert chain[0][0] == "local_qwen"


@pytest.mark.parametrize(
    "query,expected_tool,payload,expected_text",
    [
        (
            "bluethooth is on or not?",
            "get_bluetooth_status",
            '{"success": true, "operation": "get_bluetooth_status", "state": "Off", "enabled": false, "connected_devices": []}',
            "Bluetooth is OFF.",
        ),
        (
            "is my bluetooth on?",
            "get_bluetooth_status",
            '{"success": true, "operation": "get_bluetooth_status", "state": "On", "enabled": true, "connected_devices": ["AirPods"]}',
            "Bluetooth is ON (connected: AirPods).",
        ),
        (
            "is my wifi on?",
            "get_wifi_info",
            '{"success": true, "operation": "get_wifi_info", "radio_enabled": true, "ssid": "HomeWiFi", "state": "connected", "signal": "95%", "adapters": [{"adapter": "Wi-Fi", "connected": true}]}',
            "Wi-Fi is ON — connected to HomeWiFi (95%).",
        ),
        (
            "what is my volum?",
            "get_audio_status",
            '{"success": true, "operation": "get_audio_status", "volume_percent": 66, "muted": false}',
            "Volume: 66% (Unmuted)",
        ),
        (
            "check screen brighness",
            "get_brightness_status",
            '{"success": true, "operation": "get_brightness_status", "brightness_percent": 22}',
            "Screen brightness: 22%",
        ),
        (
            "show my drives",
            "get_storage_overview",
            '{"success": true, "operation": "get_storage_overview", "drives": [{"drive": "C:", "total_bytes": 107374182400, "used_bytes": 53687091200, "free_bytes": 53687091200, "usage_percent": 50.0}]}',
            "Storage: C: 50.0 GB free / 100.0 GB total (50.0% used)",
        ),
    ],
)
def test_laptop_settings_and_status_queries_route_through_toolexecutor(query, expected_tool, payload, expected_text):
    executor = MagicMock()
    executor.take_pending.return_value = None
    executor.get_turn_records.return_value = []
    executor.execute.return_value = payload
    brain, statuses = _make_brain_with_real_router(executor, offline=True)

    reply = brain.think(query)

    executor.execute.assert_called_once_with(expected_tool, {})
    assert reply == expected_text
    assert statuses == ["Offline • Local • Tools"]


def test_chat_window_streaming_grows_monotonically_without_horizontal_jitter(qapp):
    chat = ChatWindow()
    chat.show()
    qapp.processEvents()
    initial_x = chat.x()
    gen = chat._conversation_gen

    heights = []
    tokens = [
        "Your favorite programming language is Java. ",
        "It runs on the Java Virtual Machine and compiles to bytecode ",
        "that executes cleanly across Windows, Linux, and macOS platforms ",
        "with strong memory safety and rich standard libraries.",
    ]
    for tok in tokens:
        chat.receive_chunk(tok, gen)
        chat._flush_stream_reflow()
        qapp.processEvents()
        assert chat.x() == initial_x
        heights.append(chat.height())

    # Height must never shrink/bounce mid-stream
    assert all(heights[i] <= heights[i + 1] for i in range(len(heights) - 1))
    assert not hasattr(chat, "anim") or chat.anim.state() == chat.anim.State.Stopped

    chat.receive_response("".join(tokens), gen)
    qapp.processEvents()
    assert chat.x() == initial_x
    chat.close()


def test_fast_conversation_prompt_is_lean_and_local_llm_uses_arm64_flags():
    import os
    from unittest.mock import patch
    from brain.ai.local_llm import LocalInferenceManager, LocalLLMProvider

    brain = Brain.__new__(Brain)
    brain.ai = MagicMock()
    brain.ai.generate_with_tools.return_value = ("Your favorite programming language is Java.", [])
    brain.memory = MagicMock()
    brain.memory.profile.preferences.return_value = [
        {"key": "favorite_programming_language", "value": "Java", "source": "explicit"}
    ]
    brain.memory.conversation.load.return_value = [
        {"user": f"msg {i} " + ("x" * 200), "assistant": f"reply {i} " + ("y" * 200), "session_id": "s1", "intent": "CASUAL_CONVERSATION"}
        for i in range(8)
    ]
    brain.memory.knowledge.search_conversations.return_value = []
    brain.conversation_state = MagicMock()
    brain.orchestrator = None
    brain.personality = PersonalityEngine(brain.memory)

    brain._think_fast_conversation("What is my favorite programming language?")
    prompt = brain.ai.generate_with_tools.call_args.args[0]
    assert "msg 0" not in prompt
    assert "msg 4" in prompt and "msg 7" in prompt
    assert "x" * 170 not in prompt
    assert "y" * 210 not in prompt
    assert len(prompt) < 3500

    LocalInferenceManager._instance = None
    try:
        provider = LocalLLMProvider()
        mock_proc = MagicMock()
        mock_proc.poll.return_value = None
        health_ok = MagicMock(status=200)
        health_ok.__enter__.return_value = health_ok
        health_ok.__exit__.return_value = None
        with patch("subprocess.Popen", return_value=mock_proc) as mock_popen, \
             patch("os.path.exists", return_value=True), \
             patch("urllib.request.urlopen", side_effect=[ConnectionRefusedError(), health_ok]):
            provider.manager.start()
        cmd = mock_popen.call_args.args[0]
        assert "--threads" in cmd
        threads_val = int(cmd[cmd.index("--threads") + 1])
        assert 2 <= threads_val <= min(8, os.cpu_count() or 8)
        assert "-c" in cmd
        assert int(cmd[cmd.index("-c") + 1]) <= 2048
    finally:
        LocalInferenceManager._instance = None


def test_clean_conversational_reply_strips_generic_followups_and_keeps_real_questions():
    from brain.brain import clean_conversational_reply

    assert (
        clean_conversational_reply("Your favorite programming language is Java, as mentioned earlier. How have you been using it lately? 😊")
        == "Your favorite programming language is Java, as mentioned earlier."
    )
    assert (
        clean_conversational_reply("Your laptop has 16 GB of RAM. Is there anything else I can help you with? 😊")
        == "Your laptop has 16 GB of RAM."
    )
    assert (
        clean_conversational_reply("Confirmation required: delete Desktop\\EchoTest. Nothing has been deleted yet.")
        == "Confirmation required: delete Desktop\\EchoTest. Nothing has been deleted yet."
    )
    assert clean_conversational_reply("Which file should I delete?") == "Which file should I delete?"


def test_preference_persistence_survives_unrelated_turns_and_shared_memory_recall(tmp_path, monkeypatch):
    from brain.cognition.profile_extractor import ProfileExtractor
    from brain.memory.conversation_memory import ConversationMemory
    from brain.memory.profile_memory import ProfileMemory

    extractor = ProfileExtractor()
    assert extractor.extract("Remember that my favorite programming language is java") == (
        "USER_PERSISTENT",
        "favorite_programming_language",
        "java",
    )
    assert extractor.extract("Remember that my laptop brand is Lenovo") == (
        "USER_PERSISTENT",
        "laptop_brand",
        "Lenovo",
    )

    monkeypatch.setattr("brain.memory.profile_memory.PROFILE_FILE", str(tmp_path / "profile.json"))
    profile_mem = ProfileMemory()
    profile_mem.remember("name", "vijay")
    conv_mem = ConversationMemory(file_path=str(tmp_path / "conversations.json"), archive=False)

    brain = Brain.__new__(Brain)
    brain.ai = MagicMock()
    brain.ai.generate_with_tools.return_value = ("Got it, I'll remember Java.", [])
    brain.ai.online_provider_available = False
    brain.ai.force_local_mode = True
    brain.memory = MagicMock()
    brain.memory.profile = profile_mem
    brain.memory.conversation = conv_mem
    brain.memory.knowledge.search_conversations.return_value = []
    brain.memory.profile_data.return_value = profile_mem.load()
    brain.memory.events.recent.return_value = []
    brain.memory.events.search.return_value = []
    brain.memory.attention.get.return_value = ""
    brain.memory.goal.get.return_value = ""
    brain.conversation_state = MagicMock()
    brain.summarizer = MagicMock()
    brain.orchestrator = None
    brain.personality = PersonalityEngine(brain.memory)

    # Save preference during offline fast conversation
    brain._think_fast_conversation("Remember that my favorite programming language is java")
    saved_prefs = {item["key"]: item["value"] for item in profile_mem.preferences()}
    assert saved_prefs["favorite_programming_language"] == "java"

    # Push 10 unrelated turns so the original turn falls outside the -4 recent window
    for idx in range(10):
        conv_mem.save(f"Unrelated topic {idx}", f"Unrelated answer {idx}", intent="CASUAL_CONVERSATION")

    # Simulate switching to online mode while reading the exact same ProfileMemory/ConversationMemory
    brain.ai.online_provider_available = True
    brain.ai.force_local_mode = False
    brain.ai.generate_with_tools.return_value = ("Your favorite programming language is Java.", [])

    reply = brain._think_fast_conversation("What is my favorite programming language?")
    assert "Java" in reply

    recall_prompt = brain.ai.generate_with_tools.call_args.args[0]
    assert "favorite_programming_language: java" in recall_prompt
    assert "- name: vijay" in recall_prompt
    assert "Unrelated topic 0" not in recall_prompt
    assert "never claim they were a hallucination" in recall_prompt.lower()
    assert "honestly state that you don't recall" in recall_prompt.lower()


def test_online_providers_generate_stream_emits_chunks_and_filters_think_tags():
    import io
    import json
    from types import SimpleNamespace
    from unittest.mock import patch

    from brain.ai.gemini import GeminiModel
    from brain.ai.grok import GrokModel
    from brain.ai.groq import GroqModel
    from brain.ai.nvidia import NvidiaModel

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

    # 1. Gemini stream
    gemini = GeminiModel.__new__(GeminiModel)
    gemini.model = "gemini-test"
    gemini.client = MagicMock()
    gemini.client.models.generate_content_stream.return_value = [
        SimpleNamespace(text="Hello "),
        SimpleNamespace(text="<think>hidden</think>from "),
        SimpleNamespace(text="Gemini!"),
    ]
    gem_chunks = []
    gem_result = "".join(gemini.generate_stream("hi", on_chunk=gem_chunks.append))
    assert gem_chunks == ["Hello ", "from ", "Gemini!"]
    assert gem_result == "Hello from Gemini!"

    # 2. Groq stream
    groq = GroqModel.__new__(GroqModel)
    groq.model = "llama-test"
    groq.client = MagicMock()
    groq.client.chat.completions.create.return_value = [
        SimpleNamespace(choices=[SimpleNamespace(delta=SimpleNamespace(content="<think>secret"))]),
        SimpleNamespace(choices=[SimpleNamespace(delta=SimpleNamespace(content="</think>Fast "))]),
        SimpleNamespace(choices=[SimpleNamespace(delta=SimpleNamespace(content="Groq"))]),
    ]
    groq_chunks = []
    groq_result = "".join(groq.generate_stream("hi", on_chunk=groq_chunks.append))
    assert groq_chunks == ["Fast ", "Groq"]
    assert groq_result == "Fast Groq"

    # 3. Grok & NVIDIA OpenAI-compatible SSE streaming
    sse_lines = [
        f"data: {json.dumps({'choices': [{'delta': {'content': '<think>plan</think>Hi '}}]})}\n".encode("utf-8"),
        f"data: {json.dumps({'choices': [{'delta': {'content': 'there'}}]})}\n".encode("utf-8"),
        b"data: [DONE]\n",
    ]
    for cls, key in ((GrokModel, "xai-test"), (NvidiaModel, "nvapi-test")):
        provider = cls.__new__(cls)
        provider.model = "test-model"
        provider.api_key = key
        provider.url = "https://example.invalid/v1/chat/completions"
        chunks = []
        with patch("urllib.request.urlopen", return_value=FakeHttpResponse(sse_lines)):
            res = "".join(provider.generate_stream("hi", on_chunk=chunks.append, timeout=5.0))
        assert chunks == ["Hi ", "there"]
        assert res == "Hi there"


def test_online_routing_prefers_ready_cloud_streams_and_falls_back_local():
    from brain.ai.router import HealthState, ProviderHealthManager

    router = AIRouter.__new__(AIRouter)
    router.providers = {}
    router.health = ProviderHealthManager()
    router.override_provider = None
    router.force_local_mode = False
    router.online_provider_available = True
    router.last_used_provider = "local_qwen"
    router.last_used_status = ""
    router.consecutive_failures = 0
    router._fallback_idx = 0
    router.on_status = None
    router.tool_executor = MagicMock()
    router.ollama = MagicMock(is_offline=False, model="qwen3:4b", CAPABILITIES={"chat": True, "tools": True, "offline": True})
    router.phi4_mini = MagicMock(is_offline=False, model="phi4-mini", CAPABILITIES={"chat": True, "tools": False, "offline": True})

    groq = MagicMock(client=object(), model="llama-3.3-70b", CAPABILITIES={"chat": True, "tools": True, "offline": False})

    def _groq_stream(_prompt, on_chunk=None, timeout=None):
        for piece in ("Online ", "Groq ", "stream"):
            if on_chunk:
                on_chunk(piece)
            yield piece

    groq.generate_stream.side_effect = _groq_stream
    gemini = MagicMock(client=object(), model="gemini-2.5", CAPABILITIES={"chat": True, "tools": True, "offline": False})
    del gemini.generate_stream
    unconfigured_grok = MagicMock(api_key="", CAPABILITIES={"chat": True, "tools": True, "offline": False})
    del unconfigured_grok.client
    local_qwen = MagicMock(is_offline=False, model="qwen-local", CAPABILITIES={"chat": True, "tools": True, "offline": True})
    del local_qwen.generate_stream
    local_qwen.is_healthy.return_value = True
    local_qwen.generate.return_value = "Local Qwen fallback"

    router.providers = {
        "groq": groq,
        "grok": unconfigured_grok,
        "gemini": gemini,
        "local_qwen": local_qwen,
        "ollama": router.ollama,
        "phi4_mini": router.phi4_mini,
    }
    for name, prov in router.providers.items():
        router.health.register_provider(name, prov.CAPABILITIES)

    # Online mode prefers ready cloud providers over local even for FAST_RESPONSE, LOCAL_FACT, REASONING, CODING
    for classification in ("FAST_RESPONSE", "SIMPLE_CHAT", "LOCAL_FACT", "REASONING", "CODING"):
        chain_names = [n for n, _ in router._get_provider_chain(classification, requires_tools=False)]
        assert chain_names[0] == "groq", f"{classification} chose {chain_names}"
        assert "grok" not in chain_names  # unconfigured cloud provider skipped
        assert "local_qwen" in chain_names  # local fallback still in chain

    # Streaming via AIRouter.generate uses online provider stream incrementally
    streamed = []
    out = router.generate("chat", "Explain dependency injection", on_chunk=streamed.append)
    assert out == "Online Groq stream"
    assert streamed == ["Online ", "Groq ", "stream"]

    # Cloud failure falls back to local_qwen cleanly
    groq.generate.side_effect = RuntimeError("timeout")
    gemini.generate.side_effect = RuntimeError("timeout")
    fallback_out = router.generate("chat", "Explain dependency injection")
    assert fallback_out == "Local Qwen fallback"

    # Private attachments remain strictly local-only even online
    att_chain = [n for n, _ in router._get_provider_chain("REASONING", requires_tools=False, local_only=True)]
    assert all(n in ("local_qwen", "ollama", "phi4_mini") for n in att_chain)


@pytest.mark.parametrize(
    "phrase",
    [
        "echo restart",
        "restart echo",
        "Echo, restart!",
        "please echo restart now",
        "please restart echo",
        "restart yourself",
        "reboot echo",
        "echo reboot",
        "reload echo",
        "echo reload",
        "restart the app",
    ],
)
def test_self_restart_command_triggers_deterministically_in_either_word_order(phrase):
    from unittest.mock import patch

    mock_executor = MagicMock()
    router = AIRouter.__new__(AIRouter)
    router.tool_executor = mock_executor
    router.providers = {}
    router.ollama = MagicMock(is_offline=True, model="")
    router.phi4_mini = None
    router.override_provider = None
    router.force_local_mode = True
    router.online_provider_available = False
    router.memory = None
    router.orchestrator = None

    with patch("threading.Thread") as mock_thread:
        result = router._deterministic_route(phrase)

    assert result == ("Got it! I'll restart now. See you in a moment.", ["restart_echo"])
    mock_thread.assert_called_once()
    assert mock_thread.call_args.kwargs.get("name") == "EchoRestart"


@pytest.mark.parametrize(
    "phrase",
    [
        "restart my computer",
        "restart my laptop",
        "restart wifi",
        "how does echo restart work",
        "explain how echo restart works",
    ],
)
def test_non_self_restart_phrases_do_not_trigger_echo_restart(phrase):
    from unittest.mock import patch

    mock_executor = MagicMock()
    router = AIRouter.__new__(AIRouter)
    router.tool_executor = mock_executor
    router.providers = {}
    router.ollama = MagicMock(is_offline=True, model="")
    router.phi4_mini = None
    router.override_provider = None
    router.force_local_mode = True
    router.online_provider_available = False
    router.memory = None
    router.orchestrator = None

    with patch("threading.Thread") as mock_thread:
        result = router._deterministic_route(phrase)

    assert result is None or (isinstance(result, tuple) and result[1] != ["restart_echo"])
    mock_thread.assert_not_called()


@pytest.mark.parametrize(
    "prompt",
    [
        "Explain how Bluetooth works in 3 short sentences",
        "Explain how Wi-Fi works",
        "How does RAM work?",
        "What is a battery?",
        "Difference between RAM and storage",
    ],
)
def test_conceptual_explanation_questions_never_trigger_hardware_tools(prompt):
    mock_executor = MagicMock()
    brain, _ = _make_brain_with_real_router(mock_executor, offline=True)
    router = brain.ai
    assert router._deterministic_route(prompt) is None
    mock_executor.execute.assert_not_called()

    # Live device checks still route through ToolExecutor cleanly
    mock_executor.execute.return_value = '{"success": true, "operation": "get_bluetooth_status", "state": "Off", "enabled": false, "connected_devices": []}'
    reply, tools = router._deterministic_route("bluethooth is on or not?")
    assert reply == "Bluetooth is OFF."
    assert tools == ["get_bluetooth_status"]

    mock_executor.execute.return_value = '{"success": true, "operation": "get_wifi_info", "radio_enabled": true, "ssid": "HomeWiFi", "state": "connected", "signal": "95%", "adapters": [{"adapter": "Wi-Fi", "connected": true}]}'
    reply, tools = router._deterministic_route("is my wifi on?")
    assert "HomeWiFi" in reply
    assert tools == ["get_wifi_info"]


def test_creator_identity_question_skips_stale_name_history_and_cache(tmp_path, monkeypatch):
    from brain.memory.conversation_memory import ConversationMemory
    from brain.memory.profile_memory import ProfileMemory

    assert Brain._is_identity_question("who created you")
    assert Brain._is_identity_question("who made you?")
    assert Brain._is_identity_question("Hey Echo, who is your creator?")

    monkeypatch.setattr("brain.memory.profile_memory.PROFILE_FILE", str(tmp_path / "profile.json"))
    monkeypatch.setattr("brain.memory.semantic_cache.DATABASE_DIR", str(tmp_path))

    profile_mem = ProfileMemory()
    profile_mem.remember("name", "vijay")
    conv_mem = ConversationMemory(file_path=str(tmp_path / "conversations.json"), archive=False)
    conv_mem.save("whats my name", "Hey Vijay.", intent="CASUAL_CONVERSATION")

    brain = Brain.__new__(Brain)
    brain.ai = MagicMock()
    brain.ai.generate_with_tools.return_value = ("I was created by Vijay as his personal AI desktop companion.", [])
    brain.memory = MagicMock()
    brain.memory.profile = profile_mem
    brain.memory.conversation = conv_mem
    brain.memory.identity.load.return_value = {"identity_name": "Echo"}
    brain.memory.knowledge.search_conversations.return_value = []
    brain.conversation_state = MagicMock()
    brain.summarizer = MagicMock()
    brain.orchestrator = None
    brain.personality = PersonalityEngine(brain.memory)

    reply = brain._think_fast_conversation("who created you")
    assert "Vijay" in reply
    prompt = brain.ai.generate_with_tools.call_args.args[0]
    assert "=== ECHO IDENTITY ===" in prompt
    assert "created by Vijay" in prompt
    assert "=== RELEVANT RECENT CHAT ===" not in prompt
    assert "Hey Vijay." not in prompt

    cache = SemanticCache()
    cache.store("whats my name", "Hey Vijay.", provider="local_qwen")
    assert cache.lookup("who created you") is None


def test_online_provider_recovery_and_groq_qwen_model_label():
    from unittest.mock import patch

    from brain.ai.router import HealthState, ProviderHealthManager

    router = AIRouter.__new__(AIRouter)
    router.providers = {}
    router.health = ProviderHealthManager()
    router.override_provider = None
    router.force_local_mode = False
    router.online_provider_available = False
    router.last_used_provider = "local_qwen"
    router.last_used_status = ""
    router.consecutive_failures = 0
    router.on_status = None
    router.tool_executor = MagicMock()
    router.ollama = MagicMock(is_offline=False, model="qwen3:4b", CAPABILITIES={"chat": True, "tools": True, "offline": True})
    router.phi4_mini = None

    groq = MagicMock(client=object(), model="qwen/qwen3.8-27b", CAPABILITIES={"chat": True, "tools": True, "offline": False})
    gemini = MagicMock(client=object(), model="gemini-2.5-flash", CAPABILITIES={"chat": True, "tools": True, "offline": False})
    nvidia = MagicMock(api_key="nv-test", model="nvidia/llama", CAPABILITIES={"chat": True, "tools": True, "offline": False})
    unconfigured_grok = MagicMock(api_key="", CAPABILITIES={"chat": True, "tools": True, "offline": False})
    del unconfigured_grok.client
    local_qwen = MagicMock(is_offline=False, model="qwen3", CAPABILITIES={"chat": True, "tools": True, "offline": True})
    local_qwen.is_healthy.return_value = True

    router.providers = {
        "groq": groq,
        "gemini": gemini,
        "nvidia": nvidia,
        "grok": unconfigured_grok,
        "local_qwen": local_qwen,
        "ollama": router.ollama,
    }
    for name, prov in router.providers.items():
        router.health.register_provider(name, prov.CAPABILITIES)

    # Cloud model names containing 'qwen' must still label as Online • <Provider>, not Local • Qwen
    assert router._used_route_label("groq", groq) == "Online • Groq"

    # Simulate prior offline connection/timeout cooldowns + an unconfigured provider + a real AUTH_ERROR
    router.health.get_health("groq").state = HealthState.UNAVAILABLE
    router.health.get_health("groq").cooldown_until = 9999999999.0
    router.health.get_health("gemini").state = HealthState.DEGRADED
    router.health.get_health("gemini").cooldown_until = 9999999999.0
    router.health.get_health("nvidia").state = HealthState.AUTH_ERROR
    router.health.get_health("grok").state = HealthState.UNAVAILABLE

    # Transition offline -> online
    with patch("brain.ai.router._has_internet", return_value=True):
        assert router._sample_network_availability() is True

    assert router.health.get_health("groq").state == HealthState.HEALTHY
    assert router.health.get_health("groq").cooldown_until == 0.0
    assert router.health.get_health("gemini").state == HealthState.HEALTHY
    # AUTH_ERROR and unconfigured providers are NOT auto-cleared
    assert router.health.get_health("nvidia").state == HealthState.AUTH_ERROR
    assert router.health.get_health("grok").state == HealthState.UNAVAILABLE

    chain = [name for name, _ in router._get_provider_chain("SIMPLE_CHAT", requires_tools=False)]
    assert chain[0] == "groq"
    assert chain[1] == "gemini"
    assert "local_qwen" in chain


def test_laptop_control_commands_route_to_setter_tools_not_getters():
    mock_executor = MagicMock()
    brain, _ = _make_brain_with_real_router(mock_executor, offline=True)
    router = brain.ai

    mock_executor.execute.return_value = '{"success": true, "operation": "set_brightness", "brightness_percent": 20, "requested_percent": 20}'
    reply, tools = router._deterministic_route("reduce the brightness to 20 percent")
    assert reply == "Screen brightness set to 20%."
    assert tools == ["set_brightness"]
    mock_executor.execute.assert_called_with("set_brightness", {"level": 20})

    mock_executor.execute.reset_mock()
    mock_executor.execute.return_value = '{"success": true, "operation": "set_volume", "volume_percent": 40, "requested_percent": 40, "muted": false}'
    reply, tools = router._deterministic_route("set volume to 40%")
    assert reply == "Volume set to 40% (Unmuted)."
    assert tools == ["set_volume"]
    mock_executor.execute.assert_called_with("set_volume", {"level": 40})

    mock_executor.execute.reset_mock()
    mock_executor.execute.return_value = '{"success": true, "operation": "set_mute", "muted": true, "requested_muted": true, "volume_percent": 40}'
    reply, tools = router._deterministic_route("mute")
    assert "muted" in reply.lower()
    assert tools == ["set_mute"]
    mock_executor.execute.assert_called_with("set_mute", {"muted": True})

    mock_executor.execute.reset_mock()
    mock_executor.execute.return_value = '{"success": true, "operation": "set_bluetooth_state", "enabled": true, "requested_enabled": true, "state": "On"}'
    reply, tools = router._deterministic_route("turn on bluetooth")
    assert reply == "Bluetooth is now ON."
    assert tools == ["set_bluetooth_state"]
    mock_executor.execute.assert_called_with("set_bluetooth_state", {"enabled": True})

    mock_executor.execute.reset_mock()
    mock_executor.execute.return_value = '{"success": true, "operation": "set_wifi_state", "enabled": false, "requested_enabled": false, "state": "Off"}'
    reply, tools = router._deterministic_route("turn off wifi")
    assert reply == "Wi-Fi is now OFF."
    assert tools == ["set_wifi_state"]
    mock_executor.execute.assert_called_with("set_wifi_state", {"enabled": False})


def test_create_folder_drive_parsing_and_protected_os_directory_blocking(tmp_path):
    from execution.files import create_folder, resolve_user_path, write_file

    assert resolve_user_path(r"d drive\sample") == r"D:\sample"
    assert resolve_user_path("D:/projects/demo") == r"D:\projects\demo"

    mock_executor = MagicMock()
    brain, _ = _make_brain_with_real_router(mock_executor, offline=True)
    router = brain.ai
    mock_executor.execute.return_value = r"Successfully created folder 'D:\sample' (verified)."

    reply, tools = router._deterministic_route("create new folder named sample in d drive")
    assert r"D:\sample" in reply
    assert tools == ["create_folder"]
    mock_executor.execute.assert_called_once_with("create_folder", {"path": r"D:\sample"})

    safe_dir = tmp_path / "sample_created"
    assert "Successfully created folder" in create_folder(str(safe_dir))
    assert safe_dir.is_dir()

    blocked_folder = create_folder(r"C:\Windows\EchoTestBlocked")
    assert "Blocked" in blocked_folder
    blocked_pf = create_folder(r"C:\Program Files\EchoTestBlocked")
    assert "Blocked" in blocked_pf
    blocked_write = write_file(r"C:\Windows\echo_blocked_test.txt", "nope", overwrite=True)
    assert "Blocked" in blocked_write


def test_echo_self_resource_query_reports_echo_usage_not_battery_or_storage():
    mock_executor = MagicMock()
    brain, _ = _make_brain_with_real_router(mock_executor, offline=True)
    router = brain.ai
    router.last_used_status = "Online • Groq"

    mock_executor.execute.return_value = (
        '{"success": true, "operation": "get_echo_self_status", "echo_pid": 1234, '
        '"echo_ram_bytes": 157286400, "echo_cpu_percent": 1.4, "echo_uptime_seconds": 42.0, '
        '"llama_running": true, "llama_pids": [5678], "llama_ram_bytes": 2147483648, '
        '"llama_cpu_percent": 0.5, "total_ram_bytes": 2304770048, '
        '"saved_preferences": 4, "saved_conversations": 12}'
    )

    reply, tools = router._deterministic_route("how much ram processor u use for certain question")
    assert tools == ["get_echo_self_status"]
    mock_executor.execute.assert_called_once_with("get_echo_self_status", {})
    assert "Echo process (PID 1234)" in reply
    assert "150.0 MB RAM" in reply
    assert "llama-server" in reply
    assert "Online • Groq" in reply
    assert "Battery:" not in reply
    assert "Storage" not in reply


def test_chat_window_idle_clear_timeout_and_reboot_reset_preserves_memory(qapp, tmp_path, monkeypatch):
    from brain.memory.conversation_memory import ConversationMemory
    from brain.memory.profile_memory import ProfileMemory

    monkeypatch.setattr("brain.memory.profile_memory.PROFILE_FILE", str(tmp_path / "profile.json"))
    profile_mem = ProfileMemory()
    profile_mem.remember("name", "vijay")
    conv_mem = ConversationMemory(file_path=str(tmp_path / "conversations.json"), archive=False)
    conv_mem.save("whats my name", "Hey Vijay.", intent="CASUAL_CONVERSATION")

    fake_brain = MagicMock()
    fake_brain.memory.conversation = conv_mem
    fake_brain.memory.profile = profile_mem
    ui_state_path = str(tmp_path / "ui_state.json")

    win = ChatWindow(fake_brain, ui_state_file=ui_state_path)
    try:
        t0 = 1_700_000_000.0
        boot0 = 1_699_990_000.0
        win._ensure_latest_exchange_loaded()
        assert win.messages_layout.count() == 2
        win.record_interaction(now=t0, boot_time=boot0)

        # Reopen 10 minutes later in same Windows session -> keeps visible bubbles
        assert win.apply_idle_reset_if_expired(now=t0 + 10 * 60, boot_time=boot0) is False
        assert win.messages_layout.count() == 2

        # Reopen after 31 minutes -> clears visible bubbles while preserving all DB memory
        assert win.apply_idle_reset_if_expired(now=t0 + 31 * 60, boot_time=boot0) is True
        assert win.messages_layout.count() == 0
        assert profile_mem.load()["name"] == "vijay"
        assert len(conv_mem.load()) == 1

        # New interaction in session -> OS reboot detected clears visible bubbles
        win.append_message("Hello again", is_user=True)
        win.record_interaction(now=t0 + 32 * 60, boot_time=boot0)
        assert win.messages_layout.count() >= 1
        assert win.apply_idle_reset_if_expired(now=t0 + 35 * 60, boot_time=boot0 + 180.0) is True
        assert win.messages_layout.count() == 0
    finally:
        win.close()







