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

        data[project] = {
            "last_seen": True
        }

        with open(self.file, "w") as f:
            json.dump(data, f, indent=4)

    def load(self):

        with open(self.file, "r") as f:
            return json.load(f)