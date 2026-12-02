import inspect
import json
import os
import subprocess
from unittest.mock import patch

import psutil
import pytest

from brain.ai.registry import CapabilityRegistry
from brain.ai.tools import CANONICAL_TOOL_SCHEMAS, TOOL_FUNCTIONS
from brain.ai.tool_executor import ToolExecutor
from brain.planner.executor import TaskExecutor
from execution import files
from execution import windows_master as wm


def test_drive_info_uses_actual_usage_and_canonical_schema():
    class Usage:
        total, used, free, percent = 1000, 700, 300, 70.0

    with patch.object(wm.psutil, "disk_usage", return_value=Usage()) as disk_usage:
        result = json.loads(wm.get_drive_info("C:"))
    disk_usage.assert_called_once_with("C:\\")
    assert result["success"] is True
    assert (result["total_bytes"], result["used_bytes"], result["free_bytes"]) == (1000, 700, 300)
    assert "get_drive_info" in TOOL_FUNCTIONS


def test_directory_listing_and_explicit_search_distinguish_missing(tmp_path):
    (tmp_path / "one.pdf").write_text("x")
    (tmp_path / "folder").mkdir()
    assert "one.pdf" in files.list_directory(str(tmp_path))
    assert "one.pdf" in files.search_files(str(tmp_path), ".pdf")
    assert "does not exist" in files.search_files(str(tmp_path / "missing"), ".pdf")
    empty = tmp_path / "empty"
    empty.mkdir()
    assert "no files matched" in files.search_files(str(empty), ".pdf")


def test_bounded_pdf_search_and_largest_files(tmp_path):
    (tmp_path / "small.pdf").write_bytes(b"1")
    (tmp_path / "large.pdf").write_bytes(b"12345")
    sub = tmp_path / "sub"
    sub.mkdir()
    (sub / "medium.pdf").write_bytes(b"123")
    largest = json.loads(wm.find_largest_files(str(tmp_path), limit=2))
    assert [item["name"] for item in largest["files"]] == ["large.pdf", "medium.pdf"]
    search = json.loads(wm.search_files_by_extension(str(tmp_path), ".pdf"))
    assert search["match_count"] == 3
    missing = json.loads(wm.search_files_by_extension(str(tmp_path / "nope"), ".pdf"))
    assert missing["error_category"] == "directory_not_found"


def test_largest_search_skips_symlinked_directories(tmp_path):
    outer = tmp_path / "outer"
    outer.mkdir()
    (outer / "file.bin").write_bytes(b"1234")
    link = tmp_path / "loop"
    try:
        link.symlink_to(tmp_path, target_is_directory=True)
    except (OSError, NotImplementedError):
        pytest.skip("Symlink creation is not available in this environment")
    result = json.loads(wm.find_largest_files(str(tmp_path)))
    assert any(entry["name"] == "file.bin" for entry in result["files"])
    assert result["files_examined"] < 10


def test_special_folder_aliases_and_traversal(monkeypatch, tmp_path):
    monkeypatch.setattr(files, "_known_user_folder", lambda folder: str(tmp_path / folder))
    assert files.resolve_user_path("Downloads") == os.path.abspath(str(tmp_path / "Downloads"))
    assert files.resolve_user_path("Desktop\\EchoTest") == os.path.abspath(str(tmp_path / "Desktop" / "EchoTest"))
    assert files.resolve_user_path("Documents\\EchoTest") == os.path.abspath(str(tmp_path / "Documents" / "EchoTest"))
    assert files.resolve_user_path("Music\\song.mp3") == os.path.abspath(str(tmp_path / "Music" / "song.mp3"))
    with pytest.raises(ValueError, match="traversal"):
        files.resolve_user_path("Desktop\\..\\outside")


def test_task_executor_verification_resolves_logical_user_folder_paths(monkeypatch, tmp_path):
    monkeypatch.setattr(files, "_known_user_folder", lambda folder: str(tmp_path / folder))
    desktop = tmp_path / "Desktop"
    desktop.mkdir()
    source = desktop / "EchoTest.txt"
    source.write_text("test", encoding="utf-8")
    destination = tmp_path / "Downloads" / "EchoTest.txt"
    destination.parent.mkdir()
    destination.write_text("test", encoding="utf-8")
    renamed = desktop / "EchoRenamed.txt"
    renamed.write_text("test", encoding="utf-8")

    executor = TaskExecutor(ToolExecutor(), None)
    assert executor.verify_action("write_file", {"path": r"Desktop\EchoTest.txt"}, "", {}, {})[0]
    assert executor.verify_action("copy_file", {"destination": r"Downloads\EchoTest.txt"}, "", {}, {})[0]
    source.unlink()
    assert executor.verify_action(
        "rename_file",
        {"old_path": r"Desktop\EchoTest.txt", "new_path": r"Desktop\EchoRenamed.txt"},
        "", {}, {},
    )[0]


def test_port_usage_reads_local_connections_without_network_probe(monkeypatch):
    from types import SimpleNamespace

    connection = SimpleNamespace(
        laddr=SimpleNamespace(ip="127.0.0.1", port=8080),
        raddr=(), pid=4321, type=1, status="LISTEN",
    )
    monkeypatch.setattr(wm.psutil, "net_connections", lambda kind: [connection])
    monkeypatch.setattr(wm.psutil, "Process", lambda pid: SimpleNamespace(name=lambda: "echo-test.exe"))

    result = json.loads(wm.get_port_usage(8080))

    assert result["success"] is True
    assert result["connectivity_tested"] is False
    assert result["connections"][0]["pid"] == 4321
    assert result["connections"][0]["name"] == "echo-test.exe"


def test_create_and_delete_flow_requires_confirmation_and_verifies(tmp_path):
    target = tmp_path / "EchoTest"
    assert "verified" in files.create_folder(str(target))
    assert target.is_dir()
    executor = ToolExecutor()
    proposal = executor.execute_action("delete_folder", {"path": str(target)})
    assert proposal.requires_confirmation
    assert target.exists()
    assert str(target) in proposal.result
    completed = executor.run_pending_action(executor.take_pending())
    assert completed.success
    assert not target.exists()


def test_copy_move_rename_use_temp_paths_and_verify(tmp_path):
    source = tmp_path / "source.txt"
    source.write_text("safe test data")
    copied = tmp_path / "copied.txt"
    moved = tmp_path / "moved.txt"
    renamed = tmp_path / "renamed.txt"
    assert "Successfully copied" in files.copy_file(str(source), str(copied))
    assert copied.read_text() == "safe test data"
    assert "Successfully moved" in files.move_file(str(copied), str(moved))
    assert moved.exists() and not copied.exists()
    assert "Successfully renamed" in files.rename_file(str(moved), str(renamed))
    assert renamed.exists() and not moved.exists()


def test_delete_can_only_run_after_gateway_confirmation():
    executor = ToolExecutor()
    result = executor.execute_action("delete_folder", {"path": "C:\\Temp\\EchoTest"})
    assert result.requires_confirmation
    assert executor.take_pending()["name"] == "delete_folder"


def test_deterministic_delete_route_hands_off_to_confirmation_gateway(tmp_path):
    from brain.ai.router import AIRouter

    target = tmp_path / "EchoTest"
    target.mkdir()
    router = AIRouter.__new__(AIRouter)
    router.tool_executor = ToolExecutor()
    result = router._deterministic_route(f"Delete {target}")
    assert result[1] == ["delete_folder"]
    assert "Confirmation required" in result[0]
    assert target.exists()
    proposal = router.tool_executor.take_pending()
    assert proposal["arguments"]["path"] == str(target)
    finished = router.tool_executor.run_pending_action(proposal)
    assert finished.success
    assert not target.exists()


def test_process_listing_returns_actual_sorted_process_data():
    result = json.loads(wm.get_top_memory_processes(limit=5))
    processes = result["processes"]
    assert processes
    assert all("pid" in proc and "memory_bytes" in proc and proc["memory_bytes"] >= 0 for proc in processes)
    assert [p["memory_bytes"] for p in processes] == sorted(
        [p["memory_bytes"] for p in processes], reverse=True
    )


def test_network_information_is_local_and_permission_errors_are_reported(monkeypatch, tmp_path):
    from execution.system import get_network_info

    assert "Network Interfaces:" in get_network_info()
    monkeypatch.setattr(files.os, "listdir", lambda _path: (_ for _ in ()).throw(PermissionError("denied")))
    result = files.list_directory(str(tmp_path))
    assert "denied" in result


def test_recursive_search_reports_inaccessible_entries(monkeypatch, tmp_path):
    original_scandir = wm.os.scandir

    def restricted(path):
        if os.path.abspath(path) == os.path.abspath(str(tmp_path)):
            raise PermissionError("denied")
        return original_scandir(path)

    monkeypatch.setattr(wm.os, "scandir", restricted)
    result = json.loads(wm.search_files_by_extension(str(tmp_path), ".pdf"))
    assert result["inaccessible_entries"] == 1
    assert result["match_count"] == 0


def test_wifi_read_uses_local_commands_only(monkeypatch):
    calls = []

    class Addr:
        def __init__(self, family, address):
            self.family, self.address = family, address

    monkeypatch.setattr(wm.os, "name", "nt")
    monkeypatch.setattr(wm.psutil, "net_if_addrs", lambda: {"Wi-Fi": [Addr(2, "192.0.2.3")]})
    monkeypatch.setattr(wm.psutil, "net_if_stats", lambda: {"Wi-Fi": type("S", (), {"isup": True})()})

    def run(args, **kwargs):
        calls.append(args)
        if args[0] == "netsh":
            return subprocess.CompletedProcess(args, 0, "    State : connected\n    SSID : Example\n    Signal : 88%\n", "")
        return subprocess.CompletedProcess(args, 0, "   Default Gateway . . . : 192.0.2.1\n   DNS Servers . . . : 192.0.2.53\n", "")

    monkeypatch.setattr(wm.subprocess, "run", run)
    result = json.loads(wm.get_wifi_info())
    assert result["ssid"] == "Example"
    assert result["state"] == "connected"
    assert calls == [["netsh", "wlan", "show", "interfaces"], ["ipconfig", "/all"]]
    assert all(call[0] in {"netsh", "ipconfig"} for call in calls)


def test_local_windows_tools_do_not_need_connectivity(monkeypatch, tmp_path):
    monkeypatch.setattr("socket.create_connection", lambda *args, **kwargs: (_ for _ in ()).throw(AssertionError("network access")))
    (tmp_path / "local.txt").write_text("offline")
    assert "local.txt" in files.list_directory(str(tmp_path))
    assert json.loads(wm.find_largest_files(str(tmp_path)))["success"]


def test_new_tool_schemas_match_callable_signatures_and_selection():
    names = {"get_drive_info", "find_largest_files", "search_files_by_extension",
             "get_top_memory_processes", "get_wifi_info"}
    schemas = {schema["function"]["name"]: schema["function"]["parameters"] for schema in CANONICAL_TOOL_SCHEMAS}
    for name in names:
        assert name in TOOL_FUNCTIONS and name in schemas
        signature = inspect.signature(TOOL_FUNCTIONS[name])
        schema = schemas[name]
        assert set(signature.parameters) == set(schema["properties"])
        required = {key for key, param in signature.parameters.items() if param.default is inspect.Parameter.empty}
        assert required == set(schema.get("required", []))
    selected = CapabilityRegistry().select_capabilities_for_task("Show my C drive storage", is_offline=True)
    tools = {tool.__name__ for tool in CapabilityRegistry().get_tools_for_capabilities(selected)}
    assert "get_drive_info" in tools


@pytest.mark.parametrize(("prompt", "tool", "expected"), [
    ("Show my C drive storage.", "get_drive_info", {"drive": "C:"}),
    ("Find the 10 largest files in my Downloads folder.", "find_largest_files", {"directory": "Downloads", "limit": 10}),
    ("Show me the files on my Desktop.", "list_directory", {"path": "Desktop"}),
    ("What processes are using the most RAM?", "get_top_memory_processes", {"limit": 10}),
    ("Show my Wi-Fi configuration.", "get_wifi_info", {}),
    (r"Find all PDF files in D:\PROJECTS###.", "search_files_by_extension", {"directory": r"D:\PROJECTS###", "extension": ".pdf"}),
    ("Create a folder called EchoTest on my Desktop.", "create_folder", {"path": "Desktop\\EchoTest"}),
    ("Delete EchoTest.", "delete_folder", {"path": "Desktop\\EchoTest"}),
])
def test_windows_natural_requests_select_the_approved_local_tool(prompt, tool, expected):
    from brain.ai.router import AIRouter

    class Executor:
        def __init__(self):
            self.calls = []

        def execute(self, name, arguments):
            self.calls.append((name, arguments))
            return "Contents of Desktop:"

    router = AIRouter.__new__(AIRouter)
    router.tool_executor = Executor()
    route_result = router._deterministic_route(prompt)
    assert route_result is not None
    assert route_result[1] == [tool]
    assert router.tool_executor.calls == [(tool, expected)]


def test_context_does_not_attach_old_task_to_independent_fact_question():
    from brain.cognition.context_analyzer import ContextAnalyzer

    class Memory:
        tasks = type("Tasks", (), {"get_summary": lambda self: None})()
        knowledge = type("Knowledge", (), {"search_experiences": lambda *args, **kwargs: []})()

        def recent_conversation(self):
            return [{"user": "Search YouTube for food", "assistant": "Awaiting confirmation for YouTube search"}]

    analyzer = ContextAnalyzer.__new__(ContextAnalyzer)
    analyzer.memory = Memory()
    analyzer.kb = type("KB", (), {"search_conversations": lambda *args, **kwargs: []})()
    analyzer.conversation_state = type("State", (), {"get_context": lambda self: {"current_task": "YouTube search"}})()
    result = analyzer.analyze("What is Python?")
    assert result["intent"] == "INDEPENDENT_REQUEST"
    assert "YouTube" not in result["history_context"]
    assert "YouTube" not in result["situational_context"]


def test_context_keeps_referent_for_delete_it_continuation():
    from brain.cognition.context_analyzer import ContextAnalyzer

    class Memory:
        tasks = type("Tasks", (), {"get_summary": lambda self: None})()
        knowledge = type("Knowledge", (), {"search_experiences": lambda *args, **kwargs: []})()

        def recent_conversation(self):
            return [{"user": "Create EchoTest on Desktop", "assistant": "Created Desktop\\EchoTest"}]

    analyzer = ContextAnalyzer.__new__(ContextAnalyzer)
    analyzer.memory = Memory()
    analyzer.kb = type("KB", (), {"search_conversations": lambda *args, **kwargs: []})()
    analyzer.conversation_state = type("State", (), {"get_context": lambda self: {"last_result": "Created Desktop\\EchoTest"}})()
    result = analyzer.analyze("Delete it")
    assert result["intent"] == "TASK_CONTINUATION"
    assert "EchoTest" in result["history_context"]


@pytest.mark.skipif(os.name != "nt", reason="PowerShell timeout integration runs only on Windows")
def test_command_timeout_is_reported_without_unbounded_wait():
    from brain.ai.tool_executor import ToolExecutor

    action = ToolExecutor().execute_action(
        "execute_command",
        {"command": "ping -n 10 -w 1000 127.0.0.1", "shell": "cmd", "timeout_seconds": 0.2},
    )
    result = json.loads(action.result)
    assert result["timed_out"] is True

