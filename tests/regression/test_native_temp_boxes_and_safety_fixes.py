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
    assert parse_casual_box_request("create box") == 1
    assert parse_casual_box_request("create 3 box") == 3
    assert parse_casual_box_request("open 2 box") == 2
    assert parse_casual_box_request("open 2 new boxes") == 2
    assert parse_casual_box_request("make a temp box") == 1
    assert parse_casual_box_request("open a new tab") == 1
    assert parse_casual_box_request("open a new chrome tab") == 0
    assert parse_casual_box_request("create folder downloads") == 0

    assert parse_temp_box_leader_command("list open boxes") == {"action": "list"}
    assert parse_temp_box_leader_command("close all box") == {"action": "close_all"}
    assert parse_temp_box_leader_command("close all boxes") == {"action": "close_all"}
    assert parse_temp_box_leader_command("close box") == {"action": "close_one", "selector": "last"}
    assert parse_temp_box_leader_command("close box 2") == {"action": "close_one", "box_number": 2}
    assert parse_temp_box_leader_command("close the user temp box") == {"action": "close_one", "query": "user temp"}
    assert parse_temp_box_leader_command("close all chrome tabs") is None
    assert parse_temp_box_leader_command("close chrome tab") is None

    mem = Memory()
    main_win = ChatWindow(brain=MagicMock(memory=mem))
    ctrl = EchoUIController.__new__(EchoUIController)
    ctrl.chat = main_win
    ctrl.chat_state = ChatState.HIDDEN
    ctrl.brain = _make_brain_local(mem)
    ctrl.brain.think = MagicMock(side_effect=AssertionError("Brain.think must NOT be called for box controls!"))
    ctrl.brain.orchestrator = MagicMock()
    ctrl.temp_windows = []
    ctrl._next_box_number = 1
    ctrl.presence = MagicMock()
    ctrl.taskbar_bridge = MagicMock(is_available=True)
    ctrl._typing = False
    ctrl.bridge = MagicMock()

    # Secondary windows: minimal developer surface, zero TEMP/Box badges, flat X button, distinct from Main Echo
    w1 = ctrl.open_temp_chatbox({"title": "User Temp", "body": "Details"})
    spawned_blank = ctrl.create_blank_temp_boxes(2)
    assert len(ctrl.temp_windows) == 3
    w2, w3 = spawned_blank

    css = w1.container.styleSheet()
    assert "34, 211, 238" not in css
    assert "rgba(25, 25, 31, 242)" in css
    assert "rgba(255, 255, 255, 0.08)" in css
    assert "rgba(139, 92, 246, 0.30)" in main_win.container.styleSheet()
    assert "rgba(15, 15, 20, 248)" in main_win.container.styleSheet()
    assert not hasattr(w1, "temp_badge")
    assert not hasattr(w1, "temp_kind_label")
    assert not hasattr(w1, "temp_dot")
    assert w1.temp_header.height() == 28
    assert "border: none" in w1.temp_header.styleSheet()
    assert w1.temp_close_btn.text() == "✕"
    # Verify NO QLabel inside TempChatWindow header renders visible "TEMP" or "Box 1"
    from PySide6.QtWidgets import QLabel
    header_labels = [lbl.text() for lbl in w1.temp_header.findChildren(QLabel)]
    assert header_labels == []

    # Viewport top padding keeps user bubble unclipped below top strip
    w2.append_message("hello", is_user=True)
    assert w2.messages_layout.contentsMargins().top() >= 8

    # Unified Ctrl+Shift+Space toggle hides Main + all Temp boxes together, then restores them!
    ctrl.request_chat_show()
    assert ctrl.chat.isVisible() and w1.isVisible() and w2.isVisible() and w3.isVisible()
    ctrl.request_chat_toggle()  # hide all
    assert not ctrl.chat.isVisible() and not w1.isVisible() and not w2.isVisible() and not w3.isVisible()
    assert len(ctrl.temp_windows) == 3
    ctrl.request_chat_toggle()  # restore all
    assert ctrl.chat.isVisible() and w1.isVisible() and w2.isVisible() and w3.isVisible()

    # Clicking X on w2 permanently removes ONLY w2; hotkey only restores remaining boxes
    w2.close_temp_window()
    assert w2 not in ctrl.temp_windows
    assert len(ctrl.temp_windows) == 2
    ctrl.request_chat_toggle()  # hide remaining
    ctrl.request_chat_toggle()  # restore remaining
    assert w1.isVisible() and w3.isVisible() and not w2.isVisible()

    # Main Echo leader commands via handle_user_message (0 Brain/Orchestrator calls)
    ctrl.handle_user_message("list open boxes")
    list_reply = ctrl.bridge.response_signal.emit.call_args[0][0]
    assert "User Temp" in list_reply
    assert "Blank box" in list_reply

    ctrl.handle_user_message("close the user temp box")
    assert len(ctrl.temp_windows) == 1

    # "close all box" (singular!) closes remaining Echo box safely and never touches Brain/Chrome
    ctrl.handle_user_message("close all box")
    assert len(ctrl.temp_windows) == 0
    assert ctrl.bridge.response_signal.emit.call_args[0][0] == "Closed 1 box."

    # Closing when 0 boxes open still stays inside EchoUIController and reports cleanly
    ctrl.handle_user_message("close all box")
    assert ctrl.bridge.response_signal.emit.call_args[0][0] == "No extra boxes are open."
    ctrl.handle_user_message("close box")
    assert ctrl.bridge.response_signal.emit.call_args[0][0] == "No extra boxes are open."

    ctrl.brain.think.assert_not_called()
    ctrl.brain.orchestrator.execute.assert_not_called()
    main_win.close()


def test_flexible_casual_box_typos_and_direct_ui_dispatch():
    assert parse_casual_box_request("open new 3 box") == 3
    assert parse_casual_box_request("open 3 new boxes") == 3
    assert parse_casual_box_request("create box") == 1
    assert parse_casual_box_request("create 3 box") == 3
    assert parse_casual_box_request("open 2 box") == 2
    assert parse_casual_box_request("open one new echo chatboox") == 1
    assert parse_casual_box_request("create 2 temp box") == 2
    assert parse_casual_box_request("give me 2 boxes") == 2
    assert parse_casual_box_request("open another echo box") == 1
    assert parse_casual_box_request("open a new chrome tab") == 0

    mem = Memory()
    main_win = ChatWindow(brain=MagicMock(memory=mem))
    ctrl = EchoUIController.__new__(EchoUIController)
    ctrl.chat = main_win
    ctrl.chat_state = ChatState.VISIBLE
    ctrl.brain = _make_brain_local(mem)
    ctrl.brain.think = MagicMock(side_effect=AssertionError("Brain.think must NOT be called for box creation!"))
    ctrl.brain.orchestrator = MagicMock()
    ctrl.temp_windows = []
    ctrl._next_box_number = 1
    ctrl.bridge = MagicMock()
    ctrl.bridge.response_signal = MagicMock()

    # Dispatch "create box" -> synchronously creates 1 visible TempChatWindow
    ctrl.handle_user_message("create box")
    assert len(ctrl.temp_windows) == 1
    assert ctrl.temp_windows[0].isVisible()

    # Dispatch "create 3 box" -> synchronously creates & shows 3 visible TempChatWindows
    ctrl.handle_user_message("create 3 box")
    assert len(ctrl.temp_windows) == 4
    assert all(w.isVisible() for w in ctrl.temp_windows)

    # Dispatch "open 2 box" and "open new 3 box"
    ctrl.handle_user_message("open 2 box")
    assert len(ctrl.temp_windows) == 6
    ctrl.handle_user_message("open new 3 box")
    assert len(ctrl.temp_windows) == 9
    ctrl.handle_user_message("open one new echo chatboox")
    assert len(ctrl.temp_windows) == 10

    ctrl.brain.think.assert_not_called()
    ctrl.brain.orchestrator.execute.assert_not_called()

    # Dispatch "close all boxes" -> permanently closes all 10 synchronously without touching Brain/Chrome
    ctrl.handle_user_message("close all boxes")
    assert len(ctrl.temp_windows) == 0
    assert ctrl.bridge.response_signal.emit.call_args[0][0] == "Closed 10 boxes."
    ctrl.brain.think.assert_not_called()
    ctrl.brain.orchestrator.execute.assert_not_called()
    main_win.close()


def test_task_failure_updates_bubble_and_why_failed_memory():
    from interfaces.qt_app import BrainBridge

    mem = Memory()
    mem.conversation.save("earlier docker chat", "Docker runs containers.")
    brain = _make_brain_local(mem)

    main_win = ChatWindow(brain=brain)
    main_win.append_message("open 3 box", is_user=True)
    main_win.append_message("🔄 Echo is working on your task...", is_user=False)

    bridge = BrainBridge(main_win)
    bridge.task_failure_handler = lambda task, err, tid="": mem.conversation.record_task_failure(task, err, task_id=tid)

    bridge._on_progress({
        "event": "task_failed",
        "task_id": "t-123",
        "task": "open 3 box",
        "error": "Couldn't find '3 box' installed.",
    })

    # Bubble should now reflect failure instead of staying stuck on "working on your task..."
    assert main_win._last_assistant_bubble is not None
    assert "working on your task" not in main_win._last_assistant_bubble._text.lower()
    assert "Couldn't find '3 box' installed." in main_win._last_assistant_bubble._text

    # Asking "why failed?" deterministically recalls the actual task error
    why_reply = brain.think("why failed?")
    assert "Couldn't find '3 box' installed." in why_reply
    assert "Docker" not in why_reply
    main_win.close()


def test_typo_tolerant_pending_confirmation_cancellation():
    for phrase in ("no nneed", "no need", "noo", "dontt"):
        brain = _make_brain_local()
        with patch("subprocess.run") as mock_sub:
            prompt = brain.think("restart my laptop")
            assert "Confirm restarting your laptop?" in prompt
            assert brain._pending_action is not None

            reply = brain.think(phrase)
            assert "Cancelled restarting your laptop" in reply
            assert brain._pending_action is None
            mock_sub.assert_not_called()


def test_instant_remove_unused_and_active_echo_boxes_with_disk_delete_safety(tmp_path):
    assert parse_temp_box_leader_command("delete unused echochats") == {"action": "close_unused"}
    assert parse_temp_box_leader_command("remove unused chatboxs") == {"action": "close_unused"}
    assert parse_temp_box_leader_command("close unused boxes") == {"action": "close_unused"}
    assert parse_temp_box_leader_command("clear empty echo boxes") == {"action": "close_unused"}
    assert parse_temp_box_leader_command("remove blank chatbox") == {"action": "close_unused"}
    assert parse_temp_box_leader_command("remove echo chatbox") == {"action": "close_one", "selector": "last"}
    assert parse_temp_box_leader_command("delete all echochats") == {"action": "close_all"}
    assert parse_temp_box_leader_command("remove all chatboxs") == {"action": "close_all"}
    assert parse_temp_box_leader_command("delete box 2") == {"action": "close_one", "box_number": 2}
    # Disk deletes must NEVER be hijacked
    assert parse_temp_box_leader_command("delete folder unused_notes") is None
    assert parse_temp_box_leader_command("delete report.pdf") is None
    assert parse_temp_box_leader_command("remove file notes.txt") is None

    mem = Memory()
    main_win = ChatWindow(brain=MagicMock(memory=mem))
    ctrl = EchoUIController.__new__(EchoUIController)
    ctrl.chat = main_win
    ctrl.chat_state = ChatState.VISIBLE
    ctrl.brain = _make_brain_local(mem)
    ctrl.brain.think = MagicMock(side_effect=AssertionError("Brain.think must NOT be called for box removal!"))
    ctrl.brain.orchestrator = MagicMock()
    ctrl.temp_windows = []
    ctrl._next_box_number = 1
    ctrl.bridge = MagicMock()
    ctrl.bridge.response_signal = MagicMock()

    # 1) Create 3 blank boxes -> "delete unused echochats" closes all 3 immediately with 0 confirmation
    ctrl.handle_user_message("create 3 box")
    assert len(ctrl.temp_windows) == 3
    ctrl.handle_user_message("delete unused echochats")
    assert len(ctrl.temp_windows) == 0
    assert ctrl.bridge.response_signal.emit.call_args[0][0] == "Closed 3 unused boxes."

    # 2) Mix 1 used box (has a message) and 2 blank boxes -> "remove unused chatboxs" closes ONLY the 2 blank boxes
    ctrl.handle_user_message("create 3 box")
    assert len(ctrl.temp_windows) == 3
    active_box = ctrl.temp_windows[0]
    active_box.append_message("keep me open", is_user=True)
    assert active_box.is_unused() is False
    assert ctrl.temp_windows[1].is_unused() is True
    assert ctrl.temp_windows[2].is_unused() is True

    ctrl.handle_user_message("remove unused chatboxs")
    assert len(ctrl.temp_windows) == 1
    assert ctrl.temp_windows[0] is active_box
    assert ctrl.bridge.response_signal.emit.call_args[0][0] == "Closed 2 unused boxes."

    # 3) "remove echo chatbox" closes the remaining active box immediately without confirmation
    ctrl.handle_user_message("remove echo chatbox")
    assert len(ctrl.temp_windows) == 0

    # 4) "delete all echochats" also works synchronously with 0 confirmation
    ctrl.handle_user_message("create 2 box")
    ctrl.temp_windows[0].append_message("msg", is_user=True)
    ctrl.handle_user_message("delete all echochats")
    assert len(ctrl.temp_windows) == 0
    assert ctrl.bridge.response_signal.emit.call_args[0][0] == "Closed 2 boxes."

    ctrl.brain.think.assert_not_called()
    ctrl.brain.orchestrator.execute.assert_not_called()
    main_win.close()

    # 5) Real disk delete "delete folder unused_notes" STILL goes through ToolExecutor confirmation!
    real_brain = _make_brain_local(Memory())
    unused_folder = tmp_path / "unused_notes"
    unused_folder.mkdir()
    del_reply, del_tools = real_brain.ai._deterministic_route(f"delete folder {unused_folder}")
    assert del_tools in (["delete_folder"], ["delete_file"])
    assert "confirmation required" in del_reply.lower()
    assert real_brain.tool_executor.pending_action is not None
    assert unused_folder.exists()
