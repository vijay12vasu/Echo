from brain.memory.conversation_memory import ConversationMemory
from brain.memory.profile_memory import ProfileMemory
from brain.memory.event_memory import EventMemory
from brain.memory.project_memory import ProjectMemory
from brain.memory.knowledge_base import KnowledgeBase
from brain.memory.task_memory import TaskMemory
from brain.memory.style_profile import StyleProfile
from brain.memory.playbook import PlaybookStore, set_active_playbook_store


class Memory:

    def __init__(self):

        self.conversation = ConversationMemory()
        self.intentions = self.conversation.intentions
        self.profile = ProfileMemory()
        self.events = EventMemory()
        self.projects = ProjectMemory()
        self.style = StyleProfile()
        self.playbook = PlaybookStore()
        set_active_playbook_store(self.playbook)
        
        from brain.memory.failure_memory import FailureMemory
        self.failures = FailureMemory()
        
        self.knowledge = KnowledgeBase()
        self.tasks = TaskMemory()

        from brain.memory.identity_memory import IdentityMemory
        self.identity = IdentityMemory()

    def recent_conversation(self):

        return self.conversation.load()[-20:]

    def profile_data(self):

        return self.profile.load()

    def recent_events(self):

        return self.events.load()[-20:]

    def project_data(self):

        return self.projects.load()
