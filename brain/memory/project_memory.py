import json
import os

from config.constants import PROJECTS_FILE


class ProjectMemory:

    def __init__(self):

        self.file = PROJECTS_FILE

        print(f"[ProjectMemory] Using file: {self.file}")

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

        with open(self.file, "r") as f:
            return json.load(f)