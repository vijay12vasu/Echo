import json
import os

from config.constants import CONVERSATIONS_FILE


class ConversationMemory:

    def __init__(self):

        self.file = CONVERSATIONS_FILE

        print(f"[ConversationMemory] Using file: {self.file}")

        if not os.path.exists(self.file):
            with open(self.file, "w") as f:
                json.dump([], f)

    def save(self, user, assistant):

        with open(self.file, "r") as f:
            data = json.load(f)

        data.append({

            "user": user,
            "assistant": assistant

        })

        data = data[-20:]

        with open(self.file, "w") as f:
            json.dump(data, f, indent=4)

    def load(self):

        with open(self.file, "r") as f:
            return json.load(f)