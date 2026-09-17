import os
import json
import sqlite3
import pytest
from datetime import datetime
from unittest.mock import MagicMock

from brain.memory.memory import Memory
from brain.cognition.context_analyzer import ContextAnalyzer
from brain.cognition.summarizer import MemorySummarizer
from brain.memory.knowledge_base import KnowledgeBase
from brain.ai.router import AIRouter

def test_context_analyzer_heuristics():
    mem = MagicMock()
    analyzer = ContextAnalyzer(mem)

    # Test temporal markers
    assert analyzer._needs_deep_retrieval("what did we do yesterday?") == True
    assert analyzer._needs_deep_retrieval("how is the weather?") == False

    # Test reference markers
    assert analyzer._needs_deep_retrieval("that error is back") == True
    assert analyzer._needs_deep_retrieval("fix this") == True

    # Test project references
    assert analyzer._needs_deep_retrieval("I found a bug") == True
    assert analyzer._needs_deep_retrieval("run the tests") == False

def test_context_analyzer_retrieval(tmp_path, monkeypatch):
    monkeypatch.setattr("brain.memory.knowledge_base.DATABASE_DIR", str(tmp_path))

    mem = MagicMock()
    mem.recent_conversation.return_value = [{"user": "Hi", "assistant": "Hello"}]
    mem.project_data.return_value = {"EchoAI": {"current_focus": "Router", "recent_problems": [], "decisions": []}}

    analyzer = ContextAnalyzer(mem)

    # Seed knowledge base with some data
    analyzer.kb.add_conversation_exchange("session1", "EchoAI", "I'm fixing the planner bug", "Got it.", "2026-08-16T10:00:00")

    # Test retrieval
    res = analyzer.analyze("that bug is back", current_project="EchoAI")
    history_ctx = res["history_context"]

    # Should include the recent convo
    assert "Hi" in history_ctx
    # Should include the retrieved memory because of "that" and "bug"
    assert "fixing the planner bug" in history_ctx

    # Situational context
    assert "Active Project: EchoAI" in res["situational_context"]
    assert "Router" in res["situational_context"]

def test_summarizer(tmp_path, monkeypatch):
    monkeypatch.setattr("brain.memory.knowledge_base.DATABASE_DIR", str(tmp_path))
    monkeypatch.setattr("brain.cognition.summarizer.DATABASE_DIR", str(tmp_path))

    kb = KnowledgeBase(start_background=False)

    # Create a dummy session with 3 messages
    kb.add_conversation_exchange("session1", "ProjectX", "Msg1", "Rep1", "2026-08-16T10:00:00")
    kb.add_conversation_exchange("session1", "ProjectX", "Msg2", "Rep2", "2026-08-16T10:01:00")
    kb.add_conversation_exchange("session1", "ProjectX", "Msg3", "Rep3", "2026-08-16T10:02:00")

    ai_router = MagicMock()
    ai_router.generate.return_value = "This is a summary of ProjectX."

    summarizer = MemorySummarizer(ai_router)
    summarizer._summarize_session_worker("session1", "ProjectX")

    # Verify the router was called
    ai_router.generate.assert_called_once()

    # Verify it was saved to the knowledge base
    results = kb.search_conversations("ProjectX summary")
    assert len(results) > 0
    assert results[0]["type"] == "summary"
    assert "This is a summary of ProjectX." in results[0]["summary_text"]
