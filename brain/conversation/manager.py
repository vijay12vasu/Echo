from brain.conversation.history import ConversationHistory
from brain.conversation.relationship import Relationship
from brain.conversation.context import ConversationContext


class ConversationManager:

    def __init__(self):

        self.history = ConversationHistory()
        self.relationship = Relationship()
        self.context = ConversationContext()

    def prepare(self, user_message, brain_result):

        self.history.add("user", user_message)

        return {

            "history": self.history.recent(),

            "relationship": self.relationship.state(),

            "context": self.context.build(brain_result)

        }

    def remember_response(self, response):

        self.history.add("assistant", response)