from typing import Callable, Optional
from brain.cognition.identity_model import IdentityModel
from brain.memory.identity_memory import IdentityMemory
from brain.presence.event_bus import PresenceEventBus, PresenceEvent
from brain.agent.models import TaskStatus

class SelfModelService:
    """
    Mediates access to the IdentityModel, ensuring controlled state transitions
    and bridging changes to the UI via an event callback.
    """
    def __init__(self, memory_service):
        self.memory_service = memory_service
        self.identity_memory: IdentityMemory = memory_service.identity
        self.model: IdentityModel = self.identity_memory.load()
        
        self.on_state_changed: Optional[Callable[[dict], None]] = None
        
        # Subscribe to Orchestrator events
        bus = PresenceEventBus()
        bus.subscribe("task_started", self._on_task_started)
        bus.subscribe("task_completed", self._on_task_completed)
        bus.subscribe("task_failed", self._on_task_failed)

    def get_snapshot(self) -> dict:
        """Returns a safe, read-only dictionary snapshot of current self-state."""
        return self.model.to_dict()

    def persist(self):
        """Forces persistence of the current state."""
        self.identity_memory.save(self.model)

    def restore(self):
        """Reloads the state from disk."""
        self.model = self.identity_memory.load()
        self._notify_changed()

    def _notify_changed(self):
        """Invoke callback if UI is listening."""
        if self.on_state_changed:
            self.on_state_changed(self.get_snapshot())

    # --- Event Handlers ---

    def _on_task_started(self, event: PresenceEvent):
        task_desc = event.data.get("task", "Unknown task")
        self.model.current_active_task = task_desc
        self.model.current_priorities = ["Working on current task", "Awaiting feedback"]
        self._notify_changed()
        self.persist()

    def _on_task_completed(self, event: PresenceEvent):
        task_desc = event.data.get("task", "Unknown task")
        self.model.record_success(f"Completed: {task_desc}")
        self.model.current_active_task = "Waiting for a task"
        self.model.current_priorities = ["Ready to assist"]
        self._notify_changed()
        self.persist()

    def _on_task_failed(self, event: PresenceEvent):
        task_desc = event.data.get("task", "Unknown task")
        status = event.data.get("status")
        
        if status == TaskStatus.CANCELLED:
            self.model.record_failure(f"Cancelled: {task_desc}")
            self.model.current_active_task = "Waiting for a task"
        elif status == TaskStatus.TIMED_OUT:
            self.model.record_failure(f"Timed out: {task_desc}")
            self.model.current_active_task = "Waiting for a task"
        else:
            self.model.record_failure(f"Failed: {task_desc}")
            self.model.current_active_task = "Waiting for a task"
            
        self.model.current_priorities = ["Ready to assist"]
        self._notify_changed()
        self.persist()

    # --- Controlled Mutations ---

    def start_task(self, task_description: str):
        self.model.current_active_task = task_description
        self._notify_changed()

    def set_priority(self, priorities: list[str]):
        self.model.current_priorities = priorities
        self._notify_changed()

    def record_success(self, summary: str):
        self.model.record_success(summary)
        self._notify_changed()

    def record_failure(self, summary: str):
        self.model.record_failure(summary)
        self._notify_changed()

    def record_cancellation(self):
        self.model.record_failure("Task cancelled by user.")
        self.model.current_active_task = "Waiting for a task"
        self._notify_changed()

    def record_uncertainty(self, topic: str):
        self.model.record_uncertainty(topic)
        self._notify_changed()

    def reset_transient_state(self):
        self.model.reset_transient_state()
        self._notify_changed()
