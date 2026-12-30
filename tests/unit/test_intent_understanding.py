from unittest.mock import MagicMock

from brain.brain import Brain
from brain.cognition.intent_classifier import Intent, IntentClassifier
from brain.cognition.context_analyzer import ContextAnalyzer
from brain.cognition.profile_extractor import ProfileExtractor
from brain.memory.profile_memory import ProfileMemory


def test_intent_classifier_distinguishes_chat_questions_actions_and_contextual_references():
    classifier = IntentClassifier()
    assert classifier.classify("I'm bored.").intent == Intent.EMOTIONAL_EXPRESSION
    assert classifier.classify("Tell me something interesting.").intent == Intent.REQUEST_FOR_ADVICE
    assert classifier.classify("What is Python?").intent == Intent.GENERAL_QUESTION
    assert classifier.classify("Create a file on my Desktop.").intent == Intent.REQUEST_FOR_ACTION
    assert classifier.classify("Open it", has_recent_file_result=True).intent == Intent.TASK_CONTINUATION
    assert classifier.classify("Open it").intent == Intent.CLARIFICATION
    assert classifier.classify("Open it", recent_file_count=2).reason == "ambiguous recent file results"
    emotion = classifier.classify("This is frustrating")
    assert emotion.intent == Intent.EMOTIONAL_EXPRESSION
    assert emotion.emotion == "frustration" and emotion.emotion_tentative


def test_restart_request_is_an_action_but_casual_restart_mention_is_not():
    classifier = IntentClassifier()
    assert classifier.classify("restart echo").intent == Intent.REQUEST_FOR_ACTION
    assert classifier.classify("could you restart Echo?").intent == Intent.REQUEST_FOR_ACTION
    assert classifier.classify("I might restart Echo someday").intent == Intent.CASUAL_CONVERSATION


def test_casual_text_does_not_resume_or_cancel_unrelated_pending_file_action():
    brain = Brain.__new__(Brain)
    brain.tool_executor = MagicMock()
    brain.tool_executor.take_pending.return_value = None
    brain._pending_action = {"task_id": "pending-file", "tool": "write_file"}
    brain.orchestrator = MagicMock()
    brain.orchestrator.cancel.return_value = "Task cancelled by user."
    brain.orchestrator.active_runs = {}
    brain.ai = MagicMock()
    brain.ai.generate_with_tools.return_value = ("Want to chat, hear a fun fact, or try a quick challenge?", [])
    brain.memory = MagicMock()
    brain.memory.profile.preferences.return_value = []
    brain.memory.conversation.load.return_value = []
    brain.conversation_state = MagicMock()
    brain.extractor = ProfileExtractor()

    result = brain.think("im bored")

    assert "chat" in result.lower()
    assert brain._pending_action == {"task_id": "pending-file", "tool": "write_file"}
    brain.tool_executor.run_pending.assert_not_called()
    brain.orchestrator.cancel.assert_not_called()
    brain.memory.tasks.get_summary.assert_not_called()
    prompt = brain.ai.generate_with_tools.call_args.args[0]
    assert "pending-file" not in prompt
    assert "write_file" not in prompt


def test_affirmative_only_confirms_a_specific_pending_action():
    classifier = IntentClassifier()
    yes_no_pending = classifier.classify("yes")
    assert yes_no_pending.intent == Intent.TASK_CONTINUATION
    assert yes_no_pending.intent != Intent.CONFIRMATION_RESPONSE
    assert classifier.classify("no").intent == Intent.TASK_CONTINUATION
    assert classifier.classify("yes, continue", has_pending_confirmation=True).intent == Intent.CONFIRMATION_RESPONSE
    cancellation = classifier.classify("Cancel the download task")
    assert cancellation.intent == Intent.CANCELLATION
    assert cancellation.cancellation_target == "download"


def test_named_cancellation_targets_only_matching_task():
    brain = Brain.__new__(Brain)
    brain.tool_executor = MagicMock()
    brain.tool_executor.take_pending.return_value = None
    brain._pending_action = None
    brain.orchestrator = MagicMock()
    brain.orchestrator.cancel.return_value = "Task cancelled by user."
    brain.orchestrator.active_runs = {
        "files": MagicMock(original_task="Create a test file", task_id="files"),
        "download": MagicMock(original_task="Download a report", task_id="download"),
    }
    brain.extractor = ProfileExtractor()

    assert "cancelled" in brain.think("Cancel the download task").lower()
    brain.orchestrator.cancel.assert_called_once_with("download")


def test_named_cancellation_does_not_cancel_a_different_pending_task():
    brain = Brain.__new__(Brain)
    brain.tool_executor = MagicMock()
    brain.tool_executor.take_pending.return_value = None
    brain._pending_action = {"task_id": "files", "tool": "write_file"}
    brain.orchestrator = MagicMock()
    brain.orchestrator.active_runs = {
        "files": MagicMock(original_task="Create a test file", task_id="files"),
    }
    brain.extractor = ProfileExtractor()

    assert "left the tasks unchanged" in brain.think("Cancel the download task")
    assert brain._pending_action["task_id"] == "files"
    brain.orchestrator.cancel.assert_not_called()


def test_context_analyzer_excludes_unrelated_task_for_casual_message():
    analyzer = ContextAnalyzer.__new__(ContextAnalyzer)
    analyzer.memory = MagicMock()
    analyzer.conversation_state = MagicMock()
    analyzer.memory.recent_conversation.return_value = [{"user": "create file", "assistant": "waiting"}]

    result = analyzer.analyze("I'm bored")

    assert result["intent"] == "EMOTIONAL_EXPRESSION"
    assert "Active Autonomous Task" not in result["situational_context"]
    assert result["raw_state"] == {}
    analyzer.memory.tasks.get_summary.assert_not_called()
    analyzer.memory.recent_conversation.assert_not_called()
    analyzer.conversation_state.get_context.assert_not_called()


def test_context_analyzer_keeps_task_context_for_explicit_continuation():
    analyzer = ContextAnalyzer.__new__(ContextAnalyzer)
    analyzer.memory = MagicMock()
    analyzer.kb = MagicMock()
    analyzer.memory.tasks.get_summary.return_value = {
        "original_task": "create test.txt", "status": "executing", "step": 1, "total_steps": 2,
    }
    analyzer.memory.tasks.get_recent_completed_summary.return_value = None
    analyzer.memory.recent_conversation.return_value = []
    analyzer.memory.project_data.return_value = {}
    analyzer.memory.events.latest_proactive.return_value = None
    analyzer.conversation_state = MagicMock()
    analyzer.conversation_state.get_context.return_value = {"current_task": "create test.txt", "last_interaction_time": 0}

    result = analyzer.analyze("continue that task")

    assert result["intent"] == "TASK_CONTINUATION"
    assert "create test.txt" in result["situational_context"]
    analyzer.memory.tasks.get_summary.assert_called_once()


def test_explicit_preferences_are_bounded_replaceable_expiring_and_secret_filtered(tmp_path, monkeypatch):
    path = tmp_path / "profile.json"
    monkeypatch.setattr("brain.memory.profile_memory.PROFILE_FILE", str(path))
    profile = ProfileMemory()
    assert profile.remember_preference("response_length", "short", source="explicit")
    assert not profile.remember_preference("response_length", "short", source="inferred", confidence=0.9)
    profile.remember_preference("response_length", "detailed", source="explicit")
    assert profile.preferences()[0]["value"] == "detailed"
    profile.remember_preference("topics_of_interest", "science", source="inferred", confidence=0.99)
    assert next(item for item in profile.preferences() if item["key"] == "topics_of_interest")["confidence"] < 1.0
    assert not profile.remember_preference("api_key", "secret value")
    assert not profile.remember_preference("auth", "password=abc123")
    assert not profile.remember_preference("favorite topic", "sk-1234567890abcdefghijkl")
    for index in range(profile.MAX_PREFERENCES + 5):
        profile.remember_preference(f"topic_{index}", "science")
    assert len(profile.preferences()) == profile.MAX_PREFERENCES
    profile.remember_preference("response_length", "detailed", source="explicit")
    assert profile.forget_preference("response_length")
    assert all(item["key"] != "response_length" for item in profile.preferences())


def test_expired_preference_is_not_recalled(tmp_path, monkeypatch):
    import json
    from datetime import datetime, timedelta, timezone

    path = tmp_path / "profile.json"
    monkeypatch.setattr("brain.memory.profile_memory.PROFILE_FILE", str(path))
    profile = ProfileMemory()
    profile.remember_preference("response_tone", "warm")
    data = json.loads(path.read_text(encoding="utf-8"))
    data[profile._RESERVED][0]["expires_at"] = (datetime.now(timezone.utc) - timedelta(days=1)).isoformat()
    path.write_text(json.dumps(data), encoding="utf-8")
    assert profile.preferences() == []


def test_profile_extractor_only_persists_explicit_preferences_and_current_turn_corrections_are_ephemeral():
    extractor = ProfileExtractor(ai_router=MagicMock())
    assert extractor.extract("Keep your answers short.") == ("USER_PERSISTENT", "response_length", "short")
    assert extractor.extract("Don't bring up old tasks unless I ask.") == (
        "USER_PERSISTENT", "old_task_references", "do not bring up old tasks unless asked"
    )
    assert extractor.extract("I meant conversation, not a task.") is None
    assert extractor.ai.generate.called is False
    assert extractor.preference_to_forget("Forget my preference for short answers") == "response_length"
