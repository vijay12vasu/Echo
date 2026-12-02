"""Bounded, policy-gated CMD and PowerShell command execution."""

from __future__ import annotations

import json
import math
import os
import re
import shutil
import subprocess
import threading
import time
from dataclasses import asdict, dataclass
from datetime import datetime, timezone
from enum import Enum
from typing import Optional

from config.settings import COMMAND_TIMEOUT, MAX_COMMAND_OUTPUT
from execution.terminal_manager import terminal_manager


class PolicyLevel(str, Enum):
    READ_ONLY = "READ_ONLY"
    LOW_RISK = "LOW_RISK"
    CONSEQUENTIAL = "CONSEQUENTIAL"
    DESTRUCTIVE = "DESTRUCTIVE"
    PRIVILEGED = "PRIVILEGED"

    # Backwards-compatible names for existing callers.
    SAFE = "LOW_RISK"
    CAUTION = "CONSEQUENTIAL"
    DANGEROUS = "DESTRUCTIVE"


class TerminalStatus(str, Enum):
    SUCCEEDED = "SUCCEEDED"
    FAILED = "FAILED"
    TIMED_OUT = "TIMED_OUT"
    CANCELLED = "CANCELLED"
    REJECTED = "REJECTED"


@dataclass
class TerminalResult:
    shell: str
    command: str
    cwd: str = ""
    stdout: str = ""
    stderr: str = ""
    exit_code: Optional[int] = None
    started_at: str = ""
    completed_at: str = ""
    duration: float = 0.0
    timed_out: bool = False
    cancelled: bool = False
    truncated: bool = False
    status: str = TerminalStatus.FAILED.value
    task_id: str = ""

    def to_dict(self) -> dict:
        data = asdict(self)
        data["success"] = self.status == TerminalStatus.SUCCEEDED.value
        return data

    def to_json(self) -> str:
        return json.dumps(self.to_dict(), ensure_ascii=False)


class CommandRejected(ValueError):
    pass


class RequiresConfirmationException(Exception):
    """Compatibility exception used by other confirmation-gated native tools."""


@dataclass(frozen=True)
class CommandPolicy:
    shell: str
    executable: str
    risk: PolicyLevel
    normalized_command: str
    timeout_seconds: float

    @property
    def requires_confirmation(self) -> bool:
        return self.risk in {
            PolicyLevel.CONSEQUENTIAL, PolicyLevel.DESTRUCTIVE,
            PolicyLevel.PRIVILEGED,
        }


_CMD_READ_ONLY = {
    "ipconfig", "ping", "tracert", "nslookup", "hostname", "whoami",
    "systeminfo", "tasklist", "netstat", "where", "where.exe", "dir",
    "echo", "set",
}
_POWERSHELL_READ_ONLY = {
    "get-process", "get-service", "get-computerinfo", "get-netadapter",
    "get-netipconfiguration", "get-nettcpconnection", "get-childitem",
    "get-item", "get-itemproperty", "get-volume", "get-ciminstance",
    "get-date", "get-location", "get-command", "get-psdrive",
    "test-connection", "resolve-dnsname", "get-winevent", "write-output",
}
_POWERSHELL_CONSEQUENTIAL = {"start-service", "stop-service", "set-service"}
_POWERSHELL_DESTRUCTIVE = {"stop-process", "remove-item"}
_BLOCKED_COMMANDS = {
    "iex", "invoke-expression", "start-process", "set-executionpolicy",
    "reg", "reg.exe", "regedit", "sc", "sc.exe", "diskpart",
    "format", "shutdown", "restart-computer", "stop-computer",
    "set-netfirewallprofile", "new-netfirewallrule", "remove-netfirewallrule",
}
_SHELL_META = re.compile(r"[\x00\r\n;|&<>`$%!()]")
_SENSITIVE_ENV = re.compile(r"(?i)(?:api.?key|password|passwd|token|secret|credential|bearer)")
_DEFAULT_TIMEOUTS = {
    "ping": 15.0, "tracert": 45.0, "nslookup": 10.0, "systeminfo": 25.0,
    "get-computerinfo": 25.0, "get-winevent": 20.0, "get-childitem": 20.0,
}


class _BoundedCapture:
    """Drain a pipe continuously while retaining only a bounded prefix."""

    def __init__(self, pipe, limit: int):
        self.pipe = pipe
        self.limit = max(256, int(limit))
        self.data = bytearray()
        self.truncated = False
        self.thread = threading.Thread(target=self._read, daemon=True)
        self.thread.start()

    def _read(self):
        try:
            while True:
                chunk = self.pipe.read(8192)
                if not chunk:
                    break
                available = self.limit - len(self.data)
                if available > 0:
                    self.data.extend(chunk[:available])
                if len(chunk) > max(available, 0):
                    self.truncated = True
        except (OSError, ValueError):
            pass
        finally:
            try:
                self.pipe.close()
            except Exception:
                pass

    def finish(self):
        self.thread.join(timeout=2.0)
        return bytes(self.data).decode("utf-8", errors="replace"), self.truncated


def redact_secrets(text: str) -> str:
    if not text:
        return text
    return re.sub(
        r"(?i)(\b(?:[A-Za-z0-9_.-]*(?:api.?key|password|passwd|token|secret|credential|bearer)[A-Za-z0-9_.-]*)\b\s*[:=]\s*)([^\s,;]+)",
        r"\1[REDACTED]",
        text,
    )


def _tokens(command: str) -> list[str]:
    # The supported grammar does not need shell quoting, expansion, or operators.
    # Quotes are accepted only to keep paths/values with spaces as one token.
    import shlex
    try:
        return shlex.split(command, posix=False)
    except ValueError as exc:
        raise CommandRejected(f"Malformed command arguments: {exc}") from exc


def _unquote(value: str) -> str:
    if len(value) >= 2 and value[0] == value[-1] and value[0] in "\"'":
        return value[1:-1]
    return value


def _resolve_path_token(value: str) -> str:
    from execution.files import resolve_user_path
    path = _unquote(value)
    if not path or path.startswith(("HKLM:", "HKCU:", "Registry::")):
        raise CommandRejected("Registry paths are not supported by terminal file commands.")
    return resolve_user_path(path)


def _normalize_command(command: str, shell: str) -> tuple[str, str, PolicyLevel]:
    if not isinstance(command, str) or not command.strip():
        raise CommandRejected("A terminal command is required.")
    if len(command) > 1200:
        raise CommandRejected("Commands are limited to 1200 characters.")
    normalized_shell = str(shell or "").strip().casefold()
    if normalized_shell not in {"cmd", "powershell"}:
        raise CommandRejected("Supported shells are CMD and PowerShell.")
    if _SHELL_META.search(command):
        raise CommandRejected("Shell operators, multiline scripts, expansion, and command chaining are not allowed.")
    if re.search(r"(?i)\b(?:encodedcommand|frombase64string|invoke-expression|\biex\b)\b", command):
        raise CommandRejected("Encoded or dynamically evaluated commands are not allowed.")

    tokens = _tokens(command)
    if not tokens:
        raise CommandRejected("A terminal command is required.")
    command_token = _unquote(tokens[0])
    if re.search(r"[\\/:]", command_token) or not re.fullmatch(r"[A-Za-z][A-Za-z0-9.-]*", command_token):
        raise CommandRejected("Use an allowlisted command name, not an executable path or shell expression.")
    executable = command_token.casefold()
    executable = executable.removesuffix(".exe") if executable not in {"where.exe"} else executable
    if executable in _BLOCKED_COMMANDS:
        raise CommandRejected(f"'{executable}' is blocked by Echo's terminal policy.")

    risk = PolicyLevel.READ_ONLY
    if normalized_shell == "cmd":
        command_name = executable
        if command_name not in _CMD_READ_ONLY and command_name != "taskkill":
            raise CommandRejected(f"CMD command '{command_name}' is not on the allowlist.")
        if command_name == "taskkill":
            if not re.fullmatch(r"(?i)taskkill(?:\.exe)?\s+/PID\s+\d+(?:\s+/T)?(?:\s+/F)?", command.strip()):
                raise CommandRejected("taskkill is allowed only for one numeric PID with optional /T and /F flags.")
            risk = PolicyLevel.DESTRUCTIVE
        elif command_name == "echo":
            risk = PolicyLevel.LOW_RISK
        if command_name == "set":
            if len(tokens) != 2 or not re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]*", _unquote(tokens[1])):
                raise CommandRejected("Use 'set NAME' to inspect one non-secret environment variable; listing all variables is blocked.")
            if _SENSITIVE_ENV.search(_unquote(tokens[1])):
                raise CommandRejected("Secret-like environment variables cannot be displayed.")
        if command_name == "dir" and len(tokens) > 2:
            raise CommandRejected("CMD dir accepts at most one path; recursive and option-heavy scans are not allowed.")
        if command_name == "ipconfig" and any(_unquote(item).casefold() != "/all" for item in tokens[1:]):
            raise CommandRejected("Only the read-only 'ipconfig /all' operation is allowed.")
        if command_name in {"where", "where.exe"} and len(tokens) != 2:
            raise CommandRejected("CMD where is limited to one executable or file-name pattern.")
        if command_name in {"where", "where.exe"} and _unquote(tokens[1]).startswith(("/", "-")):
            raise CommandRejected("Recursive and option-based CMD where searches are not allowed.")
        if command_name == "dir" and len(tokens) == 2:
            if _unquote(tokens[1]).startswith(("/", "-")):
                raise CommandRejected("CMD dir accepts a path, not switches or recursive scans.")
            resolved = _resolve_path_token(tokens[1])
            command = f'dir "{resolved.replace(chr(34), "")}"'
        return command, command_name, risk

    if command_token.casefold().endswith(".exe"):
        raise CommandRejected("PowerShell command names must be approved cmdlets, not executable files.")
    command_name = executable
    if command_name in _POWERSHELL_DESTRUCTIVE:
        risk = PolicyLevel.DESTRUCTIVE
    elif command_name in _POWERSHELL_CONSEQUENTIAL:
        risk = PolicyLevel.CONSEQUENTIAL
    elif command_name in _POWERSHELL_READ_ONLY:
        risk = PolicyLevel.READ_ONLY
    else:
        raise CommandRejected(f"PowerShell command '{command_name}' is not on the allowlist.")

    lowered = command.casefold()
    if command_name in _POWERSHELL_DESTRUCTIVE | _POWERSHELL_CONSEQUENTIAL:
        # Prefer existing dedicated tools for state changes. Keep only exact,
        # confirmation-gated forms in the generic shell.
        if command_name == "stop-process" and not re.fullmatch(r"(?is)Stop-Process\s+-Id\s+\d+(?:\s+-Force)?", command.strip()):
            raise CommandRejected("Stop-Process is allowed only for one numeric process ID.")
        if command_name == "remove-item":
            raise CommandRejected("Use Echo's confirmed file tools for file deletion.")
        if command_name in {"start-service", "stop-service", "set-service"}:
            raise CommandRejected("Use Echo's confirmed Windows service tool for service changes.")
    if "get-winevent" == command_name:
        max_match = re.search(r"(?i)(?:-MaxEvents\s+)(\d+)", command)
        if max_match and int(max_match.group(1)) > 100:
            raise CommandRejected("Get-WinEvent is limited to 100 records per request.")
        if not max_match:
            command = command.rstrip() + " -MaxEvents 50"
    if command_name == "get-ciminstance":
        class_match = re.search(r"(?i)-ClassName\s+['\"]?([A-Za-z0-9_]+)", command)
        allowed_classes = {"Win32_OperatingSystem", "Win32_Processor", "Win32_ComputerSystem", "Win32_Service", "Win32_Process", "Win32_LogicalDisk"}
        if not class_match or class_match.group(1) not in allowed_classes:
            raise CommandRejected("Get-CimInstance requires an approved local read-only class name.")
    if command_name in {"get-item", "get-itemproperty", "get-childitem"}:
        path_match = re.search(r"(?i)(?:-LiteralPath|-Path)\s+(?:\"([^\"]*)\"|'([^']*)'|(\S+))", command)
        if path_match:
            path = next(group for group in path_match.groups() if group is not None)
            resolved = _resolve_path_token(path)
            command = command[:path_match.start()] + f"-Path '{resolved.replace(chr(39), chr(39) * 2)}'" + command[path_match.end():]
        elif len(tokens) > 1 and not _unquote(tokens[1]).startswith("-"):
            resolved = _resolve_path_token(tokens[1])
            command = tokens[0] + f" '{resolved.replace(chr(39), chr(39) * 2)}'" + " " + " ".join(tokens[2:])
        if re.search(r"(?i)\s-Recurse\b", command) and command_name == "get-childitem":
            depth = re.search(r"(?i)-Depth\s+(\d+)", command)
            if not depth or int(depth.group(1)) > 3:
                raise CommandRejected("Recursive terminal listings must specify -Depth from 1 to 3.")
    timeout = _DEFAULT_TIMEOUTS.get(command_name, 8.0)
    return command, command_name, risk


def validate_command(command: str, shell: str = "powershell") -> CommandPolicy:
    normalized, executable, risk = _normalize_command(command, shell)
    shell = str(shell).strip().casefold()
    timeout = _DEFAULT_TIMEOUTS.get(executable, 8.0)
    return CommandPolicy(shell, executable, risk, normalized, timeout)


def classify_command(command: str, shell: str = "powershell") -> PolicyLevel:
    """Return the risk tier for supported commands; malformed input is rejected."""
    return validate_command(command, shell).risk


def rejected_terminal_result(command: str, shell: str, reason: str) -> str:
    now = datetime.now(timezone.utc).isoformat()
    return TerminalResult(
        shell=str(shell), command=redact_secrets(str(command or ""))[:1200],
        stderr=str(reason)[:1000], started_at=now, completed_at=now,
        status=TerminalStatus.REJECTED.value,
    ).to_json()


def _limited_environment() -> dict[str, str]:
    # Keep standard Windows runtime variables needed by child processes, but
    # do not pass API keys, tokens, passwords, or application secrets onward.
    safe_names = {
        "PATH", "SYSTEMROOT", "WINDIR", "TEMP", "TMP", "USERPROFILE",
        "HOMEDRIVE", "HOMEPATH", "COMSPEC", "PATHEXT", "PROGRAMFILES",
        "PROGRAMFILES(X86)", "PROGRAMDATA", "APPDATA", "LOCALAPPDATA",
        "SYSTEMDRIVE",
    }
    result = {}
    for key, value in os.environ.items():
        if key.upper() in safe_names and not _SENSITIVE_ENV.search(key):
            result[key] = value
    return result


def _run_cmd_builtin(command: str, executable: str, cwd: str):
    tokens = _tokens(command)
    if executable == "echo":
        return " ".join(_unquote(item) for item in tokens[1:]), "", 0, False
    if executable == "set":
        name = _unquote(tokens[1])
        value = next((value for key, value in _limited_environment().items() if key.casefold() == name.casefold()), None)
        if value is None:
            return "", f"Environment variable '{name}' was not found.", 1, False
        return f"{name}={value}", "", 0, False
    if executable == "dir":
        from execution.files import resolve_user_path
        target = _unquote(tokens[1]) if len(tokens) > 1 else cwd
        path = resolve_user_path(target)
        if not os.path.isdir(path):
            return "", f"Directory does not exist: {path}", 1, False
        rows = []
        with os.scandir(path) as entries:
            for entry in entries:
                try:
                    suffix = "<DIR>" if entry.is_dir(follow_symlinks=False) else f"{entry.stat(follow_symlinks=False).st_size:>12}"
                    rows.append(f"{suffix}  {entry.name}")
                except OSError:
                    continue
        rows.sort(key=str.casefold)
        truncated = len(rows) > 200
        output = f"Directory of {path}\n" + "\n".join(rows[:200])
        return output, "Output was truncated." if truncated else "", 0, truncated
    return "", "Unsupported CMD built-in.", 1, False


def _system_executable(name: str) -> str:
    system_root = os.environ.get("SystemRoot") or os.environ.get("WINDIR")
    candidates = []
    if system_root:
        candidates.append(os.path.join(system_root, "System32", name + ".exe"))
    found = shutil.which(name + ".exe") or shutil.which(name)
    if found:
        candidates.append(found)
    for candidate in candidates:
        normalized = os.path.abspath(candidate)
        if not os.path.isfile(normalized):
            continue
        if system_root:
            root = os.path.normcase(os.path.abspath(system_root))
            path = os.path.normcase(normalized)
            if not (path.startswith(root + os.sep) or path == root):
                continue
        return normalized
    raise CommandRejected(f"Trusted Windows executable '{name}' was not found under the Windows system directory.")


def _terminated_pid(command: str) -> Optional[int]:
    match = (re.search(r"(?i)\btaskkill\s+/PID\s+(\d+)", command)
             or re.search(r"(?i)\bStop-Process\s+-Id\s+(\d+)", command))
    return int(match.group(1)) if match else None


def _terminate_process_tree(proc) -> None:
    try:
        if os.name == "nt":
            subprocess.run(
                ["taskkill.exe", "/F", "/T", "/PID", str(proc.pid)],
                capture_output=True, timeout=5, check=False,
                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
            )
        else:
            proc.terminate()
    except Exception:
        try:
            proc.kill()
        except Exception:
            pass


ACTIVE_PROCESSES = set()
_ACTIVE_LOCK = threading.RLock()
_CANCELLED_TASK_IDS = set()


def cancel_all_processes(task_id: str = None) -> int:
    """Request cancellation of one task's child or all controlled children, never Echo."""
    with _ACTIVE_LOCK:
        if task_id is not None:
            _CANCELLED_TASK_IDS.add(str(task_id))
            if len(_CANCELLED_TASK_IDS) > 512:
                _CANCELLED_TASK_IDS.pop()
        active = [
            proc for proc in ACTIVE_PROCESSES
            if task_id is None or getattr(proc, "echo_session_id", None) == task_id
        ]
    for proc in active:
        proc.cancellation_requested = True
    return len(active)


def execute_command(
    command: str,
    session_id: str = "default",
    shell: str = "powershell",
    cwd: str = None,
    timeout_seconds: float = None,
    _tool_executor_authorized: bool = False,
) -> str:
    """Execute one allowlisted CMD/PowerShell command and return a TerminalResult JSON object.

    This function is only callable through ToolExecutor by model tools. The
    private authorization argument is not present in the model-visible schema.
    """
    started_wall = datetime.now(timezone.utc).isoformat()
    started = time.monotonic()
    safe_command = redact_secrets(str(command or ""))[:1200]
    if not _tool_executor_authorized:
        return TerminalResult(shell=str(shell), command=safe_command,
                              stderr="Terminal commands must be dispatched through ToolExecutor.",
                              started_at=started_wall, completed_at=datetime.now(timezone.utc).isoformat(),
                              status=TerminalStatus.REJECTED.value).to_json()
    try:
        policy = validate_command(command, shell)
        session_id = str(session_id or "default")
        if not re.fullmatch(r"[A-Za-z0-9_.-]{1,64}", session_id):
            raise CommandRejected("Session IDs may contain letters, numbers, dot, underscore, or dash only.")
        try:
            timeout = float(timeout_seconds) if timeout_seconds is not None else min(COMMAND_TIMEOUT, policy.timeout_seconds)
        except (TypeError, ValueError) as exc:
            raise CommandRejected("Timeout must be a number greater than 0 and no more than 120 seconds.") from exc
        if not math.isfinite(timeout) or timeout <= 0 or timeout > 120:
            raise CommandRejected("Timeout must be greater than 0 and no more than 120 seconds.")
        if cwd:
            from execution.files import resolve_user_path
            actual_cwd = resolve_user_path(cwd)
        else:
            actual_cwd = terminal_manager.get_or_create_session(session_id, policy.shell).cwd
            actual_cwd = os.path.abspath(actual_cwd)
        if not os.path.isdir(actual_cwd):
            raise CommandRejected(f"Working directory does not exist or is not a directory: {actual_cwd}")

        session = terminal_manager.get_or_create_session(session_id, policy.shell, actual_cwd)
        session.cwd = actual_cwd
        session.state = "running"
        session.last_activity = time.time()

        with _ACTIVE_LOCK:
            was_cancelled = session_id in _CANCELLED_TASK_IDS
        if was_cancelled:
            return TerminalResult(
                shell=policy.shell, command=redact_secrets(policy.normalized_command), cwd=actual_cwd,
                stderr="Command cancelled before launch.", started_at=started_wall,
                completed_at=datetime.now(timezone.utc).isoformat(),
                duration=round(time.monotonic() - started, 3), cancelled=True,
                status=TerminalStatus.CANCELLED.value, task_id=session_id,
            ).to_json()

        if policy.shell == "cmd" and policy.executable in {"echo", "dir", "set"}:
            stdout, stderr, exit_code, truncated = _run_cmd_builtin(policy.normalized_command, policy.executable, actual_cwd)
            if len(stdout.encode("utf-8", errors="replace")) > MAX_COMMAND_OUTPUT:
                stdout = stdout.encode("utf-8", errors="replace")[:MAX_COMMAND_OUTPUT].decode("utf-8", errors="ignore")
                truncated = True
            if len(stderr.encode("utf-8", errors="replace")) > MAX_COMMAND_OUTPUT:
                stderr = stderr.encode("utf-8", errors="replace")[:MAX_COMMAND_OUTPUT].decode("utf-8", errors="ignore")
                truncated = True
            if truncated and "Output was truncated." not in stderr:
                stderr = (stderr + "\nOutput was truncated.").strip()
            status = TerminalStatus.SUCCEEDED if exit_code == 0 else TerminalStatus.FAILED
            session.last_command = policy.normalized_command
            session.last_exit_code = exit_code
            session.history.append(policy.normalized_command)
            session.history = session.history[-20:]
            return TerminalResult(
                shell=policy.shell, command=redact_secrets(policy.normalized_command), cwd=actual_cwd,
                stdout=redact_secrets(stdout)[:MAX_COMMAND_OUTPUT], stderr=redact_secrets(stderr)[:MAX_COMMAND_OUTPUT],
                exit_code=exit_code, started_at=started_wall,
                completed_at=datetime.now(timezone.utc).isoformat(),
                duration=round(time.monotonic() - started, 3), truncated=truncated,
                status=status.value, task_id=session_id,
            ).to_json()
        elif policy.shell == "cmd":
            executable = _system_executable(policy.executable.removesuffix(".exe"))
            argv = [executable] + [_unquote(token) for token in _tokens(policy.normalized_command)[1:]]
        else:
            system_root = os.environ.get("SystemRoot") or os.environ.get("WINDIR")
            executable = os.path.join(system_root, "System32", "WindowsPowerShell", "v1.0", "powershell.exe") if system_root else ""
            if not executable or not os.path.isfile(executable):
                raise CommandRejected("Windows PowerShell was not found.")
            argv = [executable, "-NoLogo", "-NoProfile", "-NonInteractive", "-Command", policy.normalized_command]
        creationflags = getattr(subprocess, "CREATE_NO_WINDOW", 0) if os.name == "nt" else 0
        proc = subprocess.Popen(
            argv, shell=False, cwd=actual_cwd, env=_limited_environment(),
            stdout=subprocess.PIPE, stderr=subprocess.PIPE, stdin=subprocess.DEVNULL,
            creationflags=creationflags,
        )
        proc.cancellation_requested = False
        with _ACTIVE_LOCK:
            ACTIVE_PROCESSES.add(proc)
        proc.echo_session_id = session_id
        session.current_pid = proc.pid
        out_capture = _BoundedCapture(proc.stdout, MAX_COMMAND_OUTPUT)
        err_capture = _BoundedCapture(proc.stderr, MAX_COMMAND_OUTPUT)

        deadline = time.monotonic() + timeout
        timed_out = cancelled = False
        while proc.poll() is None:
            with _ACTIVE_LOCK:
                task_cancelled = session_id in _CANCELLED_TASK_IDS
            if getattr(proc, "cancellation_requested", False) or task_cancelled:
                cancelled = True
                _terminate_process_tree(proc)
                break
            if time.monotonic() >= deadline:
                timed_out = True
                _terminate_process_tree(proc)
                break
            time.sleep(0.04)
        try:
            proc.wait(timeout=2)
        except subprocess.TimeoutExpired:
            try:
                proc.kill()
                proc.wait(timeout=2)
            except Exception:
                pass
        stdout, out_truncated = out_capture.finish()
        stderr, err_truncated = err_capture.finish()
        truncated = out_truncated or err_truncated
        stdout, stderr = redact_secrets(stdout), redact_secrets(stderr)
        if truncated:
            marker = "Output was truncated."
            stderr = (stderr + "\n" + marker).strip()
        if timed_out:
            stderr = (stderr + "\nCommand timed out.").strip()
        if cancelled:
            stderr = (stderr + "\nCommand cancelled by user.").strip()
        exit_code = proc.returncode
        if cancelled:
            status = TerminalStatus.CANCELLED
        elif timed_out:
            status = TerminalStatus.TIMED_OUT
        elif exit_code == 0:
            status = TerminalStatus.SUCCEEDED
        else:
            status = TerminalStatus.FAILED
        if status == TerminalStatus.SUCCEEDED and policy.requires_confirmation:
            pid = _terminated_pid(policy.normalized_command)
            if pid is not None:
                try:
                    import psutil
                    if psutil.pid_exists(pid):
                        exit_code = 1
                        stderr = (stderr + f"\nVerification failed: process {pid} is still running.").strip()
                        status = TerminalStatus.FAILED
                except Exception as exc:
                    exit_code = 1
                    stderr = (stderr + f"\nVerification failed for process {pid}: {exc}").strip()
                    status = TerminalStatus.FAILED
        result = TerminalResult(
            shell=policy.shell, command=redact_secrets(policy.normalized_command), cwd=actual_cwd,
            stdout=stdout, stderr=stderr, exit_code=exit_code,
            started_at=started_wall, completed_at=datetime.now(timezone.utc).isoformat(),
            duration=round(time.monotonic() - started, 3), timed_out=timed_out,
            cancelled=cancelled, truncated=truncated, status=status.value,
            task_id=session_id,
        )
        session.last_command = result.command
        session.last_exit_code = result.exit_code
        session.history.append(result.command)
        session.history = session.history[-20:]
        return result.to_json()
    except CommandRejected as exc:
        return TerminalResult(
            shell=str(shell), command=safe_command, stderr=str(exc),
            started_at=started_wall, completed_at=datetime.now(timezone.utc).isoformat(),
            duration=round(time.monotonic() - started, 3), status=TerminalStatus.REJECTED.value,
        ).to_json()
    except Exception as exc:
        return TerminalResult(
            shell=str(shell), command=safe_command,
            stderr=f"Terminal execution failed: {redact_secrets(str(exc))[:500]}",
            started_at=started_wall, completed_at=datetime.now(timezone.utc).isoformat(),
            duration=round(time.monotonic() - started, 3), status=TerminalStatus.FAILED.value,
        ).to_json()
    finally:
        if "proc" in locals():
            with _ACTIVE_LOCK:
                ACTIVE_PROCESSES.discard(proc)
            session.current_pid = None
            session.state = "idle"
