import json
import os


class ProjectMemory:

    def __init__(self):

        self.file = "database/projects.json"

        if not os.path.exists(self.file):

            with open(self.file, "w") as f:
                json.dump({}, f)

    def remember(self, project):

        data = self.load()

        if project is None:
            return

        data[project] = {
            "last_seen": True
        }

        with open(self.file, "w") as f:
            json.dump(data, f, indent=4)

    def load(self):

        with open(self.file, "r") as f:
            return json.load(f)