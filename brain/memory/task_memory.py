import os
import json
from typing import Optional, List, Dict, Any
from config.constants import DATABASE_DIR
from brain.agent.models import TaskState

class TaskMemory:
    """Persists active and completed TaskStates to disk."""
    
    def __init__(self, db_path: Optional[str] = None):
        if db_path is None:
            self.db_path = os.path.join(DATABASE_DIR, "tasks.json")
        else:
            self.db_path = db_path
            
        # Ensure directory exists
        os.makedirs(os.path.dirname(self.db_path), exist_ok=True)
        
        # Initialize if empty
        if not os.path.exists(self.db_path):
            self._save_all({"active_tasks": {}, "history": []})
            
    def _load_all(self) -> dict:
        try:
            with open(self.db_path, "r", encoding="utf-8") as f:
                data = json.load(f)
                # Migrate old format if needed
                if "active" in data:
                    active = data.pop("active")
                    data["active_tasks"] = {active["task_id"]: active} if active else {}
                    self._save_all(data)
                if "active_tasks" not in data:
                    data["active_tasks"] = {}
                return data
        except (json.JSONDecodeError, FileNotFoundError):
            return {"active_tasks": {}, "history": []}
            
    def _save_all(self, data: dict):
        with open(self.db_path, "w", encoding="utf-8") as f:
            json.dump(data, f, indent=2)

    def save_task(self, task: TaskState):
        """Save a task to memory. If terminal, moves to history. If active, updates active_tasks."""
        data = self._load_all()
        task_dict = task.to_dict()
        
        if task.is_terminal():
            # Clear active if it exists
            if task.task_id in data.get("active_tasks", {}):
                del data["active_tasks"][task.task_id]
            
            # Append to history
            history = data.get("history", [])
            # Update if already exists in history, otherwise append
            existing_idx = next((i for i, t in enumerate(history) if t["task_id"] == task.task_id), -1)
            if existing_idx >= 0:
                history[existing_idx] = task_dict
            else:
                history.append(task_dict)
                
            # Keep only last 50 tasks to save space
            data["history"] = history[-50:]
        else:
            # Task is active
            if "active_tasks" not in data:
                data["active_tasks"] = {}
            data["active_tasks"][task.task_id] = task_dict
            
        self._save_all(data)
        
    def load_active_task(self) -> Optional[TaskState]:
        """Loads the most recently updated active task, if any (for backward compat)."""
        tasks = self.load_all_active_tasks()
        if not tasks:
            return None
        return max(tasks, key=lambda t: t.updated_at)
        
    def load_all_active_tasks(self) -> List[TaskState]:
        """Loads all currently active or interrupted tasks."""
        data = self._load_all()
        tasks = []
        for task_dict in data.get("active_tasks", {}).values():
            try:
                tasks.append(TaskState.from_dict(task_dict))
            except Exception:
                continue
        return tasks
            
    def clear_active_task(self):
        """Clear all active tasks (e.g. user cancelled abruptly)."""
        data = self._load_all()
        if data.get("active_tasks"):
            history = data.get("history", [])
            for task_id, task_dict in data["active_tasks"].items():
                # Mark it interrupted and push to history
                task_dict["status"] = "interrupted"
                task_dict["interrupted"] = True
                history.append(task_dict)
            
            data["history"] = history[-50:]
            data["active_tasks"] = {}
            self._save_all(data)

    def get_summary(self) -> Optional[Dict[str, Any]]:
        """Returns a condensed summary of the active task for context building."""
        active = self.load_active_task()
        if not active:
            return None
            
        return {
            "task_id": active.task_id,
            "original_task": active.original_task,
            "status": active.status.value if hasattr(active.status, "value") else str(active.status),
            "step": active.current_step,
            "total_steps": active.total_steps,
            "interrupted": active.interrupted,
            "recent_failures": active.failures[-3:] if active.failures else []
        }

    def get_recent_completed_summary(self) -> Optional[Dict[str, Any]]:
        """Return a bounded summary of the latest successfully completed task."""
        history = self._load_all().get("history", [])
        for task in reversed(history):
            if task.get("status") != "completed":
                continue
            actions = []
            for record in task.get("action_history", [])[-8:]:
                action = record.get("action", "")
                result = record.get("result", "")
                if action or result:
                    actions.append(f"{action}: {result}"[:500])
            return {
                "task_id": task.get("task_id", ""),
                "original_task": task.get("original_task", ""),
                "result": task.get("final_result", ""),
                "actions": actions,
            }
        return None

    def get_task_by_id(self, task_id: str) -> Optional[Dict[str, Any]]:
        """Return a stored active or completed task for notification activation."""
        if not task_id:
            return None
        data = self._load_all()
        task = data.get("active_tasks", {}).get(str(task_id))
        if task is None:
            task = next((
                item for item in reversed(data.get("history", []))
                if str(item.get("task_id", "")) == str(task_id)
            ), None)
        return dict(task) if isinstance(task, dict) else None
