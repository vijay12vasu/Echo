import time
from typing import Optional, Tuple
from brain.agent.models import TaskState, TaskStatus

class TaskResumptionEvaluator:
    """Evaluates whether an interrupted task can safely be resumed automatically."""

    def __init__(self, ai_router=None, observer=None):
        self.ai = ai_router
        self.observer = observer
        # If task is older than 2 hours, it's considered stale by default.
        self.STALE_THRESHOLD_SECONDS = 7200 

    def evaluate(self, task: TaskState, current_context: dict) -> Tuple[str, str]:
        """
        Evaluate if a task should be resumed.
        Returns (decision, reason).
        Decisions: "auto_resume", "prompt_user", "pause", "abandon"
        """
        if not task:
            return "abandon", "No task"

        # 1. Has too much time passed?
        time_since_update = time.time() - task.updated_at
        if time_since_update > self.STALE_THRESHOLD_SECONDS:
            return "pause", f"Task is too old ({time_since_update/3600:.1f} hours). Paused."

        # 2. Was it waiting for user confirmation?
        state = task.current_plan_dict.get("state") if task.current_plan_dict else None
        if task.status == TaskStatus.WAITING_CONFIRMATION or state == "waiting_for_permission":
            return "prompt_user", "Task was paused waiting for your confirmation."

        # 3. Check for specific browser/UI context invalidation
        if task.current_task_context:
            old_app = task.current_task_context.get("active_app")
            old_window = task.current_task_context.get("current_window")
            
            # Re-inspect external state (active windows)
            current_windows = current_context.get("all_windows", [])
            
            # If it was a browser/UI task and the window is totally gone, pause it.
            if old_app and old_app.lower() in ["chrome", "edge", "browser"]:
                return "prompt_user", "Task involves browser automation. Confirm it is still safe to resume."
            
            if old_window and old_window not in current_windows:
                # The window it was working on might be gone.
                return "prompt_user", f"The window '{old_window}' is no longer active. Safe to resume?"
        
        # 4. Background tasks that are safe can auto-resume (heuristic: didn't rely on UI state)
        if not task.current_task_context or "current_window" not in task.current_task_context:
            return "prompt_user", "Task was interrupted unexpectedly. Would you like to resume it?"
            
        return "prompt_user", "Task was interrupted unexpectedly. Would you like to resume it?"
