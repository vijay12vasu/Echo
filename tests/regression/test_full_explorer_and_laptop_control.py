"""Regression tests for Full File Explorer Access, Power/Settings Controls, and Live UI Fixes."""

import io
import json
import os
import zipfile
from unittest.mock import MagicMock, patch

from config.permissions import REQUIRES_CONFIRMATION
from brain.ai.router import AIRouter
from brain.ai.tool_executor import ToolExecutor
from brain.brain import Brain
from brain.memory.memory import Memory
from brain.memory.result_entities import build_tool_result_snapshot
from execution import files as files_mod
from execution import open_items as open_items_mod
from execution import windows_master as wm_mod
from execution.documents import SecureDocumentReader
from execution.storage_analyzer import inspect_storage_category
from interfaces.qt_chat import ChatWindow, TempChatWindow


def _make_router_with_executor(memory=None):
    router = AIRouter.__new__(AIRouter)
    router.memory = memory or Memory()
    router.conversation_state = None
    router.tool_executor = ToolExecutor()
    router.force_local_mode = False
    router.online_provider_available = True
    router.last_used_provider = None
    router._last_notified_route = None
    router._last_used_status = None
    router.last_used_status = None
    router.on_status = None
    router._status_listeners = []
    router.providers = {}
    return router


def _make_brain(mem=None):
    b = Brain.__new__(Brain)
    b.memory = mem or Memory()
    b.tool_executor = ToolExecutor()
    b.ai = _make_router_with_executor(b.memory)
    b.ai.tool_executor = b.tool_executor
    b.orchestrator = None
    b._pending_action = None
    b.conversation_state = None
    b.summarizer = None
    b.extractor = None
    return b


def test_open_that_path_opens_folder_directly_without_file_ambiguity(tmp_path):
    user_temp = tmp_path / "UserTemp"
    user_temp.mkdir()
    (user_temp / "a.tmp").write_bytes(b"a" * 2048)
    (user_temp / "b.tmp").write_bytes(b"b" * 4096)

    info = inspect_storage_category(
        "User Temp",
        drive="C",
        home_dir=str(tmp_path),
        system_drive="C",
        temp_dir=str(user_temp),
        local_appdata_dir=str(tmp_path / "LocalAppData"),
    )
    snap = build_tool_result_snapshot(
        "inspect_storage_category",
        {"category": "User Temp", "drive": "C"},
        json.dumps(info),
        success=True,
    )
    assert snap["primary_path"] == str(user_temp)
    assert snap["folder_path"] == str(user_temp)
    assert len(snap["entities"]) == 2

    brain = _make_brain()
    brain.memory.conversation.save("whats that user temp", info["summary"], tool_results=[snap], intent="DETERMINISTIC")

    launched = []
    with patch.object(
        open_items_mod,
        "_launch_explorer",
        side_effect=lambda path, select_file=False: launched.append((path, select_file)) or 101,
    ):
        for phrase in ("open that path", "open this folder", "open it in explorer"):
            reply = brain.think(phrase)
            assert "Which file do you mean" not in reply
            assert str(user_temp) in reply
            assert launched[-1] == (str(user_temp), False)


def test_rolling_tool_history_recalls_c_drive_after_drilldown(tmp_path):
    mem = Memory()
    c_scan = {
        "success": True,
        "operation": "analyze_drive_storage",
        "drive": "C:",
        "safe_to_clean": [{"label": "User Temp", "path": str(tmp_path), "size_bytes": 4096}],
        "large_folders": [],
        "large_files": [],
        "large_downloads": [],
        "summary": "**Drive C: Usage**: 120.0 GB used\n- User Temp: 4.0 KB",
    }
    snap_c = build_tool_result_snapshot("analyze_drive_storage", {"drive": "C"}, json.dumps(c_scan), success=True)
    mem.conversation.save("analyse c drive", c_scan["summary"], tool_results=[snap_c], intent="DETERMINISTIC")

    drill = {
        "success": True,
        "operation": "inspect_storage_category",
        "drive": "C:",
        "category": "User Temp",
        "path": str(tmp_path),
        "primary_path": str(tmp_path),
        "folder_path": str(tmp_path),
        "top_items": [],
        "summary": "**User Temp (4.0 KB)**",
    }
    snap_drill = build_tool_result_snapshot("inspect_storage_category", {"category": "User Temp", "drive": "C"}, json.dumps(drill), success=True)
    mem.conversation.save("whats that user temp", drill["summary"], tool_results=[snap_drill], intent="DETERMINISTIC")

    router = _make_router_with_executor(mem)
    assert len(mem.conversation.recent_tool_results(limit=5)) == 2

    res1 = router._deterministic_route("show that list of c drive")
    assert res1 is not None
    assert "Drive C: Usage" in res1[0]

    res2 = router._deterministic_route("i meant c drive")
    assert res2 is not None
    assert "Drive C: Usage" in res2[0]


def test_temp_chat_window_height_includes_header_so_top_bubble_is_not_clipped():
    mem = Memory()
    main_win = ChatWindow(brain=MagicMock(memory=mem))
    temp_win = TempChatWindow(brain=MagicMock(memory=mem), title="Drive C: Scan", initial_body="Line 1\nLine 2")
    temp_win.append_message("open that path", is_user=True)
    temp_win.append_message("Opened in File Explorer", is_user=False)

    # Temp header adds its height cleanly onto target height calculation
    assert not temp_win.temp_header.isHidden()
    assert temp_win._compute_target_height() >= main_win._compute_target_height()
    assert temp_win.messages_layout.contentsMargins().top() >= 6
    temp_win.close_temp_window()
    main_win.close()


def test_full_explorer_path_resolution_browse_search_zip_and_zipslip(tmp_path, monkeypatch):
    monkeypatch.setattr(files_mod, "_known_user_folder", lambda name: str(tmp_path / name))
    # Path resolution across natural Explorer phrases
    assert files_mod.resolve_user_path("in d drive\\Projects") == "D:\\Projects"
    assert files_mod.resolve_user_path("inside downloads").lower().endswith("downloads")
    assert os.path.isabs(files_mod.resolve_user_path("in user temp"))
    assert os.path.isabs(files_mod.resolve_user_path("appdata"))

    # Protected OS / Echo dirs blocked on write
    assert files_mod.is_protected_system_path(r"C:\Windows\System32\test.txt") is True

    # Browse + search anywhere (isolated in tmp_path)
    work = tmp_path / "ExplorerRoot"
    sub = work / "Docs"
    sub.mkdir(parents=True)
    (sub / "budget_2026.txt").write_text("income", encoding="utf-8")
    (sub / ".env").write_text("SECRET=123", encoding="utf-8")

    b_data = json.loads(files_mod.browse_folder(str(sub), sort_by="name", limit=20))
    assert b_data["success"] is True
    assert b_data["folder_path"] == str(sub)
    assert any(f["name"] == "budget_2026.txt" for f in b_data["files"])

    s_data = json.loads(files_mod.search_files_anywhere("budget", root=str(work), max_results=10))
    assert s_data["success"] is True
    assert any(m["name"] == "budget_2026.txt" for m in s_data["matches"])
    # Sensitive .env files are skipped from search results
    s_env = json.loads(files_mod.search_files_anywhere(".env", root=str(work), max_results=10))
    assert s_env["count"] == 0

    # Safe zip & unzip round-trip
    archive_path = tmp_path / "docs_backup.zip"
    z_res = json.loads(files_mod.zip_path(str(sub), str(archive_path)))
    assert z_res["success"] is True
    assert archive_path.is_file()

    extract_dir = tmp_path / "Extracted"
    u_res = json.loads(files_mod.unzip_archive(str(archive_path), str(extract_dir)))
    assert u_res["success"] is True
    assert (extract_dir / "Docs" / "budget_2026.txt").is_file()

    # Zip-Slip traversal MUST be rejected before extracting
    evil_zip = tmp_path / "evil.zip"
    with zipfile.ZipFile(evil_zip, "w") as zf:
        zf.writestr("../../escaped.txt", "pwned")
    bad_u = json.loads(files_mod.unzip_archive(str(evil_zip), str(tmp_path / "SafeOut")))
    assert bad_u["success"] is False
    assert "Zip-Slip" in bad_u["message"] or "traversal" in bad_u["message"].lower()

    # list_drives + open_in_explorer mocked cleanly
    drives_res = json.loads(wm_mod.list_drives())
    assert drives_res["success"] is True
    assert drives_res["count"] >= 1

    with patch.object(open_items_mod, "_launch_explorer", return_value=555) as mock_exp:
        exp_res = json.loads(open_items_mod.open_in_explorer(str(sub / "budget_2026.txt")))
        assert exp_res["success"] is True
        assert exp_res["select"] is True
        mock_exp.assert_called_once_with(os.path.realpath(str(sub / "budget_2026.txt")), select_file=True)

    # Document safety preserves D: allowance and blocks Windows/AppData/.env
    assert SecureDocumentReader._is_safe_path(r"D:\Work\notes.txt") is True
    assert SecureDocumentReader._is_safe_path(r"D:\Work\.env") is False
    assert SecureDocumentReader._is_safe_path(r"C:\Windows\win.ini") is False


def test_power_disambiguation_confirmation_gates_and_daily_controls():
    # Confirmation requirements
    for tool_name in ("shutdown_pc", "restart_pc", "empty_recycle_bin", "delete_file", "delete_folder"):
        assert tool_name in REQUIRES_CONFIRMATION

    router = _make_router_with_executor()

    # Critical Disambiguation: "restart echo" vs "restart my laptop"
    with patch("threading.Thread") as mock_thread:
        echo_res = router._deterministic_route("echo restart")
        assert echo_res == ("Got it! I'll restart now. See you in a moment.", ["restart_echo"])
        assert mock_thread.called

    with patch("subprocess.run") as mock_sub:
        laptop_res, tools = router._deterministic_route("restart my laptop")
        assert tools == ["restart_pc"]
        assert "confirm" in laptop_res.lower() or "restart_pc" in laptop_res.lower()
        # MUST NOT execute OS shutdown before confirmation!
        mock_sub.assert_not_called()

        # After explicit confirmation via ToolExecutor, command runs with shutdown /r
        pending = router.tool_executor.take_pending()
        assert pending is not None
        mock_sub.return_value = MagicMock(returncode=0, stdout="", stderr="")
        confirmed_out = router.tool_executor.run_pending(pending)
        assert json.loads(confirmed_out)["success"] is True
        mock_sub.assert_called_once_with(["shutdown", "/r", "/t", "0"], capture_output=True, text=True, check=False)

    # Shutdown requires confirmation too
    with patch("subprocess.run") as mock_sub:
        s_res, s_tools = router._deterministic_route("shut down my pc in 30 seconds")
        assert s_tools == ["shutdown_pc"]
        mock_sub.assert_not_called()
        p_s = router.tool_executor.take_pending()
        mock_sub.return_value = MagicMock(returncode=0, stdout="", stderr="")
        router.tool_executor.run_pending(p_s)
        mock_sub.assert_called_once_with(["shutdown", "/s", "/t", "30"], capture_output=True, text=True, check=False)

    # Empty recycle bin requires confirmation
    with patch.object(wm_mod.ctypes.windll.shell32, "SHEmptyRecycleBinW", return_value=0) as mock_bin:
        rb_res, rb_tools = router._deterministic_route("empty recycle bin")
        assert rb_tools == ["empty_recycle_bin"]
        mock_bin.assert_not_called()
        p_rb = router.tool_executor.take_pending()
        out_rb = json.loads(router.tool_executor.run_pending(p_rb))
        assert out_rb["success"] is True
        mock_bin.assert_called_once()

    # Non-destructive immediate controls (mocked OS calls!)
    with patch.object(wm_mod.ctypes.windll.user32, "LockWorkStation", return_value=1) as mock_lock:
        res, tools = router._deterministic_route("lock my laptop")
        assert tools == ["lock_screen"]
        assert "locked" in res.lower()
        mock_lock.assert_called_once()

    with patch.object(wm_mod.ctypes.windll.powrprof, "SetSuspendState", return_value=1) as mock_sleep:
        res, tools = router._deterministic_route("put laptop to sleep")
        assert tools == ["sleep_pc"]
        mock_sleep.assert_called_once_with(0, 0, 0)

    with patch.object(wm_mod.ctypes.windll.user32, "SendMessageW", return_value=0) as mock_disp:
        res, tools = router._deterministic_route("turn off display")
        assert tools == ["turn_off_display"]
        mock_disp.assert_called_once()

    with patch("subprocess.run", return_value=MagicMock(returncode=0, stdout="", stderr="")) as mock_cancel:
        res, tools = router._deterministic_route("cancel scheduled shutdown")
        assert tools == ["cancel_scheduled_power"]
        mock_cancel.assert_called_once_with(["shutdown", "/a"], capture_output=True, text=True, check=False)

    # Dark mode, media playback, settings pages, and brightness/volume controls
    with patch("winreg.CreateKeyEx") as mock_reg, patch("winreg.SetValueEx") as mock_set, \
         patch.object(wm_mod.ctypes.windll.user32, "SendMessageTimeoutW", return_value=1):
        mock_reg.return_value.__enter__ = lambda s: MagicMock()
        mock_reg.return_value.__exit__ = lambda s, *a: False
        res, tools = router._deterministic_route("enable dark mode")
        assert tools == ["set_dark_mode"]
        assert "dark mode" in res.lower()
        assert mock_set.call_count == 2

    with patch.object(wm_mod.ctypes.windll.user32, "keybd_event") as mock_key:
        res, tools = router._deterministic_route("next song")
        assert tools == ["media_control"]
        assert mock_key.call_count == 2

    with patch.object(wm_mod.ctypes.windll.shell32, "ShellExecuteW", return_value=42) as mock_sh:
        res, tools = router._deterministic_route("open battery settings")
        assert tools == ["open_windows_settings"]
        mock_sh.assert_called_once_with(None, "open", "ms-settings:batterysaver", None, None, 1)

    with patch.object(router, "_run_windows_tool", return_value="Screen brightness set to 100%.") as mock_rw:
        res, tools = router._deterministic_route("max brightness")
        assert tools == ["set_brightness"]
        mock_rw.assert_called_once_with("set_brightness", {"level": 100})
