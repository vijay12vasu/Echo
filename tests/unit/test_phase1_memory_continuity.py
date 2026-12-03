from unittest.mock import MagicMock
import os
import json
import pytest

from brain.brain import Brain
from brain.cognition.context_analyzer import ContextAnalyzer
from brain.cognition.profile_extractor import ProfileExtractor
from brain.cognition.intent_classifier import Intent, IntentAssessment
from brain.memory.conversation_memory import ConversationMemory, _sanitize_message
from brain.memory.knowledge_base import KnowledgeBase


def test_sanitize_message_redacts_api_keys_and_tokens():
    raw = "My OpenAI key is sk-1234567890abcdef1234 and github token is ghp_1234567890abcdef1234"
    sanitized = _sanitize_message(raw)
    assert "sk-" not in sanitized
    assert "ghp_" not in sanitized
    assert "[REDACTED_SECRET]" in sanitized


def test_conversation_memory_redacts_secrets_and_buffers_up_to_50(tmp_path, monkeypatch):
    test_file = tmp_path / "conversations.json"
    monkeypatch.setattr("brain.memory.conversation_memory.CONVERSATIONS_FILE", str(test_file))
    monkeypatch.setattr("brain.memory.knowledge_base.DATABASE_DIR", str(tmp_path))

    cm = ConversationMemory()
    # Save a secret in a message
    cm.save("Here is my key: sk-abcdef1234567890abcdef", "Got it!")
    data = cm.load()
    assert len(data) == 1
    assert "sk-abcdef" not in data[0]["user"]
    assert "[REDACTED_SECRET]" in data[0]["user"]

    # Verify buffer cap is 50
    assert cm.MAX_CONVERSATION_HISTORY == 50


def test_conversation_memory_forget_conversations_containing(tmp_path, monkeypatch):
    test_file = tmp_path / "conversations.json"
    monkeypatch.setattr("brain.memory.conversation_memory.CONVERSATIONS_FILE", str(test_file))
    monkeypatch.setattr("brain.memory.knowledge_base.DATABASE_DIR", str(tmp_path))

    cm = ConversationMemory()
    cm.save("I love apples", "Apples are great")
    cm.save("I love oranges", "Oranges are citrus")
    cm.save("Bananas are yellow", "Yes they are")

    assert len(cm.load()) == 3
    removed = cm.forget_conversations_containing("apples")
    assert removed == 1
    remaining = cm.load()
    assert len(remaining) == 2
    assert all("apples" not in ex["user"].lower() for ex in remaining)


def test_think_fast_conversation_includes_recent_multi_turn_history():
    brain = Brain.__new__(Brain)
    brain.ai = MagicMock()
    brain.ai.generate_with_tools.return_value = ("Understood!", [])
    brain.memory = MagicMock()
    brain.conversation_state = MagicMock()

    # Provide 6 prior exchanges in the same session without magic words
    fake_exchanges = [
        {"user": "I am traveling to Kyoto next April", "assistant": "Kyoto is beautiful in April.", "session_id": "sess_1", "intent": "CASUAL_CONVERSATION"},
        {"user": "What is the weather like then?", "assistant": "Mild and pleasant with cherry blossoms.", "session_id": "sess_1", "intent": "GENERAL_QUESTION"},
        {"user": "I enjoy historical temples", "assistant": "Kinkaku-ji and Fushimi Inari are great.", "session_id": "sess_1", "intent": "CASUAL_CONVERSATION"},
        {"user": "Suggest a 3-day itinerary", "assistant": "Day 1: East Kyoto, Day 2: Arashiyama, Day 3: Central.", "session_id": "sess_1", "intent": "REQUEST_FOR_ADVICE"},
    ]
    brain.memory.conversation.load.return_value = fake_exchanges
    brain.memory.profile.preferences.return_value = []
    brain.memory.knowledge = None

    assessment = IntentAssessment(Intent.GENERAL_QUESTION, 0.88)
    response = brain._think_fast_conversation("Where was I planning to visit?", assessment=assessment)

    assert response == "Understood!"
    prompt = brain.ai.generate_with_tools.call_args.args[0]
    assert "=== RELEVANT RECENT CHAT ===" in prompt
    assert "Kyoto" in prompt
    assert "historical temples" in prompt
    assert "- NEVER invent, fabricate, or assume facts" in prompt


def test_think_fast_conversation_retrieves_cross_session_memory():
    brain = Brain.__new__(Brain)
    brain.ai = MagicMock()
    brain.ai.generate_with_tools.return_value = ("Your budget is $1,800.", [])
    brain.memory = MagicMock()
    brain.conversation_state = MagicMock()

    # Active session has no mentions of budget
    brain.memory.conversation.load.return_value = []
    brain.memory.profile.preferences.return_value = []

    # Knowledge base returns past exchange from earlier session
    kb_mock = MagicMock()
    kb_mock.search_conversations.return_value = [
        {
            "user_msg": "Remember that my budget for the new PC build is $1,800",
            "ai_reply": "Got it, I noted your $1,800 budget for the PC.",
            "confidence": "high",
            "score": 0.85,
            "type": "history"
        }
    ]
    brain.memory.knowledge = kb_mock

    assessment = IntentAssessment(Intent.GENERAL_QUESTION, 0.88)
    response = brain._think_fast_conversation("What is my budget for the PC?", assessment=assessment)

    assert response == "Your budget is $1,800."
    prompt = brain.ai.generate_with_tools.call_args.args[0]
    assert "=== RELEVANT PAST CONVERSATIONS (RETRIEVED) ===" in prompt
    assert "$1,800" in prompt


def test_profile_extractor_forgets_answer_length():
    extractor = ProfileExtractor()
    assert extractor.preference_to_forget("Forget my preference for answer length") == "response_length"
    assert extractor.preference_to_forget("Forget my preference for response length") == "response_length"
    assert extractor.preference_to_forget("Forget my tone preference") == "response_tone"
    assert extractor.preference_to_forget("Forget my preferred application") == "preferred_application"


def test_negative_recall_instruction_present_when_information_unknown():
    brain = Brain.__new__(Brain)
    brain.ai = MagicMock()
    brain.ai.generate_with_tools.return_value = ("I don't recall you mentioning a favorite color.", [])
    brain.memory = MagicMock()
    brain.conversation_state = MagicMock()

    brain.memory.conversation.load.return_value = []
    brain.memory.profile.preferences.return_value = []

    kb_mock = MagicMock()
    kb_mock.search_conversations.return_value = []
    brain.memory.knowledge = kb_mock

    assessment = IntentAssessment(Intent.GENERAL_QUESTION, 0.88)
    response = brain._think_fast_conversation("What did I say my favorite color was?", assessment=assessment)

    assert response == "I don't recall you mentioning a favorite color."
    prompt = brain.ai.generate_with_tools.call_args.args[0]
    assert "=== RELEVANT PAST CONVERSATIONS (RETRIEVED) ===" not in prompt
    assert "NEVER invent, fabricate, or assume facts" in prompt
    assert "honestly state that you don't recall" in prompt


def test_cross_session_knowledge_base_search_after_session_boundary(tmp_path, monkeypatch):
    monkeypatch.setattr("brain.memory.knowledge_base.DATABASE_DIR", str(tmp_path))
    kb = KnowledgeBase(start_background=False)

    # Session 1: user discusses PC budget
    kb.add_conversation_exchange(
        session_id="session_20261013_100000",
        project="unknown",
        user_msg="Remember that my budget for the new PC build is $1,800",
        ai_reply="Understood! I noted your $1,800 budget for the PC build.",
        timestamp="2026-10-13T10:00:00"
    )

    # Query from Session 2 (> 4 hours later, separate session)
    results = kb.search_conversations("What is my budget for the PC?", limit=3)
    assert len(results) > 0
    top = results[0]
    assert "$1,800" in top["user_msg"] or "$1,800" in top["ai_reply"]
    assert top["confidence"] in ("high", "medium")


def test_pronoun_free_follow_up_without_magic_words():
    brain = Brain.__new__(Brain)
    brain.ai = MagicMock()
    brain.ai.generate_with_tools.return_value = ("Maya is learning Python.", [])
    brain.memory = MagicMock()
    brain.conversation_state = MagicMock()

    # Multi-turn history where Maya and Python are established
    fake_exchanges = [
        {"user": "My sister Maya is starting to learn Python this weekend", "assistant": "That is exciting! Python is a great first language.", "session_id": "sess_2", "intent": "CASUAL_CONVERSATION"},
        {"user": "Can you recommend a good beginner tutorial?", "assistant": "Automate the Boring Stuff with Python is wonderful.", "session_id": "sess_2", "intent": "REQUEST_FOR_ADVICE"},
    ]
    brain.memory.conversation.load.return_value = fake_exchanges
    brain.memory.profile.preferences.return_value = []
    brain.memory.knowledge = None

    # Ordinary question: no pronouns (it/that/she), no magic words (again/earlier/remember)
    assessment = IntentAssessment(Intent.GENERAL_QUESTION, 0.88)
    response = brain._think_fast_conversation("What programming language is Maya learning?", assessment=assessment)

    assert response == "Maya is learning Python."
    prompt = brain.ai.generate_with_tools.call_args.args[0]
    assert "=== RELEVANT RECENT CHAT ===" in prompt
    assert "Maya" in prompt
    assert "Python" in prompt
