from unittest.mock import MagicMock, patch

import pytest

from brain.ai.health import HealthState
from brain.ai.router import AIRouter, requires_internet


def _router_with_local_models():
    # Keep these router tests deterministic and prevent its background
    # connectivity monitor from making any external network probes.
    with patch.object(AIRouter, "_network_monitor_loop", lambda self: None), patch.object(
        AIRouter, "_recovery_loop", lambda self: None
    ), patch("brain.ai.router.LocalLLMProvider") as mock_local_qwen:
        mock_local_qwen.return_value.is_healthy.return_value = False
        mock_local_qwen.return_value.CAPABILITIES = {"chat": True, "tools": True, "offline": True}
        router = AIRouter(MagicMock())
    router.providers.pop("local_qwen", None)
    for cloud_name in ("groq", "grok", "gemini", "nvidia"):
        router.providers.pop(cloud_name, None)

    phi = MagicMock()
    phi.model = "phi4-mini:latest"
    phi.is_offline = False
    phi.CAPABILITIES = {"chat": True, "tools": False, "offline": True}
    phi.generate.return_value = "Phi response"
    router.phi4_mini = phi
    router.providers["phi4_mini"] = phi
    router.health.register_provider("phi4_mini", phi.CAPABILITIES)
    router.health.get_health("phi4_mini").state = HealthState.HEALTHY

    strong = MagicMock()
    strong.model = "qwen3:8b"
    strong.is_offline = False
    strong.CAPABILITIES = {"chat": True, "tools": True, "offline": True}
    strong.generate.return_value = "Strong response"
    router.ollama = strong
    router.providers["ollama"] = strong
    router.health.register_provider("ollama", strong.CAPABILITIES)
    router.health.get_health("ollama").state = HealthState.HEALTHY
    router.force_local_mode = True
    return router, phi, strong


def test_fast_route_uses_phi_then_one_strong_fallback():
    router, phi, strong = _router_with_local_models()
    with patch("brain.ai.router._has_internet") as internet_check:
        chain = router._get_provider_chain("FAST_RESPONSE", requires_tools=False)
    internet_check.assert_not_called()

    assert [name for name, _ in chain] == ["phi4_mini", "ollama"]

    phi.generate.side_effect = TimeoutError("inference timeout")
    with patch("brain.ai.router._has_internet", return_value=False):
        response = router.generate("chat", "Hello Echo")

    assert response == "Strong response"
    phi.generate.assert_called_once()
    strong.generate.assert_called_once()


def test_online_greeting_still_selects_phi_first():
    router, phi, strong = _router_with_local_models()
    router.force_local_mode = False
    router.online_provider_available = True
    statuses = []
    router.on_status = statuses.append

    response = router.generate("chat", "hello echo")

    assert response == "Phi response"
    assert router.last_used_provider == "phi4_mini"
    assert statuses == ["Local • Phi-4-mini"]
    phi.generate.assert_called_once()
    strong.generate.assert_not_called()


def test_qwen_success_reports_qwen_as_used_route():
    router, phi, qwen = _router_with_local_models()
    router.online_provider_available = True
    qwen.generate.return_value = "Qwen response"
    statuses = []
    router.on_status = statuses.append

    response = router.generate("chat", "Explain DNS in detail")

    assert response == "Qwen response"
    assert statuses == ["Local • Qwen"]
    assert router.last_used_provider == "ollama"
    phi.generate.assert_not_called()


def test_phi_failure_reports_only_successful_qwen_fallback():
    router, phi, qwen = _router_with_local_models()
    router.online_provider_available = True
    phi.generate.side_effect = RuntimeError("model load failed")
    statuses = []
    router.on_status = statuses.append

    response = router.generate("chat", "hello echo")

    assert response == "Strong response"
    assert statuses == ["Local • Qwen"]
    assert router.last_used_provider == "ollama"


def test_json_parse_failure_falls_back_once_to_stronger_model():
    router, phi, strong = _router_with_local_models()
    phi.generate.return_value = "not json"
    strong.generate.return_value = '{"name":"Ada","age":32}'

    with patch("brain.ai.router._has_internet", return_value=False):
        response = router.generate("chat", "Return JSON with name and age")

    assert response == '{"name":"Ada","age":32}'
    phi.generate.assert_called_once()
    strong.generate.assert_called_once()


def test_strong_classification_does_not_route_to_phi():
    router, _, _ = _router_with_local_models()
    with patch("brain.ai.router._has_internet", return_value=False):
        names = [name for name, _ in router._get_provider_chain("REASONING", requires_tools=False)]

    assert "phi4_mini" not in names
    assert names[0] == "ollama"


def test_complex_reasoning_routes_to_stronger_local_model():
    router, _, _ = _router_with_local_models()
    prompt = "Compare the options and reason through a complex multi-step plan."

    assert router._classify("", prompt, False) == "REASONING"
    with patch("brain.ai.router._has_internet", return_value=False):
        names = [name for name, _ in router._get_provider_chain("REASONING", requires_tools=False)]

    assert names[0] == "ollama"
    assert "phi4_mini" not in names


def test_offline_local_fact_uses_phi_and_reports_actual_model():
    router, phi, qwen = _router_with_local_models()
    router.online_provider_available = False
    statuses = []
    router.on_status = statuses.append

    with patch(
        "brain.ai.router._has_internet",
        side_effect=AssertionError("Offline local inference must not probe the internet"),
    ):
        response = router.generate("chat", "What is Python?")

    assert response == "Phi response"
    assert router.last_used_provider == "phi4_mini"
    assert statuses == ["Offline • Local • Phi-4-mini"]
    phi.generate.assert_called_once()
    qwen.generate.assert_not_called()


def test_offline_local_fact_phi_failure_falls_back_to_qwen_status():
    router, phi, qwen = _router_with_local_models()
    router.online_provider_available = False
    phi.generate.side_effect = TimeoutError("inference timeout")
    statuses = []
    router.on_status = statuses.append

    response = router.generate("chat", "What is Python?")

    assert response == "Strong response"
    assert router.last_used_provider == "ollama"
    assert statuses == ["Offline • Local • Qwen"]
    phi.generate.assert_called_once()
    qwen.generate.assert_called_once()


def test_stable_factual_questions_use_existing_local_model():
    router, _, _ = _router_with_local_models()
    assert router._classify("chat", "What is DNS?", False) == "LOCAL_FACT"

    with patch("brain.ai.router._has_internet", return_value=False):
        names = [name for name, _ in router._get_provider_chain("LOCAL_FACT", requires_tools=False)]

    assert names[:2] == ["phi4_mini", "ollama"]


def test_tool_requests_never_route_to_phi():
    router, _, _ = _router_with_local_models()
    with patch("brain.ai.router._has_internet", return_value=False):
        names = [name for name, _ in router._get_provider_chain("TOOL_USE", requires_tools=True)]

    assert "phi4_mini" not in names
    assert "ollama" in names


def test_tool_proposals_use_existing_provider_and_shared_executor():
    executor = MagicMock()
    router, phi, strong = _router_with_local_models()
    router.tool_executor = executor
    strong.chat_with_tools.return_value = ("I opened YouTube.", ["open_url"])
    tool = lambda url: None

    with patch("brain.ai.router._has_internet", return_value=False):
        response, tools_used = router.generate_with_tools("Open youtube.com", [tool])

    assert tools_used == ["open_url"]
    assert response == "I opened YouTube."
    strong.chat_with_tools.assert_called_once()
    assert strong.chat_with_tools.call_args.args[2] is executor
    phi.chat_with_tools.assert_not_called()


def test_model_identity_uses_existing_status_callback():
    router, phi, _ = _router_with_local_models()
    router.online_provider_available = True
    statuses = []
    router.on_status = statuses.append

    with patch("brain.ai.router._has_internet", return_value=False):
        router.generate("chat", "Hello Echo")

    assert statuses[0] == "Local • Phi-4-mini"
    assert router.last_used_provider == "phi4_mini"


def test_offline_phi_success_reports_offline_and_actual_model():
    router, _, _ = _router_with_local_models()
    router.online_provider_available = False
    statuses = []
    router.on_status = statuses.append

    response = router.generate("chat", "hello echo")

    assert response == "Phi response"
    assert statuses == ["Offline • Local • Phi-4-mini"]


def test_online_provider_status_names_provider_that_succeeded():
    router, _, _ = _router_with_local_models()
    router.online_provider_available = True
    groq = MagicMock()
    groq.model = "llama-3.3-70b"
    groq.generate.return_value = "Groq response"
    router._get_provider_chain = MagicMock(return_value=[("groq", groq)])
    statuses = []
    router.on_status = statuses.append

    response = router.generate("chat", "A normal question")

    assert response == "Groq response"
    assert statuses == ["Online • Groq"]
    assert router.last_used_provider == "groq"


def test_offline_web_request_returns_clear_message_without_provider_call():
    router, phi, qwen = _router_with_local_models()
    router.online_provider_available = False
    statuses = []
    router.on_status = statuses.append

    response, tools_used = router.generate_with_tools("Search Google for the latest news", [object()])

    assert "device is offline" in response
    assert statuses == ["Offline • Internet required"]
    assert tools_used == []
    phi.generate.assert_not_called()
    qwen.generate.assert_not_called()
    qwen.chat_with_tools.assert_not_called()


@pytest.mark.parametrize(
    "prompt",
    [
        "Write Python code to reverse a string",
        "Explain encryption",
        "Summarize this text",
    ],
)
def test_offline_knowledge_and_local_work_reach_qwen(prompt):
    router, phi, qwen = _router_with_local_models()
    router.online_provider_available = False
    qwen.generate.return_value = "Answer from local knowledge"

    response = router.generate("chat", prompt)

    assert not requires_internet(prompt)
    assert response == "Answer from local knowledge"
    assert router.last_used_provider == "ollama"
    assert router.last_used_status == "Offline • Local • Qwen"
    qwen.generate.assert_called_once()
    phi.generate.assert_not_called()


@pytest.mark.parametrize(
    "prompt",
    [
        "Search Google for the latest Python news",
        "What's the weather today?",
        "What happened in the news today?",
        "Open youtube.com",
        "Search the web for the latest cybersecurity news",
    ],
)
def test_offline_live_web_requests_are_blocked(prompt):
    router, phi, qwen = _router_with_local_models()
    router.online_provider_available = False
    statuses = []
    router.on_status = statuses.append

    response, tools_used = router.generate_with_tools(prompt, [])

    assert requires_internet(prompt)
    assert "device is offline" in response
    assert tools_used == []
    assert statuses == ["Offline • Internet required"]
    phi.generate.assert_not_called()
    qwen.generate.assert_not_called()
    qwen.chat_with_tools.assert_not_called()


def test_context_does_not_turn_local_knowledge_question_into_web_request():
    prompt = (
        "You are Echo.\n"
        "=== USER MESSAGE ===\nWhat is Python?\n"
        "=== CONVERSATION HISTORY ===\nSearch Google for the latest Python news\n"
    )

    assert not requires_internet(prompt)


def test_summarizing_user_supplied_web_text_stays_local():
    prompt = "Summarize this text: Search Google for the latest Python news."

    assert not requires_internet(prompt)


def test_fast_route_reports_missing_local_models_clearly():
    router, phi, qwen = _router_with_local_models()
    phi.is_offline = True
    qwen.is_offline = True
    router.online_provider_available = False

    response, tools_used = router.generate_with_tools("hello echo", [])

    assert "Local models are unavailable" in response
    assert tools_used == []
    phi.generate.assert_not_called()
    qwen.generate.assert_not_called()


def test_connectivity_transitions_update_without_router_restart(monkeypatch):
    router, _, _ = _router_with_local_models()
    values = iter((False, True))
    monkeypatch.setattr("brain.ai.router._has_internet", lambda: next(values))

    assert router._sample_network_availability() is False
    assert router.availability_state()["online_provider"] == "ONLINE_PROVIDER_UNAVAILABLE"
    assert router._sample_network_availability() is True
    assert router.availability_state()["online_provider"] == "ONLINE_PROVIDER_AVAILABLE"


def test_is_failing_does_not_probe_or_gate_local_providers(monkeypatch):
    router, _, _ = _router_with_local_models()
    monkeypatch.setattr("brain.ai.router._has_internet", lambda: (_ for _ in ()).throw(AssertionError("network probe on request path")))

    assert router.is_failing() is False


def test_local_tool_requests_keep_tool_executor_as_execution_gateway():
    executor = MagicMock()
    router, _, qwen = _router_with_local_models()
    router.online_provider_available = False
    router.tool_executor = executor
    qwen.chat_with_tools.return_value = ("Done", ["open_application"])

    response, tools_used = router.generate_with_tools("Open Notepad", [object()])

    assert response == "Done"
    assert tools_used == ["open_application"]
    qwen.chat_with_tools.assert_called_once()
    assert qwen.chat_with_tools.call_args.args[2] is executor


def test_classification_reads_brains_embedded_user_message():
    router, _, _ = _router_with_local_models()
    wrapped_prompt = (
        "You are Echo, an intelligent desktop AI assistant.\n"
        "=== USER MESSAGE ===\nHello Echo\n\n"
        "=== SITUATION ===\nNo additional context.\n\n"
        "Never invent information."
    )

    assert router._classify("", wrapped_prompt, False) == "FAST_RESPONSE"
