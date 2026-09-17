import os
import time
import json
import sqlite3
import pytest
from datetime import datetime, timedelta

from brain.memory.project_memory import ProjectMemory
from brain.memory.conversation_memory import ConversationMemory
from brain.memory.task_memory import TaskMemory
from brain.memory.knowledge_base import KnowledgeBase
from brain.agent.models import TaskState, TaskStatus

def test_project_memory_rich_state(tmp_path, monkeypatch):
    test_file = tmp_path / "projects.json"
    monkeypatch.setattr("brain.memory.project_memory.PROJECTS_FILE", str(test_file))

    pm = ProjectMemory()
    pm.remember("EchoAI")

    pm.update_focus("EchoAI", "router debugging")
    pm.add_problem("EchoAI", "planner bypass issue")
    pm.add_decision("EchoAI", "use FTS5 for memory")

    data = pm.load()
    assert "EchoAI" in data
    assert data["EchoAI"]["current_focus"] == "router debugging"
    assert "planner bypass issue" in data["EchoAI"]["recent_problems"]
    assert "use FTS5 for memory" in data["EchoAI"]["decisions"]

    # Test resolve problem
    pm.resolve_problem("EchoAI", "planner bypass issue")
    data2 = pm.load()
    assert "planner bypass issue" not in data2["EchoAI"]["recent_problems"]


def test_knowledge_base_conversation_tables(tmp_path, monkeypatch):
    test_db = tmp_path / "knowledge.db"
    # Ensure DATABASE_DIR is pointed to tmp_path
    monkeypatch.setattr("brain.memory.knowledge_base.DATABASE_DIR", str(tmp_path))

    kb = KnowledgeBase(start_background=False)

    # Check tables exist
    with sqlite3.connect(str(test_db)) as conn:
        cursor = conn.cursor()
        cursor.execute("SELECT name FROM sqlite_master WHERE type='table' AND name='conversation_history';")
        assert cursor.fetchone() is not None

        cursor.execute("SELECT name FROM sqlite_master WHERE type='table' AND name='conversation_summaries';")
        assert cursor.fetchone() is not None

def test_add_and_search_conversations(tmp_path, monkeypatch):
    test_db = tmp_path / "knowledge.db"
    monkeypatch.setattr("brain.memory.knowledge_base.DATABASE_DIR", str(tmp_path))

    kb = KnowledgeBase(start_background=False)

    session_id = "test_session_1"
    kb.add_conversation_exchange(session_id, "EchoAI", "Hello", "Hi there!", "2026-08-16T10:00:00")
    kb.add_conversation_exchange(session_id, "EchoAI", "Fix that weird router bug", "Okay, fixing router bug.", "2026-08-16T10:01:00")

    kb.add_conversation_summary("test_session_2", "MusicApp", "We discussed the music app UI and fixed a bug.", "2026-08-16T11:00:00")

    results = kb.search_conversations("router bug")
    assert len(results) > 0
    assert "router bug" in results[0]["user_msg"]
    assert results[0]["type"] == "history"

    results2 = kb.search_conversations("music app")
    assert len(results2) > 0
    assert "music app UI" in results2[0]["summary_text"]
    assert results2[0]["type"] == "summary"

def test_conversation_memory_session_logic(tmp_path, monkeypatch):
    test_file = tmp_path / "conversations.json"
    monkeypatch.setattr("brain.memory.conversation_memory.CONVERSATIONS_FILE", str(test_file))

    # We also need to point knowledge base to a tmp dir to avoid messing up real DB
    monkeypatch.setattr("brain.memory.knowledge_base.DATABASE_DIR", str(tmp_path))

    cm = ConversationMemory()
    cm.save("Hi", "Hello", project="TestProj")

    data = cm.load()
    assert len(data) == 1
    session_id_1 = data[0]["session_id"]

    # Save another message immediately, should have same session_id
    cm.save("How are you", "Good", project="TestProj")
    data2 = cm.load()
    assert len(data2) == 2
    assert data2[1]["session_id"] == session_id_1

    # Fake a time gap of 5 hours
    old_time = (datetime.now() - timedelta(hours=5)).isoformat()
    data2[1]["time"] = old_time
    with open(test_file, "w") as f:
        json.dump(data2, f)

    time.sleep(1.1)

    # Save a third message, should generate a new session_id
    cm.save("New day", "Yes", project="TestProj")
    data3 = cm.load()
    assert len(data3) == 3
    session_id_3 = data3[2]["session_id"]
    assert session_id_3 != session_id_1

def test_task_memory_summary(tmp_path):
    test_db = tmp_path / "tasks.json"
    tm = TaskMemory(db_path=str(test_db))

    task = TaskState(original_task="Run tests", max_steps=10, timeout_seconds=60, max_recovery_attempts=3)
    task.status = TaskStatus.EXECUTING
    task.current_step = 2
    task.total_steps = 5

    tm.save_task(task)

    summary = tm.get_summary()
    assert summary is not None
    assert summary["original_task"] == "Run tests"
    assert summary["status"] == "executing"
    assert summary["step"] == 2
    assert summary["total_steps"] == 5
