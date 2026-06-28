from brain.memory.conversation_memory import ConversationMemory
from brain.memory.profile_memory import ProfileMemory
from brain.memory.event_memory import EventMemory
from brain.memory.project_memory import ProjectMemory


class MemoryBrain:

    def __init__(self):

        self.conversation = ConversationMemory()
        self.profile = ProfileMemory()
        self.events = EventMemory()
        self.projects = ProjectMemory()

    def recent_conversation(self):

        return self.conversation.load()[-10:]

    def profile_data(self):

        return self.profile.load()

    def recent_events(self):

        return self.events.load()[-20:]

    def project_data(self):

        return self.projects.load()