"""Regression tests for Echo live bug fixes and Temporary Pop-Out Chatboxes."""

import json
import os
from unittest.mock import MagicMock

from PySide6.QtCore import Qt

from brain.ai.router import AIRouter, parse_popout_box_request
from brain.ai.tool_executor import ToolExecutor
from brain.cognition.conversation_state import ConversationState
from brain.cognition.identity_model import IdentityModel
from brain.cognition.personality_engine import PersonalityEngine
from brain.memory.conversation_memory import ConversationMemory
from brain.memory.knowledge_base import KnowledgeBase
from brain.memory.memory import Memory
from brain.memory.profile_memory import ProfileMemory
from brain.memory.result_entities import build_tool_result_snapshot
from brain.memory.unified_context import UnifiedMemoryContextBuilder
from execution.storage_analyzer import inspect_storage_category
from interfaces.qt_app import EchoUIController
from interfaces.qt_chat import CHAT_WIDTH, ChatWindow, MessageBubble, TempChatWindow, format_bubble_text


def _make_offline_router(memory=None, conversation_state=None):
    router = AIRouter.__new__(AIRouter)
    router.memory = memory
    router.conversation_state = conversation_state
    router.tool_executor = ToolExecutor()
    router.force_local_mode = False
    router.online_provider_available = True
    router.last_used_provider = None
    router._last_notified_route = None
    router._status_listeners = []
    router.providers = {}
    return router


def test_pytest_isolation_prevents_writing_to_production_database():
    """Verify tests write into isolated temp directories, never real database/."""
    real_db_dir = os.path.normcase(
        os.path.abspath(os.path.join(os.path.dirname(os.path.dirname(os.path.dirname(__file__))), "database"))
    )

    conv = ConversationMemory()
    assert not os.path.normcase(os.path.abspath(conv.file)).startswith(real_db_dir)

    kb = KnowledgeBase()
    assert not os.path.normcase(os.path.abspath(kb.db_path)).startswith(real_db_dir)

    state = ConversationState(ai_router=None, project_memory=None)
    assert not os.path.normcase(os.path.abspath(state.file_path)).startswith(real_db_dir)

    prof = ProfileMemory()
    assert not os.path.normcase(os.path.abspath(prof.file)).startswith(real_db_dir)


def test_analyze_drive_snapshot_and_storage_drilldown_and_list_recall(tmp_path):
    temp_dir = tmp_path / "UserTemp"
    temp_dir.mkdir()
    big_file = temp_dir / "installer_cache_bundle.tmp"
    big_file.write_bytes(b"x" * (2 * 1024 * 1024))

    info = inspect_storage_category(
        "User Temp",
        drive="C",
        home_dir=str(tmp_path),
        system_drive="C",
        temp_dir=str(temp_dir),
        local_appdata_dir=str(tmp_path / "LocalAppData"),
    )
    assert info["success"] is True
    assert info["category"] == "User Temp"
    assert info["file_count"] == 1
    assert "installer_cache_bundle.tmp" in info["summary"]
    assert "Read-only check" in info["summary"]
    assert big_file.exists()

    # Verify drive analysis snapshot preserves entities & list_result=True
    mem = Memory()
    drive_payload = {
        "success": True,
        "operation": "analyze_drive_storage",
        "drive": "C:",
        "safe_to_clean": [
            {"label": "User Temp", "path": str(temp_dir), "size_bytes": 2 * 1024 * 1024},
            {"label": "npm Cache", "path": str(tmp_path / "npm-cache"), "size_bytes": 512 * 1024},
        ],
        "large_folders": [{"name": "Downloads", "path": str(tmp_path / "Downloads"), "size_bytes": 1024}],
        "large_files": [],
        "large_downloads": [],
        "summary": "**Drive C: Usage**: 120.0 GB used / 476.0 GB total\n\n**Safe to Clean (Junk & Caches)**\n- User Temp: 2.0 MB",
    }
    snap = build_tool_result_snapshot("analyze_drive_storage", {"drive": "C"}, json.dumps(drive_payload), success=True)
    assert snap["list_result"] is True
    assert any(e["name"] == "User Temp" for e in snap["entities"])

    mem.conversation.save("analyse c drive", drive_payload["summary"], tool_results=[snap], intent="DETERMINISTIC")

    router = _make_offline_router(memory=mem)
    router.tool_executor = MagicMock()
    router.tool_executor.execute.return_value = json.dumps(info)

    # 1) "show that list again" must recall exact saved summary (not topic_stack)
    list_res = router._deterministic_route("show that list again")
    assert list_res is not None
    assert "User Temp: 2.0 MB" in list_res[0]

    # 2) Natural typo follow-up routes locally to inspect_storage_category
    drill = router._deterministic_route("whats that user temp....ahow details about that")
    assert drill is not None
    assert drill[1] == ["inspect_storage_category"]
    router.tool_executor.execute.assert_called_with("inspect_storage_category", {"category": "User Temp", "drive": "C"})

    # 3) "explain npm cache from that list" also routes locally
    router.tool_executor.execute.reset_mock()
    npm_drill = router._deterministic_route("explain npm cache from that list")
    assert npm_drill is not None
    assert npm_drill[1] == ["inspect_storage_category"]
    router.tool_executor.execute.assert_called_with("inspect_storage_category", {"category": "npm Cache", "drive": "C"})

    # 4) Weather/hardware temperature must NOT hijack into storage drill-down
    assert router._resolve_storage_category_drilldown("what is the weather temperature right now?") is None


def test_creator_identity_always_credits_vijay():
    builder = UnifiedMemoryContextBuilder(memory=Memory())
    for q in (
        "who created you?",
        "who made you",
        "who built you?",
        "who is your creator?",
        "who owns you?",
    ):
        assert builder.is_identity_question(q), f"Expected identity detection for: {q}"

    prompt = builder.build_prompt(
        "who created you?",
        intent_label="GENERAL_QUESTION",
        guidance=PersonalityEngine(builder.memory).get_fast_guidance("GENERAL_QUESTION"),
        personal_query=True,
    )
    assert "Vijay" in prompt
    assert "NOT separate AIs" in prompt
    assert "Vijay" in IdentityModel().describe_self()


def test_popout_parser_and_code_span_wrapping():
    assert parse_popout_box_request("show that list again in new chatbox") == (True, "show that list again")
    assert parse_popout_box_request("show this in a new box") == (True, "show this")
    assert parse_popout_box_request("analyse d drive in new box") == (True, "analyse d drive")
    assert parse_popout_box_request("how do i put a div in a new box in css?") == (False, "how do i put a div in a new box in css?")

    rendered, fmt = format_bubble_text(
        "`C:\\Users\\vijay\\Downloads\\very_long_installer_filename_version_123_windows_arm64_setup.exe`"
    )
    assert fmt == Qt.RichText
    assert "overflow-wrap: anywhere" in rendered
    assert "word-wrap: break-word" in rendered
    assert "<wbr>" in rendered

    bubble = MessageBubble(
        "File `C:\\Users\\vijay\\Downloads\\very_long_installer_filename_version_123_windows_arm64_setup.exe`",
        is_user=False,
    )
    assert bubble.text_label.maximumWidth() <= CHAT_WIDTH


def test_temp_chat_window_isolation_cascade_and_scoped_qa(tmp_path):
    ui_state_path = tmp_path / "ui_state.json"
    mem = Memory()
    mem.conversation.save("main question", "main answer")

    main_win = ChatWindow(brain=MagicMock(memory=mem), ui_state_file=str(ui_state_path))
    main_win.append_message("main question", is_user=True)
    main_win.append_message("main answer", is_user=False)

    # Create two simultaneous TempChatWindows
    temp1 = TempChatWindow(brain=MagicMock(memory=mem), title="Drive C: Scan", initial_body="User Temp: 20 MB")
    temp2 = TempChatWindow(brain=MagicMock(memory=mem), title="User Temp", initial_body="Temp details")

    # Distinct minimal visual appearance + flat close control (zero TEMP / Box badges)
    assert temp1.window_id != temp2.window_id
    assert not hasattr(temp1, "temp_badge")
    assert not hasattr(temp1, "temp_kind_label")
    assert temp1.temp_close_btn.text() == "✕"
    assert "rgba(255, 255, 255, 0.08)" in temp1.container.styleSheet()
    assert "rgba(139, 92, 246, 0.30)" in main_win.container.styleSheet()

    # Temp window never loads Main ConversationMemory[-1] or writes ui_state.json
    temp1._ensure_latest_exchange_loaded()
    temp1._save_interaction_state()
    assert not ui_state_path.exists()
    assert temp1.messages_layout.count() == 1

    # Scoped Q&A on temp1 does not touch Main ChatWindow
    submitted = []
    temp1.temp_message_sent.connect(lambda w, msg: submitted.append((w.window_id, msg)))
    temp1.input_field.setText("what is inside User Temp?")
    temp1.submit_message()
    assert submitted == [(temp1.window_id, "what is inside User Temp?")]
    assert main_win.messages_layout.count() == 2

    # Closing temp1 notifies closed signal without touching temp2 or main_win
    closed = []
    temp1.temp_closed.connect(lambda w: closed.append(w.window_id))
    temp1.close_temp_window()
    assert closed == [temp1.window_id]
    assert temp2.messages_layout.count() == 1
    assert main_win.messages_layout.count() == 2

    # Verify controller popout & temp delivery helpers cleanly
    ctrl = EchoUIController.__new__(EchoUIController)
    ctrl.chat = main_win
    ctrl.brain = MagicMock(memory=mem)
    ctrl.temp_windows = []

    w_a = ctrl.open_temp_chatbox({"title": "Box A", "body": "Body A"})
    w_b = ctrl.open_temp_chatbox({"title": "Box B", "body": "Body B"})
    assert len(ctrl.temp_windows) == 2
    assert (w_a.x(), w_a.y()) != (w_b.x(), w_b.y())

    w_a.close_temp_window()
    assert len(ctrl.temp_windows) == 1
    assert ctrl.temp_windows[0] is w_b
    w_b.close_temp_window()
