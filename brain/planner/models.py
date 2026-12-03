import uuid
from enum import Enum
from typing import List, Optional, Dict, Any
from dataclasses import dataclass, field

class ExecutionState(str, Enum):
    OBSERVING = 'observing'
    THINKING = 'thinking'
    PLANNING = 'planning'
    ACTING = 'acting'
    VERIFYING = 'verifying'
    RECOVERING = 'recovering'
    COMPLETED = 'completed'
    FAILED = 'failed'
    CANCELLED = 'cancelled'
    WAITING_FOR_PERMISSION = 'waiting_for_permission'

class StepStatus(str, Enum):
    """Enumeration for the execution status of a plan step."""
    PENDING = "pending"
    RUNNING = "running"
    COMPLETED = "completed"
    SUCCESS = "success"
    FAILED = "failed"
    VERIFICATION_FAILED = "verification_failed"
    SKIPPED = "skipped"
    CANCELLED = "cancelled"

@dataclass
class PlanStep:
    """Represents a single, ordered step in a generated plan."""
    description: str
    tool_name: Optional[str] = None
    expected_result: Optional[str] = None
    verification_method: Optional[str] = None
    arguments: Dict[str, Any] = field(default_factory=dict)
    dependencies: List[str] = field(default_factory=list) # IDs of steps this step depends on
    step_id: str = field(default_factory=lambda: str(uuid.uuid4()))
    status: StepStatus = StepStatus.PENDING
    retry_count: int = 0
    result: Optional[str] = None

@dataclass
class Plan:
    """Represents the complete plan generated from a user request."""
    goal: str
    steps: List[PlanStep] = field(default_factory=list)
    cancelled: bool = False
    state: ExecutionState = ExecutionState.OBSERVING
