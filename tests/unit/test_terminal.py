import io
import json
import os
import threading
import time
from unittest.mock import patch

import pytest

from brain.ai.tool_executor import ToolExecutor
from execution import terminal
from execution.terminal import (
    CommandRejected,
    PolicyLevel,
    TerminalStatus,
    classify_command,
    execute_command,
    redact_secrets,
    validate_command,
)


class FakeProcess:
    next_process = None
    last_kwargs = None

    def __init__(self, argv, **kwargs):
        self.argv = argv
        self.kwargs = kwargs
        FakeProcess.last_kwargs = kwargs
        self.stdout = io.BytesIO(self.next_process["stdout"])
        self.stderr = io.BytesIO(self.next_process["stderr"])
        self.returncode = self.next_process.get("exit_code", 0)
        self.stay_running = self.next_process.get("stay_running", False)
        self.cancellation_requested = False
        self.pid = 43210
        self.poll_calls = 0

    def poll(self):
        self.poll_calls += 1
        return None if self.stay_running else self.returncode

    def wait(self, timeout=None):
        if self.returncode is None or self.stay_running:
            self.returncode = -9
        return self.returncode

    def kill(self):
        self.returncode = -9


def _fake_process(stdout=b"ok\r\n", stderr=b"", exit_code=0, stay_running=False):
    FakeProcess.next_process = {
        "stdout": stdout, "stderr": stderr, "exit_code": exit_code,
        "stay_running": stay_running,
    }
    return FakeProcess


def _execute(command, shell="cmd", **kwargs):
    return ToolExecutor().execute_action(
        "execute_command", {"command": command, "shell": shell, **kwargs}
    )


def test_allowlisted_cmd_executes_through_tool_executor_and_returns_structured_result():
    action = _execute("echo hello cmd", shell="cmd")

    assert action.success is True
    result = json.loads(action.result)
    assert result["shell"] == "cmd"
    assert result["stdout"].strip() == "hello cmd"
    assert result["exit_code"] == 0
    assert result["status"] == TerminalStatus.SUCCEEDED.value
    assert result["started_at"] and result["completed_at"]
    assert result["duration"] >= 0
    assert result["success"] is True


def test_powershell_invocation_is_structured_and_shell_free():
    fake = _fake_process(stdout=b"hello ps\r\n")
    with patch("execution.terminal.shutil.which", return_value="powershell.exe"), \
         patch("execution.terminal.subprocess.Popen", fake):
        action = _execute("Write-Output 'hello ps'", shell="powershell")

    result = json.loads(action.result)
    assert action.success is True
    assert result["stdout"].strip() == "hello ps"
    assert fake.next_process is not None


def test_cmd_stderr_and_nonzero_exit_code_are_returned():
    fake = _fake_process(stdout=b"partial", stderr=b"bad command", exit_code=7)
    with patch("execution.terminal.subprocess.Popen", fake):
        action = _execute("hostname", shell="cmd")

    result = json.loads(action.result)
    assert action.success is False
    assert result["stdout"] == "partial"
    assert result["stderr"] == "bad command"
    assert result["exit_code"] == 7
    assert result["status"] == TerminalStatus.FAILED.value


def test_confirmed_process_termination_is_verified_without_touching_a_real_process():
    fake = _fake_process(stdout=b"SUCCESS: process terminated")
    with patch("execution.terminal.subprocess.Popen", fake), \
         patch("psutil.pid_exists", return_value=False):
        result = json.loads(execute_command(
            "taskkill /PID 12345 /F", shell="cmd", _tool_executor_authorized=True
        ))

    assert result["status"] == TerminalStatus.SUCCEEDED.value
    assert result["exit_code"] == 0


def test_confirmed_process_termination_fails_when_target_pid_remains():
    fake = _fake_process(stdout=b"SUCCESS: process terminated")
    with patch("execution.terminal.subprocess.Popen", fake), \
         patch("psutil.pid_exists", return_value=True):
        result = json.loads(execute_command(
            "taskkill /PID 12345 /F", shell="cmd", _tool_executor_authorized=True
        ))

    assert result["status"] == TerminalStatus.FAILED.value
    assert result["exit_code"] == 1
    assert "process 12345 is still running" in result["stderr"]


def test_timeout_is_bounded_and_structured():
    fake = _fake_process(stderr=b"still working", stay_running=True)
    with patch("execution.terminal.subprocess.Popen", fake), \
         patch("execution.terminal._terminate_process_tree"):
        action = _execute("hostname", shell="cmd", timeout_seconds=0.1)

    result = json.loads(action.result)
    assert result["timed_out"] is True
    assert result["status"] == TerminalStatus.TIMED_OUT.value
    assert "timed out" in result["stderr"].lower()


def test_active_command_cancellation_terminates_only_controlled_process():
    fake = _fake_process(stay_running=True)
    completed = []
    with patch("execution.terminal.subprocess.Popen", fake), \
         patch("execution.terminal._terminate_process_tree"):
        worker = threading.Thread(
            target=lambda: completed.append(_execute("hostname", shell="cmd", session_id="cancel-test"))
        )
        worker.start()
        for _ in range(100):
            if terminal.ACTIVE_PROCESSES:
                break
            time.sleep(0.005)
        assert terminal.cancel_all_processes("cancel-test") == 1
        worker.join(timeout=3)

    assert not worker.is_alive()
    result = json.loads(completed[0].result)
    assert result["cancelled"] is True
    assert result["status"] == TerminalStatus.CANCELLED.value


def test_pre_cancelled_task_does_not_launch_a_command():
    terminal.cancel_all_processes("cancel-before-launch")
    with patch("execution.terminal.subprocess.Popen") as popen:
        action = _execute("hostname", shell="cmd", session_id="cancel-before-launch")
    result = json.loads(action.result)
    assert result["status"] == TerminalStatus.CANCELLED.value
    popen.assert_not_called()


def test_output_is_bounded_and_truncation_is_explicit():
    with patch("execution.terminal._run_cmd_builtin", return_value=("x" * (terminal.MAX_COMMAND_OUTPUT + 100), "", 0, False)):
        action = _execute("echo hello", shell="cmd")

    result = json.loads(action.result)
    assert result["truncated"] is True
    assert "Output was truncated." in result["stderr"]
    assert len(result["stdout"].encode("utf-8")) <= terminal.MAX_COMMAND_OUTPUT


@pytest.mark.parametrize("command,shell", [
    ("cmd /c whoami", "cmd"),
    ("powershell -EncodedCommand ZQBjAGgAbwA=", "cmd"),
    ("Get-Process; Remove-Item C:\\important.txt", "powershell"),
    ("Get-Process | Stop-Process", "powershell"),
    ("Invoke-Expression 'whoami'", "powershell"),
    ("Start-Process calc", "powershell"),
    ("reg add HKCU\\Software\\X", "cmd"),
    ("del /s C:\\", "cmd"),
    ("Remove-Item -Recurse -Path Desktop\\*", "powershell"),
    ("python -c print(1)", "cmd"),
    ("echo ok & whoami", "cmd"),
    ("echo %PATH%", "cmd"),
    ("Get-ChildItem -Path Desktop -Recurse", "powershell"),
    ("Get-CimInstance -ClassName Win32_Product", "powershell"),
])
def test_command_policy_rejects_unsafe_or_unsupported_commands(command, shell):
    with pytest.raises(CommandRejected):
        validate_command(command, shell)


def test_only_supported_shells_are_accepted():
    with pytest.raises(CommandRejected, match="CMD and PowerShell"):
        validate_command("print('hi')", "python")


def test_command_risk_classification_and_confirmation_gate():
    assert classify_command("hostname", "cmd") == PolicyLevel.READ_ONLY
    assert classify_command("echo hello", "cmd") == PolicyLevel.LOW_RISK
    assert classify_command("taskkill /PID 12345 /F", "cmd") == PolicyLevel.DESTRUCTIVE
    proposal = ToolExecutor().execute_action(
        "execute_command", {"command": "taskkill /PID 12345 /F", "shell": "cmd"}
    )
    assert proposal.requires_confirmation is True
    assert "It has not run yet" in proposal.result


def test_model_cannot_bypass_terminal_confirmation_or_direct_tool_executor_gate():
    executor = ToolExecutor()
    proposal = executor.execute_action(
        "execute_command", {"command": "taskkill /PID 12345 /F", "shell": "cmd", "bypass_confirmation": True}
    )
    assert proposal.requires_confirmation is True
    assert "bypass_confirmation" not in executor.pending_action["arguments"]
    # The model-visible function also rejects calls outside the gateway.
    direct = json.loads(execute_command("hostname", shell="cmd"))
    assert direct["status"] == TerminalStatus.REJECTED.value


def test_confirmation_executes_held_terminal_command_once_with_internal_authorization():
    calls = []

    def controlled(command, shell="cmd", _tool_executor_authorized=False):
        calls.append((command, shell, _tool_executor_authorized))
        return json.dumps({"success": True, "status": "SUCCEEDED", "stdout": "done"})

    executor = ToolExecutor()
    with patch("brain.ai.tool_executor.TOOL_FUNCTIONS", {"execute_command": controlled}):
        proposal = executor.execute_action(
            "execute_command", {"command": "taskkill /PID 12345 /F", "shell": "cmd", "bypass_confirmation": True}
        )
        assert proposal.requires_confirmation
        pending = executor.take_pending()
        assert "bypass_confirmation" not in pending["arguments"]
        result = executor.run_pending_action(pending)

    assert result.success
    assert calls == [("taskkill /PID 12345 /F", "cmd", True)]


def test_rejected_command_never_launches_process():
    with patch("execution.terminal.subprocess.Popen") as popen:
        result = ToolExecutor().execute_action(
            "execute_command", {"command": "echo safe & whoami", "shell": "cmd"}
        )
    assert not result.success
    assert json.loads(result.result)["status"] == "REJECTED"
    popen.assert_not_called()


def test_secret_redaction_applies_to_command_results_and_inherited_environment():
    assert "sk-test1234" not in redact_secrets("api_key=sk-test1234")
    with patch.dict(os.environ, {"ECHO_TEST_API_KEY": "hidden", "PATH": os.environ.get("PATH", "")}), \
         patch("execution.terminal._run_cmd_builtin", return_value=("API_KEY=sk-test1234\r\n", "", 0, False)):
        action = _execute("set PATH", shell="cmd")
        child_env = terminal._limited_environment()
    result = json.loads(action.result)
    assert "sk-test1234" not in result["stdout"]
    assert "[REDACTED]" in result["stdout"]
    assert "ECHO_TEST_API_KEY" not in child_env


def test_logical_paths_use_trusted_known_folder_resolver(monkeypatch, tmp_path):
    from execution.files import resolve_user_path

    monkeypatch.setattr("execution.files._known_user_folder", lambda folder: str(tmp_path / folder))
    policy = validate_command('Get-ChildItem -Path "Desktop\\EchoTest.txt"', "powershell")
    assert str(tmp_path / "Desktop" / "EchoTest.txt") in policy.normalized_command
    assert resolve_user_path("Music\\song.mp3") == os.path.abspath(str(tmp_path / "Music" / "song.mp3"))
