from collections import deque


class ConversationHistory:

    def __init__(self, limit=30):

        self.messages = deque(maxlen=limit)

    def add(self, role, message):

        self.messages.append({
            "role": role,
            "message": message
        })

    def recent(self):

        return list(self.messages)

    def clear(self):

        self.messages.clear()