from unittest.mock import MagicMock

from brain.ai.router import AIRouter, is_fast_conversation
from brain.brain import Brain
from brain.cognition.context_analyzer import ContextAnalyzer


def test_standalone_greetings_and_acknowledgments_use_fast_response_routing():
    router = AIRouter(MagicMock())

    assert is_fast_conversation("hello echo")
    assert is_fast_conversation("Thanks!")
    assert router._classify("", "hello echo", has_tools=False) == "FAST_RESPONSE"
    fast_prompt = (
        "You are Echo.\n=== USER MESSAGE ===\nhello echo\n"
        "=== RESPONSE GUIDANCE ===\nReply briefly."
    )
    assert router._classify("", fast_prompt, has_tools=False) == "FAST_RESPONSE"
    assert router._classify("", "continue that task", has_tools=False) != "FAST_RESPONSE"


def test_fast_greeting_context_does_not_read_old_memory():
    analyzer = ContextAnalyzer.__new__(ContextAnalyzer)
    analyzer.memory = MagicMock()

    result = analyzer.analyze("hello echo")

    assert result["intent"] == "FAST_CONVERSATION"
    assert result["raw_state"] == {}
    assert "No prior messages" in result["history_context"]
    analyzer.memory.recent_conversation.assert_not_called()
    analyzer.memory.tasks.get_summary.assert_not_called()
    analyzer.memory.project_data.assert_not_called()


def test_fast_greeting_uses_ai_router_with_minimal_prompt_and_no_tools():
    brain = Brain.__new__(Brain)
    brain.ai = MagicMock()
    brain.ai.generate_with_tools.return_value = ("Hi there!", [])
    brain.memory = MagicMock()
    brain.conversation_state = MagicMock()

    response = brain._think_fast_conversation("hello echo")

    assert response == "Hi there!"
    prompt = brain.ai.generate_with_tools.call_args.args[0]
    assert "=== USER MESSAGE ===\nhello echo" in prompt
    assert "YouTube" not in prompt
    assert "food" not in prompt
    brain.ai.generate_with_tools.assert_called_once_with(prompt, tools=[], on_chunk=None, on_reset=None)
    brain.memory.conversation.save.assert_called_once_with(
        "hello echo", "Hi there!", project=None,
        intent="FAST_CONVERSATION", tool_results=[]
    )
    brain.conversation_state.trigger_background_update.assert_called_once_with("hello echo", "Hi there!", None)


def test_fast_greeting_skips_internet_health_gate():
    brain = Brain.__new__(Brain)
    brain.orchestrator = None
    brain._pending_action = None
    brain.tool_executor = MagicMock()
    brain.ai = MagicMock()
    brain.ai._deterministic_route.return_value = None
    brain.ai.generate_with_tools.return_value = ("Hi there!", [])
    brain.memory = MagicMock()
    brain.memory.conversation.save.return_value = ("session", None)
    brain.conversation_state = MagicMock()

    response = brain.think("hello echo")

    assert response == "Hi there!"
    brain.ai.is_failing.assert_not_called()
    brain.ai.generate_with_tools.assert_called_once()


def test_brain_routes_restart_request_to_deterministic_lifecycle_route():
    brain = Brain.__new__(Brain)
    brain.orchestrator = None
    brain._pending_action = None
    brain.tool_executor = MagicMock()
    brain.tool_executor.take_pending.return_value = None
    brain.ai = MagicMock()
    brain.ai.online_provider_available = None
    brain.ai._deterministic_route.return_value = ("Got it! I'll restart now. See you in a moment.", ["restart_echo"])
    brain.memory = MagicMock()
    brain.memory.conversation.save.return_value = ("session", None)
    brain.conversation_state = MagicMock()
    brain.extractor = MagicMock()
    brain.extractor.preference_to_forget.return_value = None
    brain.extractor.extract.return_value = None
    brain._answer_proactive_history = lambda _message: None

    response = brain.think("restart echo")

    assert response == "Got it! I'll restart now. See you in a moment."
    brain.ai._deterministic_route.assert_called_once_with("restart echo")
    brain.ai.generate_with_tools.assert_not_called()
