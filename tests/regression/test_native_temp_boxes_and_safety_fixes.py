"""Regression tests for Native Pro TempChatWindow, Safety Fixes, Hotkey Sync, and Leader Controls."""

import json
import os
from unittest.mock import MagicMock, patch

from config.permissions import REQUIRES_CONFIRMATION
from brain.ai.router import (
    AIRouter,
    parse_casual_box_request,
    parse_temp_box_leader_command,
)
from brain.ai.tool_executor import ToolExecutor
from brain.brain import Brain
from brain.memory.memory import Memory
from brain.memory.result_entities import build_tool_result_snapshot
from execution import files as files_mod
from execution import open_items as open_items_mod
from execution.storage_analyzer import clear_storage_category, inspect_storage_category
from interfaces.qt_app import ChatState, EchoUIController, HotkeyBridge
from interfaces.qt_chat import ChatWindow, TempChatWindow


def _make_brain_local(mem=None):
    b = Brain.__new__(Brain)
    b.memory = mem or Memory()
    b.tool_executor = ToolExecutor()
    router = AIRouter.__new__(AIRouter)
    router.memory = b.memory
    router.conversation_state = None
    router.tool_executor = b.tool_executor
    router.force_local_mode = False
    router.online_provider_available = True
    router.last_used_provider = None
    router._last_notified_route = None
    router._last_used_status = None
    router.last_used_status = None
    router.on_status = None
    router._status_listeners = []
    router.providers = {}
    b.ai = router
    b.orchestrator = None
    b._pending_action = None
    b.conversation_state = None
    b.summarizer = None
    b.extractor = None
    # Guard against accidental cloud fallbacks in unit/regression tests
    b.ai.generate_with_tools = MagicMock(side_effect=AssertionError("Cloud/LLM call must NOT happen!"))
    return b


def test_delete_all_after_user_temp_requires_confirmation_and_deletes_safely(tmp_path):
    assert "clear_storage_category" in REQUIRES_CONFIRMATION

    temp_dir = tmp_path / "UserTemp"
    temp_dir.mkdir()
    junk1 = temp_dir / "old_installer.tmp"
    junk2 = temp_dir / "cache_blob.dat"
    sub = temp_dir / "sub_cache"
    sub.mkdir()
    junk3 = sub / "nested.tmp"
    junk1.write_bytes(b"a" * 1024)
    junk2.write_bytes(b"b" * 2048)
    junk3.write_bytes(b"c" * 512)

    # Protected folder outside allowlist must be refused
    refused = clear_storage_category("Downloads", drive="C", home_dir=str(tmp_path), temp_dir=str(temp_dir))
    assert refused["success"] is False
    assert refused["error_category"] == "not_allowlisted"

    # Simulate inspecting User Temp first
    info = inspect_storage_category("User Temp", drive="C", home_dir=str(tmp_path), temp_dir=str(temp_dir))
    snap = build_tool_result_snapshot("inspect_storage_category", {"category": "User Temp", "drive": "C"}, json.dumps(info), success=True)

    brain = _make_brain_local()
    brain.memory.conversation.save("whats that user temp", info["summary"], tool_results=[snap], intent="DETERMINISTIC")

    # 1) "then oki delete all" must pause for confirmation cleanly without calling Groq/LLM or deleting disk!
    reply = brain.think("then oki delete all")
    assert brain._pending_action is not None
    assert brain._pending_action["name"] == "clear_storage_category"
    assert "Confirm clearing User Temp" in reply
    assert junk1.exists() and junk2.exists() and junk3.exists()

    # 2) Direct isolated clear_storage_category removes files & skips simulated locked file cleanly
    real_unlink = os.unlink

    def selective_unlink(p):
        if os.path.basename(p) == "cache_blob.dat":
            raise PermissionError("Locked by running process")
        return real_unlink(p)

    with patch("os.unlink", side_effect=selective_unlink):
        res = clear_storage_category("User Temp", drive="C", home_dir=str(tmp_path), temp_dir=str(temp_dir))
    assert res["success"] is True
    assert res["deleted_count"] == 2
    assert res["skipped_locked_count"] == 1
    assert not junk1.exists()
    assert junk2.exists()
    assert not junk3.exists()


def test_open_downloads_after_list_drives_opens_real_downloads_folder(tmp_path, monkeypatch):
    downloads_dir = tmp_path / "Downloads"
    downloads_dir.mkdir()
    monkeypatch.setattr(files_mod, "_known_user_folder", lambda name: str(tmp_path / name))

    brain = _make_brain_local()
    drives_snap = build_tool_result_snapshot(
        "list_drives",
        {},
        json.dumps({"success": True, "operation": "list_drives", "drives": [{"drive": "D:", "path": "D:\\"}]}),
        success=True,
    )
    brain.memory.conversation.save("list my drives", "Mounted drives: C:, D:", tool_results=[drives_snap], intent="DETERMINISTIC")

    launched = []
    with patch.object(open_items_mod, "_launch_explorer", side_effect=lambda path, select_file=False: launched.append((path, select_file)) or 42):
        reply = brain.think("open downloads folder")
        assert str(downloads_dir) in reply
        assert launched[-1] == (os.path.realpath(str(downloads_dir)), False)

        launched.clear()
        reply2 = brain.think("open downloads")
        assert str(downloads_dir) in reply2
        assert launched[-1] == (os.path.realpath(str(downloads_dir)), False)


def test_casual_confirmation_cancellations_clear_pending_without_llm():
    for cancel_phrase in ("umm dont do", "dont do it", "nah", "never mind"):
        brain = _make_brain_local()
        with patch("subprocess.run") as mock_sub:
            prompt = brain.think("restart my laptop")
            assert "Confirm restarting your laptop?" in prompt
            assert "yes" in prompt.lower()
            assert brain._pending_action is not None
            mock_sub.assert_not_called()

            cancel_reply = brain.think(cancel_phrase)
            assert "Cancelled restarting your laptop" in cancel_reply
            assert brain._pending_action is None
            mock_sub.assert_not_called()


def test_native_pro_temp_ui_casual_boxes_unified_hotkey_and_leader_controls():
    assert parse_casual_box_request("create a new box") == 1
    assert parse_casual_box_request("open 2 new boxes") == 2
    assert parse_casual_box_request("make a temp box") == 1
    assert parse_casual_box_request("open a new tab") == 1
    assert parse_casual_box_request("open a new tab in chrome") == 0

    assert parse_temp_box_leader_command("list open boxes") == {"action": "list"}
    assert parse_temp_box_leader_command("close all tabs") == {"action": "close_all"}
    assert parse_temp_box_leader_command("close box 2") == {"action": "close_one", "box_number": 2}
    assert parse_temp_box_leader_command("close the user temp box") == {"action": "close_one", "query": "user temp"}

    mem = Memory()
    main_win = ChatWindow(brain=MagicMock(memory=mem))
    ctrl = EchoUIController.__new__(EchoUIController)
    ctrl.chat = main_win
    ctrl.chat_state = ChatState.HIDDEN
    ctrl.brain = MagicMock(memory=mem)
    ctrl.temp_windows = []
    ctrl._next_box_number = 1
    ctrl.presence = MagicMock()
    ctrl.taskbar_bridge = MagicMock(is_available=True)
    ctrl._typing = False
    ctrl.bridge = MagicMock()

    # Casual creation spawns numbered native pro windows (zero cyan border, flat close, hairline divider)
    w1 = ctrl.open_temp_chatbox({"title": "User Temp", "body": "Details"})
    spawned_blank = ctrl.create_blank_temp_boxes(2)
    assert len(ctrl.temp_windows) == 3
    w2, w3 = spawned_blank

    css = w1.container.styleSheet()
    assert "34, 211, 238" not in css
    assert "rgba(20, 20, 24, 246)" in css
    assert "rgba(255, 255, 255, 0.11)" in css
    assert "border-radius: 12px" in css
    assert w1.temp_header.height() == 36
    assert "rgba(255, 255, 255, 0.07)" in w1.temp_header.styleSheet()
    assert w1.temp_badge.text() == "Box 1 • User Temp"
    assert w1.temp_kind_label.text() == "TEMP"
    assert w2.temp_badge.text() == "Box 2"
    assert w3.temp_badge.text() == "Box 3"

    # Viewport top padding keeps user bubble unclipped below divider
    w2.append_message("hello", is_user=True)
    assert w2.messages_layout.contentsMargins().top() >= 12

    # Unified Ctrl+Shift+Space toggle hides Main + all Temp boxes together, then restores them!
    ctrl.request_chat_show()
    assert ctrl.chat.isVisible() and w1.isVisible() and w2.isVisible() and w3.isVisible()
    ctrl.request_chat_toggle()  # hide all
    assert not ctrl.chat.isVisible() and not w1.isVisible() and not w2.isVisible() and not w3.isVisible()
    assert len(ctrl.temp_windows) == 3
    ctrl.request_chat_toggle()  # restore all
    assert ctrl.chat.isVisible() and w1.isVisible() and w2.isVisible() and w3.isVisible()

    # Clicking X on Box 2 permanently removes ONLY Box 2; hotkey only restores remaining boxes
    w2.close_temp_window()
    assert w2 not in ctrl.temp_windows
    assert len(ctrl.temp_windows) == 2
    ctrl.request_chat_toggle()  # hide remaining
    ctrl.request_chat_toggle()  # restore remaining
    assert w1.isVisible() and w3.isVisible() and not w2.isVisible()

    # Main Echo leader commands: list, close by name, close all
    list_reply = ctrl.execute_temp_leader_command(parse_temp_box_leader_command("list open boxes"))
    assert "Box 1 • User Temp" in list_reply
    assert "Box 3" in list_reply

    close_named = ctrl.execute_temp_leader_command(parse_temp_box_leader_command("close the user temp box"))
    assert "Box 1 • User Temp" in close_named
    assert len(ctrl.temp_windows) == 1

    close_all = ctrl.execute_temp_leader_command(parse_temp_box_leader_command("close all tabs"))
    assert "Closed 1 temporary chatbox" in close_all
    assert len(ctrl.temp_windows) == 0

    main_win.close()
