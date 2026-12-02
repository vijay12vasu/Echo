"""
TaskState state machine and data models for the Agent Orchestrator.

The orchestrator coordinates existing Planner/Executor systems. These models represent the *run-level* state that
sits above individual plan steps, and provides a persistent checkpointable state for long-running tasks.
"""

import uuid
import time
from enum import Enum
from typing import List, Optional, Dict, Any
from dataclasses import dataclass, field, asdict

@dataclass
class ActionResult:
    """Unified result structure returned by all ToolExecutor actions."""
    success: bool
    action: str
    request_id: Optional[str] = None
    result: Any = None
    error: Optional[str] = None
    error_type: Optional[str] = None
    retryable: bool = False
    requires_confirmation: bool = False
    duration: float = 0.0
    metadata: Dict[str, Any] = field(default_factory=dict)
    
    def to_dict(self) -> Dict[str, Any]:
        return asdict(self)

class TaskStatus(str, Enum):
    """Explicit state machine for a persistent autonomous task."""
    CREATED = "created"
    IDLE = "idle"
    ANALYZING = "analyzing"
    PLANNING = "planning"
    EXECUTING = "executing"
    OBSERVING = "observing"
    VERIFYING = "verifying"
    RECOVERING = "recovering"
    REPLANNING = "replanning"
    WAITING_CONFIRMATION = "waiting_confirmation"
    PAUSED = "paused"
    INTERRUPTED = "interrupted"
    COMPLETED = "completed"
    FAILED = "failed"
    CANCELLED = "cancelled"
    TIMED_OUT = "timed_out"

class FailureCategory(str, Enum):
    TRANSIENT = "transient"               # temporary failure
    STATE_CHANGED = "state_changed"       # stale state
    WRONG_STRATEGY = "wrong_strategy"     # validation failure
    MISSING_INFORMATION = "missing_information"
    PERMISSION_REQUIRED = "permission_required" # permission failure
    CONFIRMATION_REQUIRED = "confirmation_required" # confirmation required
    TIMEOUT = "timeout"                   # timeout
    UNAVAILABLE_RESOURCE = "unavailable_resource" # unavailable resource
    UNSUPPORTED_ACTION = "unsupported_action" # unsupported action
    HARD_FAILURE = "hard_failure"         # permanent failure
    CANCELLATION = "cancellation"         # cancellation
    UNKNOWN = "unknown"

@dataclass
class FailureRecord:
    task: str
    step: str
    action: str
    tool: str
    provider: str
    model: str
    error_type: str
    error_message: str
    timestamp: float
    attempt_number: int
    pre_context: Dict[str, Any] = field(default_factory=dict)
    post_context: Dict[str, Any] = field(default_factory=dict)
    recovery_strategy: str = ""
    recovery_result: str = ""
    final_outcome: str = ""
    duration: Optional[float] = None
    command: Optional[str] = None
    exit_code: Optional[int] = None
    stdout: Optional[str] = None
    stderr: Optional[str] = None
    verification_result: Optional[str] = None
    network_state: Optional[str] = None
    provider_health_state: Optional[str] = None
    
    def to_dict(self) -> Dict[str, Any]:
        return {k: v for k, v in self.__dict__.items()}

@dataclass
class ActionRecord:
    step_index: int
    action: str                       
    args_summary: str = ""            
    start_time: float = 0.0
    duration: float = 0.0
    result: str = ""
    verification_result: str = ""
    failure: Optional[str] = None
    recovery_attempted: bool = False
    provider: Optional[str] = None    
    structured_failure: Optional[FailureRecord] = None

    def to_dict(self) -> dict:
        d = asdict(self)
        if self.structured_failure:
            d['structured_failure'] = self.structured_failure.to_dict()
        return d

    @classmethod
    def from_dict(cls, d: dict) -> 'ActionRecord':
        if 'structured_failure' in d and d['structured_failure']:
            d['structured_failure'] = FailureRecord(**d['structured_failure'])
        return cls(**d)

@dataclass
class TaskState:
    """Represents one bounded autonomous execution session with persistence."""
    task_id: str = field(default_factory=lambda: str(uuid.uuid4())[:8])
    run_id: str = field(default_factory=lambda: str(uuid.uuid4()))
    original_task: str = ""
    status: TaskStatus = TaskStatus.CREATED
    current_step: int = 0
    total_steps: int = 0
    max_steps: int = 15               
    start_time: float = field(default_factory=time.monotonic)
    created_at: float = field(default_factory=time.time)
    updated_at: float = field(default_factory=time.time)
    timeout_seconds: float = 300.0    
    action_history: List[ActionRecord] = field(default_factory=list)
    failures: List[str] = field(default_factory=list)
    recovery_attempts: int = 0
    max_recovery_attempts: int = 3    
    replan_count: int = 0
    final_result: Optional[str] = None
    cancellation_requested: bool = False
    
    # New persistence fields
    current_plan_dict: Optional[dict] = None
    last_successful_action: Optional[str] = None
    last_failure: Optional[str] = None
    current_task_context: dict = field(default_factory=dict)
    interrupted: bool = False

    def is_terminal(self) -> bool:
        return self.status in (
            TaskStatus.COMPLETED,
            TaskStatus.FAILED,
            TaskStatus.CANCELLED,
            TaskStatus.TIMED_OUT,
        )

    def elapsed(self) -> float:
        return time.monotonic() - self.start_time

    def is_timed_out(self) -> bool:
        return self.elapsed() >= self.timeout_seconds

    def is_step_limit_reached(self) -> bool:
        return self.current_step >= self.max_steps

    def record_action(self, record: ActionRecord):
        self.action_history.append(record)
        self.updated_at = time.time()
        if not record.failure:
            self.last_successful_action = record.action
        else:
            self.last_failure = record.failure

    def _sanitize(self, text: str) -> str:
        """Strip anything that looks like an API key / secret."""
        if not text:
            return text
        import re
        return re.sub(r'(?:key|token|secret|password|api_key)\s*[:=]\s*\S+',
                       '[REDACTED]', text, flags=re.IGNORECASE)

    def summary(self) -> str:
        lines = [
            f"Task {self.task_id}",
            f"  Task: {self._sanitize(self.original_task[:120])}",
            f"  Status: {self.status.value}",
            f"  Steps: {self.current_step}/{self.total_steps} (max {self.max_steps})",
            f"  Recoveries: {self.recovery_attempts}/{self.max_recovery_attempts}",
            f"  Replans: {self.replan_count}",
        ]
        if self.final_result:
            lines.append(f"  Result: {self._sanitize(self.final_result[:200])}")
        return "\\n".join(lines)

    def to_dict(self) -> dict:
        d = asdict(self)
        d['status'] = self.status.value
        d['action_history'] = [a.to_dict() for a in self.action_history]
        # Redact any obvious secrets from plan dict just in case
        if self.current_plan_dict:
            # Plan serialization is handled externally, just store dict
            pass
        # Do NOT serialize massive raw screen images if they ended up in context
        if 'screenshot' in d.get('current_task_context', {}):
            del d['current_task_context']['screenshot']
        return d

    @classmethod
    def from_dict(cls, d: dict) -> 'TaskState':
        d['status'] = TaskStatus(d['status'])
        action_history = d.pop('action_history', [])
        obj = cls(**d)
        obj.action_history = [ActionRecord.from_dict(a) for a in action_history]
        return obj

# Backward compatibility alias during transition
AgentRun = TaskState
AgentRunStatus = TaskStatus
