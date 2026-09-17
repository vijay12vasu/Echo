import os
import json
from typing import Dict, List, Optional
from brain.planner.models import Plan, PlanStep

WORKFLOWS_DIR = os.path.join("data", "workflows")

class WorkflowManager:
    def __init__(self):
        os.makedirs(WORKFLOWS_DIR, exist_ok=True)
        self.workflows: Dict[str, Plan] = {}
        self.load_all()

    def _get_file_path(self, name: str) -> str:
        # Simple slugification
        slug = name.lower().replace(" ", "_").replace("/", "_").replace("\\", "_")
        return os.path.join(WORKFLOWS_DIR, f"{slug}.json")

    def load_all(self):
        self.workflows.clear()
        if not os.path.exists(WORKFLOWS_DIR):
            return
            
        for filename in os.listdir(WORKFLOWS_DIR):
            if filename.endswith(".json"):
                name = filename[:-5].replace("_", " ")
                try:
                    plan = self.load(name)
                    if plan:
                        self.workflows[name] = plan
                except Exception as e:
                    print(f"Failed to load workflow {filename}: {e}")

    def load(self, name: str) -> Optional[Plan]:
        path = self._get_file_path(name)
        if not os.path.exists(path):
            # Try to find by checking workflows keys
            for w_name in self.workflows:
                if w_name.lower() == name.lower():
                    return self.workflows[w_name]
            return None

        with open(path, "r", encoding="utf-8") as f:
            data = json.load(f)

        plan = Plan(goal=data.get("goal", name))
        for step_data in data.get("steps", []):
            step = PlanStep(
                description=step_data.get("description", ""),
                tool_name=step_data.get("tool_name"),
                arguments=step_data.get("arguments", {})
            )
            plan.steps.append(step)
            
        return plan

    def save(self, name: str, plan: Plan):
        path = self._get_file_path(name)
        data = {
            "name": name,
            "goal": plan.goal,
            "steps": [
                {
                    "description": step.description,
                    "tool_name": step.tool_name,
                    "arguments": step.arguments
                }
                for step in plan.steps
            ]
        }
        with open(path, "w", encoding="utf-8") as f:
            json.dump(data, f, indent=4)
        
        self.workflows[name.lower()] = plan

    def delete(self, name: str) -> bool:
        path = self._get_file_path(name)
        if os.path.exists(path):
            os.remove(path)
            # Remove from cache if loaded
            keys_to_delete = [k for k in self.workflows if k.lower() == name.lower()]
            for k in keys_to_delete:
                del self.workflows[k]
            return True
        return False

    def list_workflows(self) -> List[str]:
        return list(self.workflows.keys())
        
    def execute(self, name: str, planner, context: dict) -> Plan:
        # Instead of actually running it here, we just return the Plan object
        # It's up to the caller to pass it to the Executor
        plan = self.load(name)
        return plan
