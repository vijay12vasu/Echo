import json
import os
from types import SimpleNamespace
from unittest.mock import patch

from brain.ai.router import AIRouter
from brain.ai.tool_executor import ToolExecutor
from brain.memory.conversation_memory import ConversationMemory
from brain.memory.result_entities import ResultEntity, build_tool_result_snapshot
from execution import open_items


def _memory(tmp_path):
    return ConversationMemory(str(tmp_path / "conversation.json"), archive=False)


def _router(memory):
    router = AIRouter.__new__(AIRouter)
    router.memory = SimpleNamespace(conversation=memory)
    router.tool_executor = ToolExecutor()
    return router


def _save_largest_files(memory, root, names):
    items = []
    for name, size in names:
        path = root / name
        path.write_bytes(b"x" * size)
        items.append({"name": name, "path": str(path), "size_bytes": size})
    snapshot = build_tool_result_snapshot(
        "find_largest_files", {"directory": str(root)},
        json.dumps({"success": True, "operation": "find_largest_files", "path": str(root), "files": items}),
    )
    memory.save("Find files", "Found files", tool_results=[snapshot])
    return items


def test_result_entities_are_persisted_and_reloadable(tmp_path):
    memory = _memory(tmp_path)
    items = _save_largest_files(memory, tmp_path, [("a.mp4", 2), ("b.mp4", 5)])
    restored = ConversationMemory(str(tmp_path / "conversation.json"), archive=False)
    saved = restored.latest_tool_result(list_result=True)
    assert saved["result"]["tool"] == "find_largest_files"
    assert saved["result"]["count"] == 2
    assert saved["result"]["entities"][1]["path"] == items[1]["path"]
    entity = ResultEntity(**saved["result"]["entities"][0])
    assert entity.type == "file" and entity.index == 1


def test_say_names_count_and_show_first_items_from_stored_result(tmp_path):
    memory = _memory(tmp_path)
    _save_largest_files(memory, tmp_path, [(f"movie{i}.mp4", i + 1) for i in range(6)])
    router = _router(memory)
    assert "movie0.mp4" in router._deterministic_route("Say those names.")[0]
    assert router._deterministic_route("How many are there?")[0] == "6"
    first_five = router._deterministic_route("Show me the first 5.")[0]
    assert "movie4.mp4" in first_five and "movie5.mp4" not in first_five
    assert len(router._deterministic_route("Show me the first five.")[0].splitlines()) == 5


def test_chrome_tab_and_process_entities_remain_actionable_by_reference(tmp_path):
    memory = _memory(tmp_path)
    tabs = build_tool_result_snapshot("list_tabs", {}, json.dumps({
        "success": True, "operation": "list_tabs", "tabs": [
            {"title": "Docs", "url": "https://example.test/docs", "tab_id": 71},
            {"title": "Mail", "url": "https://example.test/mail", "tab_id": 72},
        ]
    }))
    memory.save("List tabs", "2 tabs", tool_results=[tabs])
    router = _router(memory)
    with patch.object(router.tool_executor, "execute", return_value="Activated tab") as execute:
        response, tools = router._deterministic_route("Switch to the second tab.")
    assert response == "Activated tab"
    assert tools == ["activate_tab"]
    execute.assert_called_once_with("activate_tab", {"tab_id": 72})

    processes = build_tool_result_snapshot("get_top_memory_processes", {}, json.dumps({
        "success": True, "operation": "get_top_memory_processes", "processes": [
            {"name": "Browser", "pid": 801, "memory_bytes": 4000},
        ]
    }))
    memory.save("Top processes", "Browser PID 801", tool_results=[processes])
    with patch.object(router.tool_executor, "execute", return_value="Confirmation required") as execute:
        response, tools = router._deterministic_route("Terminate it.")
    assert response == "Confirmation required"
    assert tools == ["terminate_process"]
    execute.assert_called_once_with("terminate_process", {"identifier": "801"})


def test_ordinal_and_largest_file_reference_opens_validated_file(tmp_path):
    memory = _memory(tmp_path)
    items = _save_largest_files(memory, tmp_path, [("small.mp4", 2), ("largest.mp4", 10), ("middle.mp4", 5)])
    router = _router(memory)
    launched = []
    with patch.object(open_items, "_launch_default_app", side_effect=lambda path: launched.append(path) or 42):
        response, tools = router._deterministic_route("Open the first one.")
        assert tools == ["open_file"]
        assert items[0]["path"] in response
        assert launched == [items[0]["path"]]
        response, tools = router._deterministic_route("Open the largest one.")
        assert tools == ["open_file"]
        assert items[1]["path"] in response
        assert launched[-1] == items[1]["path"]
        response, tools = router._deterministic_route("Open the second one.")
        assert tools == ["open_file"]
        assert launched[-1] == items[1]["path"]


def test_stale_file_is_reported_and_never_launched(tmp_path):
    memory = _memory(tmp_path)
    item = _save_largest_files(memory, tmp_path, [("gone.pdf", 4)])[0]
    os.remove(item["path"])
    launched = []
    router = _router(memory)
    with patch.object(open_items, "_launch_default_app", side_effect=lambda path: launched.append(path) or 42):
        response, tools = router._deterministic_route("Open the first PDF.")
    assert tools == ["open_file"]
    assert "no longer exists" in response.lower()
    assert launched == []


def test_open_it_and_open_that_file_resolve_single_previous_result(tmp_path):
    memory = _memory(tmp_path)
    item = _save_largest_files(memory, tmp_path, [("report.pdf", 4)])[0]
    router = _router(memory)
    launched = []
    with patch.object(open_items, "_launch_default_app", side_effect=lambda path: launched.append(path) or 42):
        for prompt in ("Open it.", "Open that file."):
            response, tools = router._deterministic_route(prompt)
            assert tools == ["open_file"]
            assert item["path"] in response
    assert launched == [item["path"], item["path"]]


def test_directory_result_and_explorer_path_are_opened_through_specialized_tool(tmp_path):
    memory = _memory(tmp_path)
    child = tmp_path / "report.pdf"
    child.write_text("test")
    result = f"Contents of '{tmp_path}':\n- report.pdf"
    snapshot = build_tool_result_snapshot("list_directory", {"path": str(tmp_path)}, result)
    memory.save("List Desktop", result, tool_results=[snapshot])
    router = _router(memory)
    launched = []
    with patch.object(open_items, "_launch_explorer", side_effect=lambda path, select_file=False: launched.append((path, select_file)) or 7):
        response, tools = router._deterministic_route("Open that folder.")
        assert tools == ["open_folder"]
        assert str(tmp_path) in response
        assert launched[-1] == (str(tmp_path), False)
        response, tools = router._deterministic_route(f"Open {tmp_path} in File Explorer.")
        assert tools == ["open_path_in_explorer"]
        assert launched[-1] == (str(tmp_path), False)
        response, tools = router._deterministic_route("Open that path in File Explorer.")
        assert tools == ["open_path_in_explorer"]
        assert launched[-1] == (str(tmp_path), False)


def test_direct_downloads_folder_uses_explorer_and_known_folder_resolution(tmp_path, monkeypatch):
    downloads = tmp_path / "Downloads"
    downloads.mkdir()
    monkeypatch.setattr("execution.files._known_user_folder", lambda name: str(downloads) if name == "Downloads" else str(tmp_path / name))
    launched = []
    router = _router(_memory(tmp_path))
    with patch.object(open_items, "_launch_explorer", side_effect=lambda path, select_file=False: launched.append(path) or 9):
        response, tools = router._deterministic_route("Open my Downloads folder.")
    assert tools == ["open_folder"]
    assert str(downloads) in response
    assert launched == [str(downloads)]


def test_open_path_validation_and_tool_executor_gateway(tmp_path):
    file_path = tmp_path / "real.txt"
    file_path.write_text("safe")
    assert json.loads(open_items.open_file(str(tmp_path)))["success"] is False
    assert json.loads(open_items.open_file(str(tmp_path / "missing.txt")))["error_category"] == "stale_path"
    assert json.loads(open_items.open_folder(str(file_path)))["success"] is False
    assert json.loads(open_items.open_folder(str(tmp_path / "missing-folder")))["error_category"] == "stale_path"
    assert json.loads(open_items.open_file(str(tmp_path / ".." / "unsafe.txt")))["success"] is False

    executor = ToolExecutor()
    with patch.object(open_items, "_launch_default_app", return_value=33):
        result = executor.execute_action("open_file", {"path": str(file_path)})
    assert result.success is True
    assert result.requires_confirmation is False
    assert executor.get_turn_records()[-1]["entities"][0]["path"] == str(file_path)


def test_local_opening_does_not_make_network_requests(tmp_path):
    file_path = tmp_path / "offline.txt"
    file_path.write_text("available locally")
    with patch("socket.create_connection", side_effect=AssertionError("network access is forbidden")) as connect:
        with patch.object(open_items, "_launch_default_app", return_value=33):
            result = json.loads(open_items.open_file(str(file_path)))
    assert result["success"] is True
    connect.assert_not_called()


def test_delete_reference_still_requires_confirmation(tmp_path):
    memory = _memory(tmp_path)
    item = _save_largest_files(memory, tmp_path, [("protected.pdf", 4)])[0]
    router = _router(memory)
    response, tools = router._deterministic_route("Delete it.")
    assert tools == ["delete_file"]
    assert "confirmation required" in response.lower()
    assert os.path.exists(item["path"])


def test_explorer_tool_launch_arguments_are_specialized_and_no_shell(tmp_path, monkeypatch):
    folder = tmp_path / "folder"
    folder.mkdir()
    args = []
    class Process:
        pid = 73
    def fake_popen(command, **kwargs):
        args.append((command, kwargs))
        return Process()
    monkeypatch.setattr(open_items.os, "name", "nt")
    monkeypatch.setattr(open_items.subprocess, "Popen", fake_popen)
    assert json.loads(open_items.open_folder(str(folder)))["success"]
    assert args[-1][0] == ["explorer.exe", str(folder)]
    assert args[-1][1]["shell"] is False


def test_conversation_memory_is_bounded_and_expires_results(tmp_path):
    memory = _memory(tmp_path)
    snapshot = build_tool_result_snapshot("search_files_by_extension", {}, json.dumps({
        "success": True, "operation": "search_files", "path": "C:\\Temp", "matches": ["C:\\Temp\\a.pdf"], "match_count": 1
    }))
    memory.save("Find", "Found", tool_results=[snapshot])
    saved = memory.load()
    saved[0]["tool_results"][0]["created_at"] = "2000-01-01T00:00:00+00:00"
    saved[0]["tool_results"][0]["expires_at"] = "2000-01-01T06:00:00+00:00"
    with open(memory.file, "w", encoding="utf-8") as f:
        json.dump(saved, f)
    assert memory.latest_tool_result() is None
    for index in range(25):
        memory.save(str(index), "reply")
    assert len(memory.load()) == 26
    for index in range(30):
        memory.save(f"extra-{index}", "reply")
    assert len(memory.load()) == memory.MAX_CONVERSATION_HISTORY


def test_reference_with_no_result_reports_expiration(tmp_path):
    router = _router(_memory(tmp_path))
    response, tools = router._deterministic_route("Open that file.")
    assert "no longer available" in response.lower()
    assert tools == []


def test_reference_match_does_not_consume_a_new_multi_action_request(tmp_path):
    router = _router(_memory(tmp_path))
    assert not router._reference_followup("Create a file named test.txt and open it")
