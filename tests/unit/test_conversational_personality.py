from unittest.mock import MagicMock

from brain.brain import Brain
from brain.cognition.intent_classifier import Intent, IntentAssessment, IntentClassifier
from brain.cognition.personality_engine import PersonalityEngine


def _brain(response="Hey, I'm here 🙂 What's up?"):
    brain = Brain.__new__(Brain)
    brain.ai = MagicMock()
    brain.ai.online_provider_available = None
    brain.ai._deterministic_route.return_value = None
    brain.ai.generate_with_tools.return_value = (response, [])
    brain.tool_executor = MagicMock()
    brain.tool_executor.take_pending.return_value = None
    brain.tool_executor.get_turn_records.return_value = []
    brain.memory = MagicMock()
    brain.memory.profile.preferences.return_value = []
    brain.memory.conversation.load.return_value = []
    brain.memory.conversation.save.return_value = ("session", None)
    brain.conversation_state = MagicMock()
    brain.orchestrator = None
    brain.personality = PersonalityEngine(brain.memory)
    brain.extractor = MagicMock()
    brain.extractor.preference_to_forget.return_value = None
    brain.extractor.extract.return_value = None
    brain._pending_action = None
    brain._answer_proactive_history = lambda _message: None
    return brain


def test_greeting_uses_active_echo_personality_prompt_and_keeps_model_response():
    brain = _brain("Hey, I'm here 🙂 What's up?")

    response = brain.think("hello")

    assert response == "Hey, I'm here 🙂 What's up?"
    prompt = brain.ai.generate_with_tools.call_args.args[0]
    assert "=== ECHO PERSONALITY ===" in prompt
    assert "personal desktop companion" in prompt
    assert "customer-service agent" in prompt
    assert "=== USER MESSAGE ===\nhello" in prompt
    assert "How can I assist you today?" not in prompt
    brain.ai.generate_with_tools.assert_called_once_with(prompt, tools=[], on_chunk=None, on_reset=None)
    brain.ai._deterministic_route.assert_not_called()


def test_repeated_greeting_prompt_uses_recent_style_without_replaying_old_reply():
    brain = _brain()
    brain.memory.conversation.load.return_value = [{
        "user": "hello",
        "assistant": "Hello! How can I assist you today?",
        "intent": "FAST_CONVERSATION",
        "session_id": "current-session",
    }]

    response = brain.think("hello echo")

    prompt = brain.ai.generate_with_tools.call_args.args[0]
    assert "helpdesk_offer" in prompt
    assert "Choose a different natural opening style" in prompt
    assert "Hello! How can I assist you today?" not in prompt
    assert response == "Hey, I'm here 🙂 What's up?"


def test_boredom_skips_stale_tasks_tools_and_conversation_history():
    brain = _brain("Want to chat, hear a fun fact, or try a quick challenge?")
    brain._pending_action = {"task_id": "pending-file", "tool": "write_file"}
    stale_run = MagicMock()
    stale_run.is_terminal.return_value = False
    stale_run.original_task = "old task: create an unrelated report"
    brain.orchestrator = MagicMock(active_runs={"old": stale_run})
    brain.memory.conversation.load.side_effect = AssertionError("boredom must not load stale history")

    response = brain.think("I'm bored")

    prompt = brain.ai.generate_with_tools.call_args.args[0]
    assert "create an unrelated report" not in prompt
    assert "pending-file" not in prompt
    assert "write_file" not in prompt
    assert "gently and proportionately" in prompt
    assert response == "Want to chat, hear a fun fact, or try a quick challenge?"
    brain.ai.generate_with_tools.assert_called_once_with(prompt, tools=[], on_chunk=None, on_reset=None)
    brain.tool_executor.execute.assert_not_called()
    brain.tool_executor.run_pending.assert_not_called()
    brain.orchestrator.cancel.assert_not_called()
    assert brain._pending_action == {"task_id": "pending-file", "tool": "write_file"}


def test_activity_question_uses_only_live_orchestrator_state():
    brain = _brain("I'm helping with the active project task.")
    active = MagicMock()
    active.is_terminal.return_value = False
    active.original_task = "Index the current project files"
    brain.orchestrator = MagicMock(active_runs={"active": active})

    brain._think_fast_conversation(
        "What are you doing?",
        IntentAssessment(Intent.CASUAL_CONVERSATION, 0.9),
    )

    prompt = brain.ai.generate_with_tools.call_args.args[0]
    assert "CURRENT ECHO ACTIVITY" in prompt
    assert "Index the current project files" in prompt
    assert "do not invent activities" in prompt.lower()
    brain.memory.tasks.get_summary.assert_not_called()


def test_tiredness_is_classified_as_a_tentative_emotional_cue():
    assessment = IntentClassifier().classify("I'm tired")

    assert assessment.intent == Intent.EMOTIONAL_EXPRESSION
    assert assessment.emotion == "tiredness"
    assert assessment.emotion_tentative is True


def test_greeting_style_classifier_recognizes_and_varies_generic_opening_shape():
    engine = PersonalityEngine(MagicMock())

    assert engine.classify_greeting_style("Hello! How can I assist you today?") == "helpdesk_offer"
    guidance = engine.get_fast_guidance(
        Intent.GREETING,
        recent_greeting_styles=["helpdesk_offer"],
    )
    assert "Choose a different natural opening style" in guidance
    assert "customer-service agent" in guidance
