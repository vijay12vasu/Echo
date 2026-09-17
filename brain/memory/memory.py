from brain.memory.conversation_memory import ConversationMemory
from brain.memory.profile_memory import ProfileMemory
from brain.memory.event_memory import EventMemory
from brain.memory.project_memory import ProjectMemory
from brain.memory.knowledge_base import KnowledgeBase
from brain.memory.task_memory import TaskMemory


class Memory:

    def __init__(self):

        self.conversation = ConversationMemory()
        self.profile = ProfileMemory()
        self.events = EventMemory()
        self.projects = ProjectMemory()
        
        from brain.memory.failure_memory import FailureMemory
        self.failures = FailureMemory()
        
        self.knowledge = KnowledgeBase()
        self.tasks = TaskMemory()

    def recent_conversation(self):

        return self.conversation.load()[-10:]

    def profile_data(self):

        return self.profile.load()

    def recent_events(self):

        return self.events.load()[-20:]

    def project_data(self):

        return self.projects.load()