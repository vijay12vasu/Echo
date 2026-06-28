import json
import os
from datetime import datetime


class EventMemory:

    def __init__(self):

        self.file = "database/events.json"

        if not os.path.exists(self.file):
            with open(self.file, "w") as f:
                json.dump([], f)

    def add(self, event):

        with open(self.file, "r") as f:
            data = json.load(f)

        data.append({
            "time": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
            "event": event
        })

        data = data[-100:]

        with open(self.file, "w") as f:
            json.dump(data, f, indent=4)

    def load(self):

        with open(self.file, "r") as f:
            return json.load(f)