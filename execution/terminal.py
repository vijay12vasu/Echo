"""
execution/terminal.py

Controlled execution of terminal commands with safety policies, 
timeout handling, and structured results.
"""

import subprocess
import time
import json
import re
import os
from enum import Enum

ACTIVE_PROCESSES = set()

def cancel_all_processes():
    for proc in list(ACTIVE_PROCESSES):
        proc.cancellation_requested = True

from config.settings import COMMAND_TIMEOUT, MAX_COMMAND_OUTPUT

class PolicyLevel(Enum):
    SAFE = "SAFE"
    CAUTION = "CAUTION"
    DANGEROUS = "DANGEROUS"

class RequiresConfirmationException(Exception):
    pass

def classify_command(command: str) -> PolicyLevel:
    cmd_lower = command.lower()
    
    # Dangerous patterns
    dangerous_patterns = [
        r"\brm\s+-rf\b",
        r"\bformat\b",
        r"\bshutdown\b",
        r"\breboot\b",
        r"\breg\s+delete\b",
        r"\bdel\s+/f\s+/s\s+/q\b", # destructive delete
        r"\bStop-Service\s+.*defender\b"
    ]
    
    for pattern in dangerous_patterns:
        if re.search(pattern, cmd_lower):
            return PolicyLevel.DANGEROUS
            
    # Caution patterns
    caution_patterns = [
        r"\breg\s+add\b",
        r"\bnetsh\b",
        r"\bSet-ExecutionPolicy\b"
    ]
    
    for pattern in caution_patterns:
        if re.search(pattern, cmd_lower):
            return PolicyLevel.CAUTION
            
    return PolicyLevel.SAFE

def redact_secrets(text: str) -> str:
    if not text:
        return text
    # Simple regex to redact potential secrets (tokens, passwords, keys)
    # Match patterns like: api_key="sk-...", password = "...", bearer ...
    redacted = re.sub(
        r'(?i)(api_key|apikey|password|passwd|token|secret|bearer)[\s\'"]*[:=][\s\'"]*([^\s\'"]+)',
        r'\1=[REDACTED]',
        text
    )
    return redacted

def execute_command(command: str, shell: str = "powershell", cwd: str = None, env: dict = None, timeout_seconds: int = None, bypass_confirmation: bool = False) -> str:
    """
    Executes a shell command internally.
    Returns a JSON string with structured results.
    """
    if not bypass_confirmation:
        policy = classify_command(command)
        if policy == PolicyLevel.DANGEROUS:
            raise RequiresConfirmationException(f"Command classified as DANGEROUS: {command}")

    timeout = timeout_seconds if timeout_seconds is not None else COMMAND_TIMEOUT
    
    start_time = time.monotonic()
    
    creationflags = 0
    if os.name == 'nt':
        creationflags = subprocess.CREATE_NO_WINDOW
        
    actual_command = command
    
    if shell.lower() == "powershell":
        # Run powershell with command
        actual_command = f'powershell -NoProfile -NonInteractive -Command "{command}"'
    elif shell.lower() == "python":
        actual_command = f'python -c "{command}"'
    # cmd is default for subprocess.run(shell=True), but we can explicit it
    elif shell.lower() == "cmd":
        actual_command = f'cmd /c "{command}"'
        
    full_env = os.environ.copy()
    if env:
        full_env.update(env)
        
    result_dict = {
        "success": False,
        "exit_code": -1,
        "stdout": "",
        "stderr": "",
        "duration": 0.0,
        "shell": shell,
        "cwd": cwd or os.getcwd(),
        "timed_out": False,
        "cancelled": False
    }
    
    def kill_process_tree(pid: int):
        import subprocess
        try:
            subprocess.run(f"taskkill /F /T /PID {pid}", shell=True, capture_output=True)
        except Exception:
            pass

    try:
        proc = subprocess.Popen(
            actual_command,
            shell=True,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            cwd=cwd,
            env=full_env,
            creationflags=creationflags
        )
        
        ACTIVE_PROCESSES.add(proc)
        
        # Wait loop to allow cancellation
        start_wait = time.monotonic()
        while proc.poll() is None:
            if getattr(proc, 'cancellation_requested', False):
                kill_process_tree(proc.pid)
                result_dict["cancelled"] = True
                result_dict["stderr"] = "Command cancelled by user."
                break
                
            if time.monotonic() - start_wait > timeout:
                kill_process_tree(proc.pid)
                raise subprocess.TimeoutExpired(actual_command, timeout, b"", b"")
                
            time.sleep(0.1)
            
        if not result_dict["cancelled"]:
            stdout_data, stderr_data = proc.communicate()
            
            result_dict["exit_code"] = proc.returncode
            result_dict["success"] = (proc.returncode == 0)
            
            stdout = redact_secrets(stdout_data.strip()) if stdout_data else ""
            stderr = redact_secrets(stderr_data.strip()) if stderr_data else ""
            
            if len(stdout) > MAX_COMMAND_OUTPUT:
                stdout = stdout[:MAX_COMMAND_OUTPUT] + f"\n...[Truncated {len(stdout) - MAX_COMMAND_OUTPUT} chars]"
                
            if len(stderr) > MAX_COMMAND_OUTPUT:
                stderr = stderr[:MAX_COMMAND_OUTPUT] + f"\n...[Truncated {len(stderr) - MAX_COMMAND_OUTPUT} chars]"
                
            result_dict["stdout"] = stdout
            result_dict["stderr"] = stderr
            
    except subprocess.TimeoutExpired as e:
        result_dict["timed_out"] = True
        
        stdout = redact_secrets(e.stdout.decode('utf-8', errors='replace').strip()) if e.stdout else ""
        stderr = redact_secrets(e.stderr.decode('utf-8', errors='replace').strip()) if e.stderr else ""
        
        if len(stdout) > MAX_COMMAND_OUTPUT:
            stdout = stdout[:MAX_COMMAND_OUTPUT] + "\n...[Truncated]"
        if len(stderr) > MAX_COMMAND_OUTPUT:
            stderr = stderr[:MAX_COMMAND_OUTPUT] + "\n...[Truncated]"
            
        result_dict["stdout"] = stdout
        result_dict["stderr"] = stderr
        result_dict["stderr"] += "\nError: Command timed out."
        
    except Exception as e:
        result_dict["stderr"] = f"Failed to execute command: {e}"
        
    finally:
        if 'proc' in locals() and proc in ACTIVE_PROCESSES:
            ACTIVE_PROCESSES.remove(proc)
        
    duration = time.monotonic() - start_time
    result_dict["duration"] = round(duration, 2)
    
    return json.dumps(result_dict)
