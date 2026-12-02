import json
import os
import subprocess
from types import SimpleNamespace
from unittest.mock import patch

import psutil

from brain.ai.registry import CapabilityRegistry
from brain.ai.router import AIRouter
from brain.ai.tool_executor import ToolExecutor
from brain.ai.tools import CANONICAL_TOOL_SCHEMAS, TOOL_FUNCTIONS
from config.permissions import REQUIRES_CONFIRMATION
from execution import applications
from execution import windows_master as wm


def payload(result):
    return json.loads(result)


def test_system_information_reports_actual_local_data(monkeypatch):
    class Memory:
        total, available = 16 * 1024**3, 8 * 1024**3

    monkeypatch.setattr(wm.psutil, "virtual_memory", lambda: Memory())
    monkeypatch.setattr(wm.psutil, "sensors_battery", lambda: SimpleNamespace(percent=75, power_plugged=True))
    monkeypatch.setattr(wm.psutil, "cpu_count", lambda logical=True: 16 if logical else 8)
    monkeypatch.setattr(wm.platform, "processor", lambda: "Actual CPU")
    monkeypatch.setattr(wm.platform, "system", lambda: "Windows")
    monkeypatch.setattr(wm.platform, "win32_ver", lambda: ("11", "10.0.1", "SP0", "Multiprocessor Free"))
    monkeypatch.setattr(wm.os, "name", "nt")
    monkeypatch.setattr(wm, "_powershell_json", lambda _script, _timeout: [{"Cpu": "CIM CPU", "Manufacturer": "Maker", "Model": "Laptop", "Gpus": ["Actual GPU"]}])
    monkeypatch.setattr(wm.psutil, "disk_usage", lambda _path: SimpleNamespace(total=1000, free=400))
    monkeypatch.setattr(wm.ctypes, "windll", SimpleNamespace(user32=SimpleNamespace(GetSystemMetrics=lambda axis: 1920 if axis == 0 else 1080)), raising=False)

    result = payload(wm.get_system_information())
    assert result["cpu"] == "CIM CPU"
    assert result["ram_total_bytes"] == 16 * 1024**3
    assert result["gpus"] == ["Actual GPU"]
    assert result["device_model"] == "Maker Laptop"
    assert result["screen_resolution"] == [1920, 1080]
    assert result["battery_charging"] is True
    assert result["primary_storage"]["total_bytes"] == 1000


def test_process_queries_filter_name_sort_by_memory_and_cpu(monkeypatch):
    class Proc:
        def __init__(self, pid, name, memory, cpu):
            self.info = {"pid": pid, "name": name, "memory_info": SimpleNamespace(rss=memory), "username": "tester"}
            self.pid, self._cpu = pid, cpu

        def cpu_percent(self, _interval=None):
            return self._cpu

    rows = [Proc(1, "chrome.exe", 20, 1.5), Proc(2, "python.exe", 80, 8.0), Proc(3, "chrome-helper.exe", 40, 3.0)]
    monkeypatch.setattr(wm.psutil, "process_iter", lambda attrs=None: iter(rows))
    monkeypatch.setattr(wm.time, "sleep", lambda _duration: None)
    memory = payload(wm.get_processes("chrome", "memory", 10))
    cpu = payload(wm.get_processes("", "cpu", 10))
    assert [p["pid"] for p in memory["processes"]] == [3, 1]
    assert [p["pid"] for p in cpu["processes"]] == [2, 3, 1]
    assert memory["total_memory_bytes"] == 60


def test_service_query_is_bounded_and_injected_filter_is_quoted(monkeypatch):
    monkeypatch.setattr(wm.os, "name", "nt")
    scripts = []
    monkeypatch.setattr(wm, "_powershell_json", lambda script, timeout: scripts.append((script, timeout)) or [{"Name": "MongoDB", "Status": "Running"}])
    result = payload(wm.list_windows_services("Mongo' ; Stop-Service", "running", 1000))
    assert result["count"] == 1
    assert "Mongo'' ; Stop-Service" in scripts[0][0]
    assert scripts[0][1] <= 20
    assert "-First 100" in scripts[0][0]


def test_service_mutation_uses_confirmation_then_verifies_final_state(monkeypatch):
    monkeypatch.setattr(wm.os, "name", "nt")
    called = []
    monkeypatch.setattr(wm, "_powershell_json", lambda script, timeout: called.append(script) or [{"Name": "wuauserv", "Status": "Running"}])
    executor = ToolExecutor()
    proposed = executor.execute_action("manage_windows_service", {"service_name": "wuauserv", "action": "restart"})
    assert proposed.requires_confirmation
    assert not called
    done = executor.run_pending_action(executor.take_pending())
    assert done.success
    assert payload(done.result)["verified"] is True
    assert "Restart-Service" in called[0]
    assert "manage_windows_service" in REQUIRES_CONFIRMATION


def test_process_termination_requires_confirmation_and_verifies_state(monkeypatch):
    class Process:
        info = {"pid": 867, "name": "sample.exe"}
        stopped = False

        def terminate(self):
            self.stopped = True

        def wait(self, timeout=None):
            return 0

        def is_running(self):
            return False

    proc = Process()
    monkeypatch.setattr("execution.system.psutil.process_iter", lambda _attrs: iter([proc]))
    executor = ToolExecutor()
    proposal = executor.execute_action("terminate_process", {"identifier": "867"})
    assert proposal.requires_confirmation and not proc.stopped
    finished = executor.run_pending_action(executor.take_pending())
    result = payload(finished.result)
    assert result["success"] is True
    assert result["processes"][0]["verified_stopped"] is True


def test_installed_application_listing_filters_and_version_check_is_allowlisted(monkeypatch):
    rows = [{"name": "Python 3.14", "version": "3.14.0", "publisher": "Python", "install_location": "C:\\Python"},
            {"name": "Ollama", "version": "0.1", "publisher": "Ollama", "install_location": "C:\\Ollama"}]
    monkeypatch.setattr(wm, "_read_uninstall_entries", lambda: rows)
    assert payload(wm.list_installed_applications("python"))["applications"][0]["name"] == "Python 3.14"
    monkeypatch.setattr(wm.shutil, "which", lambda _name: "C:\\Tools\\python.exe")
    monkeypatch.setattr(wm.subprocess, "run", lambda args, **kwargs: subprocess.CompletedProcess(args, 0, "Python 3.14.0", ""))
    version = payload(wm.inspect_application_installation("python"))
    assert version["installed"] and version["version"] == "Python 3.14.0"
    assert payload(wm.inspect_application_installation("C:\\evil.exe"))["success"] is False


def test_startup_entries_are_read_only_and_filterable(monkeypatch):
    monkeypatch.setattr(wm.os, "name", "nt")
    monkeypatch.setattr(wm, "_read_startup_registry_entries", lambda: [
        {"name": "Echo", "command": "Echo.exe", "source": "Run"},
        {"name": "Other", "command": "Other.exe", "source": "Run"},
    ])
    monkeypatch.setenv("APPDATA", "")
    monkeypatch.setenv("PROGRAMDATA", "")
    result = payload(wm.list_startup_programs("echo"))
    assert result["count"] == 1 and result["programs"][0]["name"] == "Echo"


def test_environment_variable_secrets_are_redacted(monkeypatch):
    monkeypatch.setenv("PATH", "C:\\Windows")
    monkeypatch.setenv("ECHO_API_TOKEN", "do-not-return")
    monkeypatch.setenv("JAVA_HOME", "C:\\Java")
    result = payload(wm.inspect_environment_variables())
    values = {row["name"]: row for row in result["variables"]}
    assert values["PATH"]["value"] == "C:\\Windows"
    assert values["ECHO_API_TOKEN"]["value"] == "[REDACTED]"
    assert "do-not-return" not in json.dumps(result)
    assert payload(wm.inspect_environment_variables("JAVA_HOME"))["count"] == 1


def test_event_log_query_is_level_filtered_and_bounded(monkeypatch):
    monkeypatch.setattr(wm.os, "name", "nt")
    scripts = []
    monkeypatch.setattr(wm, "_powershell_json", lambda script, timeout: scripts.append(script) or [{"event_id": 1000, "message": "short"}])
    result = payload(wm.get_recent_windows_events("critical", "Application", 500))
    assert result["events"][0]["event_id"] == 1000
    assert "LogName='Application'" in scripts[0]
    assert "Level=1" in scripts[0]
    assert "-MaxEvents 50" in scripts[0]


def test_scheduled_tasks_use_safe_filter_and_result_bound(monkeypatch):
    monkeypatch.setattr(wm.os, "name", "nt")
    scripts = []
    monkeypatch.setattr(wm, "_powershell_json", lambda script, timeout: scripts.append(script) or [{"TaskName": "Echo", "TaskPath": "\\", "State": "Ready"}])
    result = payload(wm.list_scheduled_tasks("Echo'; Remove-Item", 1000))
    assert result["tasks"][0]["TaskName"] == "Echo"
    assert "Echo''; Remove-Item" in scripts[0]
    assert "-First 200" in scripts[0]


def test_network_adapter_and_dns_inspection_are_local(monkeypatch):
    Addr = SimpleNamespace(family=2, address="192.0.2.5", netmask="255.255.255.0", broadcast=None)
    monkeypatch.setattr(wm.psutil, "net_if_addrs", lambda: {"Wi-Fi": [Addr]})
    monkeypatch.setattr(wm.psutil, "net_if_stats", lambda: {"Wi-Fi": SimpleNamespace(isup=True, speed=100)})
    adapters = payload(wm.get_network_adapters())
    assert adapters["adapters"][0]["addresses"][0]["address"] == "192.0.2.5"

    monkeypatch.setattr(wm.os, "name", "nt")
    monkeypatch.setattr(wm.subprocess, "run", lambda args, **kwargs: subprocess.CompletedProcess(args, 0, "Ethernet:\n   DNS Servers . . . : 192.0.2.53\n", ""))
    dns = payload(wm.get_dns_configuration())
    assert dns["connectivity_tested"] is False
    assert dns["dns_servers"][0]["server"] == "192.0.2.53"


def test_offline_internet_diagnostic_does_not_ping_without_active_adapter(monkeypatch):
    monkeypatch.setattr(wm.psutil, "net_if_stats", lambda: {"Wi-Fi": SimpleNamespace(isup=False)})
    monkeypatch.setattr(wm.subprocess, "run", lambda *args, **kwargs: (_ for _ in ()).throw(AssertionError("must not ping")))
    result = payload(wm.test_network_reachability("google"))
    assert result["attempted"] is False
    assert result["dependency"] == "internet"
    assert "No active network adapter" in result["reason"]


def test_network_router_and_google_tests_are_explicit_and_bounded(monkeypatch):
    monkeypatch.setattr(wm.os, "name", "nt")
    monkeypatch.setattr(wm, "_run_powershell", lambda script, timeout: "192.0.2.1")
    calls = []
    monkeypatch.setattr(wm.subprocess, "run", lambda args, **kwargs: calls.append((args, kwargs)) or subprocess.CompletedProcess(args, 0, "Reply", ""))
    router = payload(wm.test_network_reachability("router"))
    assert router["target"] == "192.0.2.1" and router["dependency"] == "local_network"
    assert calls[0][0] == ["ping.exe", "-n", "1", "-w", "1200", "192.0.2.1"]


def test_storage_scans_are_bounded_and_compare_uses_temp_files(tmp_path):
    (tmp_path / "small.bin").write_bytes(b"small")
    folder = tmp_path / "nested"
    folder.mkdir()
    (folder / "large.bin").write_bytes(b"x" * 50)
    assert payload(wm.get_folder_size(str(tmp_path)))["size_bytes"] == 55
    largest = payload(wm.find_largest_folders(str(tmp_path), max_entries=100))
    assert largest["folders"][0]["path"] == str(folder)
    large_files = payload(wm.find_large_files(str(tmp_path), minimum_bytes=10, max_entries=100))
    assert [row["name"] for row in large_files["files"]] == ["large.bin"]
    a, b = tmp_path / "a.txt", tmp_path / "b.txt"
    a.write_text("alpha\nbeta\n")
    b.write_text("alpha\ngamma\n")
    comparison = payload(wm.compare_text_files(str(a), str(b)))
    assert comparison["identical"] is False and "-beta" in comparison["diff"]


def test_copy_into_existing_folder_verifies_the_copied_file(tmp_path):
    source = tmp_path / "source.txt"
    source.write_text("copy me")
    destination = tmp_path / "Desktop"
    destination.mkdir()
    from execution.files import copy_file
    message = copy_file(str(source), str(destination))
    copied = destination / source.name
    assert copied.read_text() == "copy me"
    assert str(copied) in message and "Successfully copied" in message


def test_application_launch_rejects_executable_paths_and_uses_resolver(monkeypatch):
    with patch.object(applications, "discover_application") as discover:
        rejected = applications.open_application(r"C:\Temp\evil.exe")
    assert "friendly registered" in rejected
    discover.assert_not_called()
    monkeypatch.setattr(applications, "discover_application", lambda name: r"C:\Windows\System32\notepad.exe")
    monkeypatch.setattr(applications.subprocess, "Popen", lambda args: SimpleNamespace(pid=10))
    monkeypatch.setattr(applications, "is_application_running", lambda _name: True)
    assert applications.open_application("Notepad") == "Opened Notepad."


def test_settings_launcher_uses_allowlisted_uri_and_rejects_arbitrary(monkeypatch):
    monkeypatch.setattr(wm.os, "name", "nt")
    calls = []
    monkeypatch.setattr(wm.ctypes, "windll", SimpleNamespace(shell32=SimpleNamespace(ShellExecuteW=lambda *args: calls.append(args) or 33)), raising=False)
    assert payload(wm.open_windows_settings("bluetooth"))["launched"] is True
    assert calls[0][2] == "ms-settings:bluetooth"
    assert payload(wm.open_windows_settings("evil:command"))["success"] is False


def test_copy_and_service_mutations_are_gateway_gated_and_paths_are_confirmed():
    executor = ToolExecutor()
    for name, args in (("copy_file", {"source": "C:\\a.txt", "destination": "C:\\b.txt"}),
                       ("manage_windows_service", {"service_name": "MongoDB", "action": "restart"})):
        result = executor.execute_action(name, args)
        assert result.requires_confirmation
        assert executor.take_pending()["name"] == name
    assert {"copy_file", "manage_windows_service"}.issubset(REQUIRES_CONFIRMATION)


def test_local_windows_capabilities_are_available_offline_and_tool_schemas_match():
    names = {"get_system_information", "get_processes", "list_windows_services", "manage_windows_service",
             "list_installed_applications", "inspect_application_installation", "list_startup_programs",
             "inspect_environment_variables", "get_recent_windows_events", "list_scheduled_tasks",
             "get_network_adapters", "get_dns_configuration", "test_network_reachability",
             "find_largest_folders", "find_large_files", "get_folder_size", "compare_text_files",
             "open_windows_settings"}
    schemas = {item["function"]["name"]: item["function"]["parameters"] for item in CANONICAL_TOOL_SCHEMAS}
    for name in names:
        function = TOOL_FUNCTIONS[name]
        assert name in schemas
        assert set(schemas[name]["properties"]) == set(__import__("inspect").signature(function).parameters)
    selected = CapabilityRegistry().select_capabilities_for_task("Show recent Windows errors", is_offline=True)
    selected_tools = {tool.__name__ for tool in CapabilityRegistry().get_tools_for_capabilities(selected)}
    assert "get_recent_windows_events" in selected_tools


def test_router_uses_local_tools_for_common_windows_requests_and_keeps_gateway():
    calls = []
    router = AIRouter.__new__(AIRouter)
    class Gateway:
        def execute(self, name, args):
            calls.append((name, args))
            return json.dumps({"success": True, "operation": name, "processes": []})
    router.tool_executor = Gateway()
    assert router._deterministic_route("What are my laptop specifications?")[1] == ["get_system_information"]
    assert router._deterministic_route("Which process is using the most CPU?")[1] == ["get_processes"]
    assert router._deterministic_route("Show Chrome processes.")[1] == ["get_processes"]
    assert router._deterministic_route("Show scheduled tasks related to Echo.")[1] == ["list_scheduled_tasks"]
    assert router._deterministic_route("Is Echo scheduled to start?")[1] == ["list_scheduled_tasks"]
    assert router._deterministic_route("Which Java version am I using?")[1] == ["inspect_application_installation"]
    assert router._deterministic_route("What is my PATH?")[1] == ["inspect_environment_variables"]
    assert router._deterministic_route("Open Bluetooth settings.")[1] == ["open_windows_settings"]
    assert router._deterministic_route("Click the Start button.")[1] == ["click_ui_element"]
    assert calls == [
        ("get_system_information", {}),
        ("get_processes", {"sort_by": "cpu", "limit": 10}),
        ("get_processes", {"name_query": "chrome", "limit": 50}),
        ("list_scheduled_tasks", {"query": "echo", "limit": 100}),
        ("list_scheduled_tasks", {"query": "echo", "limit": 100}),
        ("inspect_application_installation", {"app_name": "java"}),
        ("inspect_environment_variables", {"query": "PATH"}),
        ("open_windows_settings", {"page": "bluetooth"}),
        ("click_ui_element", {"element_description": json.dumps({"type": "Button", "name": "Start"})}),
    ]


def test_conversational_file_mutations_keep_confirmation_and_resolve_selection(tmp_path):
    from brain.memory.conversation_memory import ConversationMemory
    from brain.memory.result_entities import build_tool_result_snapshot

    path = tmp_path / "report.pdf"
    path.write_bytes(b"report")
    result = json.dumps({"success": True, "operation": "search_files", "path": str(tmp_path),
                         "matches": [str(path)], "match_count": 1})
    snapshot = build_tool_result_snapshot("search_files_by_extension", {"directory": str(tmp_path)}, result)
    memory = ConversationMemory(str(tmp_path / "conversation.json"), archive=False)
    memory.save("Find PDF", result, tool_results=[snapshot])
    router = AIRouter.__new__(AIRouter)
    router.memory = SimpleNamespace(conversation=memory)
    router.tool_executor = ToolExecutor()

    copied, copy_tools = router._deterministic_route("Copy this file to Desktop.")
    assert copy_tools == ["copy_file"] and "confirmation" in copied.lower()
    assert path.exists()
    router.tool_executor.take_pending()

    renamed, rename_tools = router._deterministic_route("Rename this file to AnnualReport.")
    assert rename_tools == ["rename_file"] and "confirmation" in renamed.lower()
    assert path.exists()

