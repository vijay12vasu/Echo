import json
import os

from config.constants import PROJECTS_FILE


class ProjectMemory:

    def __init__(self):

        self.file = PROJECTS_FILE

        print(f"[ProjectMemory] Using file: {self.file}")
        os.makedirs(os.path.dirname(os.path.abspath(self.file)), exist_ok=True)

        if not os.path.exists(self.file):

            with open(self.file, "w") as f:
                json.dump({}, f)

    def remember(self, project):

        data = self.load()

        if project is None:
            return

        import time
        if project not in data:
            data[project] = {
                "last_seen": time.time(),
                "current_focus": None,
                "recent_problems": [],
                "decisions": []
            }
        else:
            data[project]["last_seen"] = time.time()

        with open(self.file, "w") as f:
            json.dump(data, f, indent=4)

    def update_focus(self, project, focus):
        data = self.load()
        if project in data:
            import time
            data[project]["current_focus"] = focus
            data[project]["last_seen"] = time.time()
            with open(self.file, "w") as f:
                json.dump(data, f, indent=4)

    def add_problem(self, project, problem):
        data = self.load()
        if project in data:
            import time
            if "recent_problems" not in data[project]:
                data[project]["recent_problems"] = []
            if problem not in data[project]["recent_problems"]:
                data[project]["recent_problems"].append(problem)
            data[project]["last_seen"] = time.time()
            with open(self.file, "w") as f:
                json.dump(data, f, indent=4)

    def resolve_problem(self, project, problem):
        data = self.load()
        if project in data and "recent_problems" in data[project]:
            import time
            if problem in data[project]["recent_problems"]:
                data[project]["recent_problems"].remove(problem)
                data[project]["last_seen"] = time.time()
                with open(self.file, "w") as f:
                    json.dump(data, f, indent=4)

    def add_decision(self, project, decision):
        data = self.load()
        if project in data:
            import time
            if "decisions" not in data[project]:
                data[project]["decisions"] = []
            if decision not in data[project]["decisions"]:
                data[project]["decisions"].append(decision)
            data[project]["last_seen"] = time.time()
            with open(self.file, "w") as f:
                json.dump(data, f, indent=4)

    def load(self):
        try:
            with open(self.file, "r", encoding="utf-8") as f:
                data = json.load(f)
            return data if isinstance(data, dict) else {}
        except (OSError, json.JSONDecodeError):
            return {}

    def remove_project(self, project: str) -> bool:
        """Delete a tracked project entry cleanly."""
        data = self.load()
        target = str(project or "").strip()
        if target in data:
            data.pop(target, None)
            with open(self.file, "w", encoding="utf-8") as f:
                json.dump(data, f, indent=4)
            return True
        return False