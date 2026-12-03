"""Small per-task metadata store for controlled terminal invocations."""

import os
import threading
import time
from dataclasses import dataclass, field
from typing import Dict, List, Optional


@dataclass
class TerminalSession:
    session_id: str
    shell_type: str
    cwd: str
    last_command: Optional[str] = None
    last_exit_code: Optional[int] = None
    history: List[str] = field(default_factory=list)
    state: str = "idle"
    creation_time: float = field(default_factory=time.time)
    last_activity: float = field(default_factory=time.time)
    current_pid: Optional[int] = None


class TerminalManager:
    """Tracks command metadata; it does not launch or interpret commands."""

    def __init__(self):
        self.sessions: Dict[str, TerminalSession] = {}
        self._lock = threading.RLock()

    def get_or_create_session(self, session_id: str, shell_type: str = "powershell", default_cwd: str = None) -> TerminalSession:
        shell = str(shell_type or "").casefold()
        if shell not in {"cmd", "powershell"}:
            raise ValueError("Supported shells are CMD and PowerShell.")
        with self._lock:
            session = self.sessions.get(session_id)
            if session is None:
                if len(self.sessions) >= 128:
                    idle = [item for item in self.sessions.values() if item.state != "running"]
                    if not idle:
                        raise RuntimeError("The bounded terminal session store is full.")
                    oldest = min(idle, key=lambda item: item.last_activity)
                    self.sessions.pop(oldest.session_id, None)
                session = TerminalSession(session_id, shell, os.path.abspath(default_cwd or os.getcwd()))
                self.sessions[session_id] = session
            else:
                session.shell_type = shell
                if default_cwd:
                    session.cwd = os.path.abspath(default_cwd)
            return session

    def terminate_session(self, session_id: str):
        # Process lifecycle is owned by execution.terminal.cancel_all_processes().
        with self._lock:
            return self.sessions.pop(session_id, None)


terminal_manager = TerminalManager()
