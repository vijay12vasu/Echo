import os
import json
import sqlite3
import pytest
from datetime import datetime, timedelta
from unittest.mock import MagicMock

from brain.memory.memory import Memory
from brain.cognition.context_analyzer import ContextAnalyzer
from brain.cognition.summarizer import MemorySummarizer
from brain.memory.knowledge_base import KnowledgeBase
from brain.ai.router import AIRouter
from brain.brain import Brain

def test_query_expansion(tmp_path, monkeypatch):
    monkeypatch.setattr("brain.memory.knowledge_base.DATABASE_DIR", str(tmp_path))

    mem = MagicMock()
    mem.recent_conversation.return_value = []

    # Active focus is "Firebase Authentication"
    mem.project_data.return_value = {
        "EchoAI": {
            "current_focus": "Firebase Authentication",
            "recent_problems": ["Code 10 error"],
            "decisions": []
        }
    }

    analyzer = ContextAnalyzer(mem)
    analyzer.kb.add_conversation_exchange("session1", "EchoAI", "I tried Firebase", "Code 10 still happening", "2026-08-16T10:00:00")

    # "fix it" should be expanded to include "EchoAI Firebase Authentication Code 10 error"
    # which will successfully retrieve the conversation.
    res = analyzer.analyze("fix it", current_project="EchoAI")

    assert "Firebase" in res["history_context"]

def test_recency_and_project_scoring(tmp_path, monkeypatch):
    monkeypatch.setattr("brain.memory.knowledge_base.DATABASE_DIR", str(tmp_path))

    kb = KnowledgeBase(start_background=False)
    now = datetime.now()

    # Add an old memory that matches perfectly
    old_time = (now - timedelta(days=20)).isoformat()
    kb.add_conversation_exchange("session1", "OtherProject", "fix the login problem", "Okay", old_time)

    # Add a newer memory for the target project
    new_time = now.isoformat()
    kb.add_conversation_exchange("session2", "MusicApp", "the login problem", "Fixed", new_time)

    # Search with "MusicApp" in the query (which ContextAnalyzer injects)
    results = kb.search_conversations("fix the login problem MusicApp", limit=2)

    # Due to project boost and recency decay, the newer/project-matched memory should win
    # even if "fix the login problem" is a closer exact BM25 match for the old one.
    assert len(results) > 0
    assert results[0]["project"] == "MusicApp"
    assert "Fixed" in results[0].get("ai_reply", "")

def test_structured_summarizer(tmp_path, monkeypatch):
    monkeypatch.setattr("brain.memory.knowledge_base.DATABASE_DIR", str(tmp_path))
    monkeypatch.setattr("brain.cognition.summarizer.DATABASE_DIR", str(tmp_path))

    kb = KnowledgeBase(start_background=False)
    kb.add_conversation_exchange("session1", "ProjectX", "I have a bug", "What is it?", "2026-08-16T10:00:00")
    kb.add_conversation_exchange("session1", "ProjectX", "Code 10", "Fixing...", "2026-08-16T10:01:00")
    kb.add_conversation_exchange("session1", "ProjectX", "Done", "Great", "2026-08-16T10:02:00")

    ai_router = MagicMock()
    # Mock LLM returning valid JSON
    json_response = '''
    ```json
    {
        "topic": "Code 10 Bug",
        "decisions": ["Fixed it"],
        "problems": ["Code 10"],
        "summary_text": "Fixed Code 10 bug.",
        "next_steps": []
    }
    ```
    '''
    ai_router.generate.return_value = json_response

    mem = MagicMock()
    mem.projects.get_project.return_value = {"current_focus": "none"}

    summarizer = MemorySummarizer(ai_router, mem)
    summarizer._summarize_session_worker("session1", "ProjectX")

    # Verify memory update was called with the extracted JSON
    mem.projects.update_state.assert_called_once_with(
        "ProjectX",
        current_focus="Code 10 Bug",
        recent_problems=["Code 10"],
        decisions=["Fixed it"]
    )

def test_task_status_routing(monkeypatch):
    # Disable orchestrator and test memory-based task status
    brain = Brain()
    brain.orchestrator = None

    active_task = MagicMock()
    active_task.interrupted = True
    active_task.summary.return_value = "Task Summary"

    brain.memory.tasks.load_all_active_tasks = MagicMock(return_value=[active_task])

    res = brain.think("how is it going?")
    assert isinstance(res, dict)
    assert res.get("mode") == "task_overview"
