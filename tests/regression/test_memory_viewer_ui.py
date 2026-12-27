"""Regression tests for Echo native Memory Viewer & Editor UI and backend CRUD helpers."""

import json
import time
from unittest.mock import MagicMock

from PySide6.QtWidgets import QPushButton

from brain.ai.router import parse_memory_viewer_command
from brain.cognition.conversation_state import ConversationState
from brain.memory.knowledge_base import KnowledgeBase
from brain.memory.memory import Memory
from brain.memory.profile_memory import ProfileMemory
from interfaces.qt_app import ChatState, EchoUIController
from interfaces.qt_chat import ChatWindow
from interfaces.qt_memory_viewer import MemoryViewerWindow


def test_profile_memory_crud_and_summary_persist():
    prof = ProfileMemory()
    assert prof.list_entries() == []

    # Add & edit entries
    assert prof.upsert_entry("language", "Python", source="manual_ui") is True
    assert prof.upsert_entry("city", "Bengaluru", source="manual_ui") is True
    entries = {e["key"]: e["value"] for e in prof.list_entries()}
    assert entries["language"] == "Python"
    assert entries["city"] == "Bengaluru"

    # Update existing entry & legacy key compatibility
    assert prof.upsert_entry("language", "Rust", source="manual_ui") is True
    assert dict((e["key"], e["value"]) for e in prof.list_entries())["language"] == "Rust"

    # Reject secret keys/values
    assert prof.upsert_entry("api_key", "sk-secretsecretsecret", source="manual_ui") is False

    # Summary update
    saved_sum = prof.set_memory_summary("Software engineer building Echo desktop AI.")
    assert "Echo" in saved_sum
    assert prof.get_memory_summary() == saved_sum

    # Delete entry persists cleanly
    assert prof.delete_entry("city") is True
    assert prof.delete_entry("city") is False
    remaining = {e["key"] for e in prof.list_entries()}
    assert remaining == {"language"}


def test_conversation_state_remove_and_clear_topics():
    state = ConversationState(ai_router=None, project_memory=None)
    now = time.time()
    state._upsert_topic_stack("Docker", "Docker containers", "Using containers", now - 20)
    state._upsert_topic_stack("PySide6 UI", "Frameless dialog", "Using PySide6", now)
    state._save_state()

    snap = state.get_snapshot()
    assert snap["current_topic"] == "PySide6 UI"
    assert snap["previous_topic"] == "Docker"
    assert len(snap["topic_stack"]) == 2

    assert state.remove_topic("PySide6 UI") is True
    snap2 = state.get_snapshot()
    assert snap2["current_topic"] == "Docker"
    assert snap2["previous_topic"] is None
    assert len(snap2["topic_stack"]) == 1

    state.clear_topics()
    snap3 = state.get_snapshot()
    assert snap3["topic_stack"] == []
    assert snap3["current_topic"] is None
    assert snap3["previous_topic"] is None


def test_knowledge_base_list_search_pin_and_delete():
    kb = KnowledgeBase(start_background=False)
    kb.add_conversation_exchange("s1", "echo", "explain Docker networking", "Docker uses bridge networks.", "2026-12-26T10:00:00")
    kb.add_conversation_exchange("s1", "echo", "how is pytest configured", "Pytest uses conftest.py isolation.", "2026-12-26T10:05:00")
    kb.add_conversation_summary("s1", "echo", "Discussed Docker networking and pytest isolation.", "2026-12-26T10:10:00")

    all_rows = kb.list_recent_memories(limit=20)
    assert len(all_rows) == 3

    docker_rows = kb.list_recent_memories(query="Docker", limit=20)
    assert len(docker_rows) == 2

    target_hist = next(r for r in docker_rows if r["source_type"] == "history")
    assert target_hist["pinned"] is False
    assert kb.set_memory_pinned("history", target_hist["ref_id"], True) is True

    refetched = kb.list_recent_memories(query="Docker", limit=20)
    pinned_match = next(r for r in refetched if r["ref_key"] == target_hist["ref_key"])
    assert pinned_match["pinned"] is True

    # Delete ONLY the targeted row; keep remaining rows untouched
    assert kb.delete_memory_entry("history", target_hist["ref_id"]) is True
    after_del = kb.list_recent_memories(limit=20)
    assert len(after_del) == 2
    assert all(r["ref_key"] != target_hist["ref_key"] for r in after_del)


def test_memory_viewer_window_tabs_interactions_and_native_styling():
    mem = Memory()
    mem.profile.upsert_entry("editor", "VS Code", source="manual_ui")
    mem.profile.set_memory_summary("Builds Windows desktop tools.")
    mem.projects.remember("echo")
    mem.knowledge.add_conversation_exchange("s2", "echo", "python asyncio tips", "Use asyncio.gather carefully.", "2026-12-27T09:00:00")
    mem.knowledge.add_conversation_exchange("s2", "echo", "rust cargo tips", "Use cargo test.", "2026-12-27T09:05:00")

    conv_state = ConversationState(ai_router=None, project_memory=mem.projects)
    conv_state._upsert_topic_stack("Asyncio", "python asyncio tips", "Use asyncio.gather carefully.", time.time())
    conv_state._save_state()

    brain = MagicMock()
    brain.memory = mem
    brain.conversation_state = conv_state

    viewer = MemoryViewerWindow(brain=brain)

    # Restrained developer styling (no cyan neon glow)
    css = viewer.container.styleSheet()
    assert "34, 211, 238" not in css
    assert "rgba(17, 17, 22, 250)" in css
    assert "rgba(255, 255, 255, 0.09)" in css

    # Tab 1: Profile — add, edit, delete, save summary
    assert viewer.summary_input.toPlainText() == "Builds Windows desktop tools."
    viewer.summary_input.setPlainText("Builds local-first Echo assistant.")
    viewer._on_save_summary()
    assert mem.profile.get_memory_summary() == "Builds local-first Echo assistant."

    viewer.add_key_input.setText("os")
    viewer.add_value_input.setText("Windows 11 ARM64")
    viewer._on_add_fact()
    assert dict((e["key"], e["value"]) for e in mem.profile.list_entries())["os"] == "Windows 11 ARM64"

    viewer._on_save_edited_fact("editor", "Cursor")
    assert dict((e["key"], e["value"]) for e in mem.profile.list_entries())["editor"] == "Cursor"

    viewer._on_delete_fact("editor")
    assert "editor" not in {e["key"] for e in mem.profile.list_entries()}

    # Tab 2: Topics & Projects
    viewer.switch_tab("Topics")
    viewer._on_remove_topic("Asyncio")
    assert conv_state.get_snapshot()["topic_stack"] == []
    viewer._on_remove_project("echo")
    assert mem.projects.load() == {}

    # Tab 3: History search, pin, delete
    viewer.switch_tab("History")
    viewer.history_search_input.setText("rust")
    assert viewer.history_rows_layout.count() == 1
    row_widget = viewer.history_rows_layout.itemAt(0).widget()
    buttons = row_widget.findChildren(QPushButton)
    pin_btn = next(b for b in buttons if b.text() in {"Pin", "Pinned"})
    pin_btn.click()
    rows = mem.knowledge.list_recent_memories(query="rust", limit=10)
    assert len(rows) == 1 and rows[0]["pinned"] is True

    # Delete targeted entry from UI
    row_widget2 = viewer.history_rows_layout.itemAt(0).widget()
    del_btn = next(b for b in row_widget2.findChildren(QPushButton) if b.text() == "Delete")
    del_btn.click()
    assert mem.knowledge.list_recent_memories(query="rust", limit=10) == []
    assert len(mem.knowledge.list_recent_memories(limit=10)) == 1
    viewer.close()


def test_memory_viewer_controller_wiring_and_non_regression():
    assert parse_memory_viewer_command("open memory") == "open"
    assert parse_memory_viewer_command("open memory viewer") == "open"
    assert parse_memory_viewer_command("show memory viewer") == "open"
    assert parse_memory_viewer_command("edit memory") == "open"
    assert parse_memory_viewer_command("manage memory") == "open"
    assert parse_memory_viewer_command("open my memories") == "open"
    assert parse_memory_viewer_command("close memory viewer") == "close"

    # Must NEVER hijack personal Q&A or remember/forget phrases
    for q in (
        "what do you know about me?",
        "what do you remember about me?",
        "remember that I like Rust",
        "forget my favorite color",
    ):
        assert parse_memory_viewer_command(q) is None

    mem = Memory()
    main_win = ChatWindow(brain=MagicMock(memory=mem))
    ctrl = EchoUIController.__new__(EchoUIController)
    ctrl.chat = main_win
    ctrl.chat_state = ChatState.VISIBLE
    ctrl.brain = MagicMock(memory=mem, conversation_state=ConversationState(None, mem.projects))
    ctrl.brain.think = MagicMock(side_effect=AssertionError("Brain.think must NOT be called for Memory Viewer UI!"))
    ctrl.brain.orchestrator = MagicMock()
    ctrl.temp_windows = []
    ctrl._next_box_number = 1
    ctrl.memory_viewer = None
    ctrl.bridge = MagicMock()
    ctrl.bridge.response_signal = MagicMock()

    ctrl.handle_user_message("open memory")
    v1 = ctrl.memory_viewer
    assert v1 is not None and v1.isVisible()

    # Re-opening reuses the single window instance cleanly
    ctrl.handle_user_message("edit memory")
    assert ctrl.memory_viewer is v1

    # Closing Memory Viewer keeps Main Echo open
    ctrl.handle_user_message("close memory viewer")
    assert not v1.isVisible()
    assert ctrl.chat_state == ChatState.VISIBLE

    ctrl.brain.think.assert_not_called()
    ctrl.brain.orchestrator.execute.assert_not_called()
    v1.close()
    main_win.close()
