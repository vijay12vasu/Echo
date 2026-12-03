from unittest.mock import patch

from brain.ai.tool_executor import ToolExecutor
from config.permissions import FileWriteRisk, classify_file_write_risk


def _desktop(monkeypatch, tmp_path):
    desktop = tmp_path / "Desktop"
    desktop.mkdir()
    monkeypatch.setattr(
        "execution.files._known_user_folder",
        lambda name: str(desktop) if name == "Desktop" else str(tmp_path / name),
    )
    return desktop


def test_explicit_new_file_creation_uses_exclusive_create_without_confirmation(monkeypatch, tmp_path):
    desktop = _desktop(monkeypatch, tmp_path)
    executor = ToolExecutor()
    user_request = (
        'Create a new text file named EchoSafeTest_0910.txt on my Desktop '
        'with the content "Echo file creation test successful".'
    )

    with executor.user_request_context(user_request):
        result = executor.execute_action("write_file", {
            "path": "Desktop/EchoSafeTest_0910.txt",
            "content": "Echo file creation test successful",
            # Reproduce the planner flag in the failed manual run.
            "overwrite": True,
        })

    target = desktop / "EchoSafeTest_0910.txt"
    assert result.success is True
    assert result.requires_confirmation is False
    assert target.is_file()
    assert target.read_text(encoding="utf-8") == "Echo file creation test successful"
    assert classify_file_write_risk("write_file", target_exists=False) == FileWriteRisk.CREATE_NEW_FILE


def test_new_file_without_trusted_explicit_request_still_requires_confirmation(monkeypatch, tmp_path):
    desktop = _desktop(monkeypatch, tmp_path)
    result = ToolExecutor().execute_action("write_file", {
        "path": r"Desktop\unrequested.txt", "content": "model generated",
    })
    assert result.requires_confirmation is True
    assert not (desktop / "unrequested.txt").exists()


def test_existing_file_is_not_changed_by_new_file_request(monkeypatch, tmp_path):
    desktop = _desktop(monkeypatch, tmp_path)
    target = desktop / "ProactiveTest.txt"
    target.write_text("keep this", encoding="utf-8")
    executor = ToolExecutor()

    with executor.user_request_context("Create ProactiveTest.txt on my Desktop."):
        result = executor.execute_action("write_file", {
            "path": r"Desktop\ProactiveTest.txt", "content": "replace this",
        })

    assert result.success is False
    assert result.error_type == "file_exists"
    assert target.read_text(encoding="utf-8") == "keep this"


def test_racing_file_creation_cannot_overwrite_existing_target(monkeypatch, tmp_path):
    desktop = _desktop(monkeypatch, tmp_path)
    target = desktop / "Race.txt"
    executor = ToolExecutor()
    from execution import files
    actual_create = files.create_new_file

    def create_competing_file(path, content):
        target.write_text("created by another process", encoding="utf-8")
        return actual_create(path, content)

    monkeypatch.setattr(files, "create_new_file", create_competing_file)
    with executor.user_request_context("Create Race.txt on my Desktop."):
        result = executor.execute_action("write_file", {
            "path": r"Desktop\Race.txt", "content": "Echo content",
            "overwrite": True,
        })

    assert result.success is False
    assert "already exists" in result.result.lower()
    assert target.read_text(encoding="utf-8") == "created by another process"


def test_existing_file_overwrite_waits_for_confirmation(monkeypatch, tmp_path):
    desktop = _desktop(monkeypatch, tmp_path)
    target = desktop / "replace.txt"
    target.write_text("before", encoding="utf-8")
    executor = ToolExecutor()

    with executor.user_request_context("Overwrite replace.txt on my Desktop."):
        proposal = executor.execute_action("write_file", {
            "path": r"Desktop\replace.txt", "content": "after", "overwrite": True,
        })

    assert proposal.requires_confirmation is True
    assert proposal.error_type == "confirmation_required"
    assert target.read_text(encoding="utf-8") == "before"
    pending = executor.take_pending()
    confirmed = executor.run_pending_action(pending)
    assert confirmed.success is True
    assert target.read_text(encoding="utf-8") == "after"
    assert classify_file_write_risk("write_file", target_exists=True, overwrite=True) == FileWriteRisk.OVERWRITE_EXISTING_FILE


def test_planner_overwrite_flag_cannot_skip_confirmation_for_existing_target(monkeypatch, tmp_path):
    desktop = _desktop(monkeypatch, tmp_path)
    target = desktop / "EchoSafeTest_0910.txt"
    target.write_text("preserve this existing content", encoding="utf-8")
    executor = ToolExecutor()
    request = (
        'Create a new text file named EchoSafeTest_0910.txt on my Desktop '
        'with the content "Echo file creation test successful".'
    )

    with executor.user_request_context(request):
        result = executor.execute_action("write_file", {
            "path": "Desktop/EchoSafeTest_0910.txt",
            "content": "Echo file creation test successful",
            "overwrite": True,
        })

    assert result.requires_confirmation is True
    assert target.read_text(encoding="utf-8") == "preserve this existing content"


def test_invalid_file_path_is_rejected_before_confirmation_or_write(monkeypatch, tmp_path):
    desktop = _desktop(monkeypatch, tmp_path)
    executor = ToolExecutor()
    with executor.user_request_context("Create escape.txt on my Desktop."):
        result = executor.execute_action("write_file", {
            "path": r"Desktop\..\escape.txt", "content": "x",
        })
    assert result.success is False
    assert result.error_type == "invalid_path"
    assert executor.pending_action is None
    assert not (tmp_path / "escape.txt").exists()


def test_bypass_flag_cannot_authorize_file_creation_or_append():
    executor = ToolExecutor()
    with patch("brain.ai.tool_executor.TOOL_FUNCTIONS", {
        "write_file": lambda **_kwargs: "should not run",
    }):
        new_file = executor.execute_action(
            "write_file", {"path": "unknown.txt", "content": "x", "bypass_confirmation": True}
        )
    pending_new_file = executor.take_pending()
    assert new_file.requires_confirmation is True
    assert "bypass_confirmation" not in pending_new_file["arguments"]

    with patch("brain.ai.tool_executor.TOOL_FUNCTIONS", {
        "append_file": lambda **_kwargs: "should not run",
    }):
        append = executor.execute_action(
            "append_file", {"path": "file.txt", "content": "x", "bypass_confirmation": True}
        )
    assert append.requires_confirmation is True
    assert classify_file_write_risk("append_file", target_exists=True) == FileWriteRisk.APPEND_EXISTING_FILE


def test_destructive_file_operations_remain_confirmation_protected():
    executor = ToolExecutor()
    with patch("brain.ai.tool_executor.TOOL_FUNCTIONS", {
        "delete_file": lambda **_kwargs: "should not run",
        "delete_folder": lambda **_kwargs: "should not run",
        "move_file": lambda **_kwargs: "should not run",
        "copy_file": lambda **_kwargs: "should not run",
        "rename_file": lambda **_kwargs: "should not run",
    }):
        for name in ("delete_file", "delete_folder", "move_file", "copy_file", "rename_file"):
            result = executor.execute_action(name, {"path": "unused"})
            assert result.requires_confirmation is True, name


def test_model_supplied_confirmation_flag_cannot_execute_tool():
    called_with = []

    def protected_action(command, shell="cmd", _tool_executor_authorized=False):
        called_with.append((command, shell, _tool_executor_authorized))
        return "ran"

    executor = ToolExecutor()
    with patch("brain.ai.tool_executor.TOOL_FUNCTIONS", {"execute_command": protected_action}):
        proposal = executor.execute_action(
            "execute_command",
            {"command": "taskkill /PID 12345 /F", "shell": "cmd", "bypass_confirmation": True},
        )

        assert proposal.requires_confirmation is True
        assert called_with == []
        pending = executor.take_pending()
        assert "bypass_confirmation" not in pending["arguments"]

        result = executor.run_pending_action(pending)

    assert result.success is True
    assert called_with == [("taskkill /PID 12345 /F", "cmd", True)]
