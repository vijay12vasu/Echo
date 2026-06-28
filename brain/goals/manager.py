from brain.goals.storage import GoalStorage
from brain.goals.models import Goal


class GoalManager:

    def __init__(self):

        self.storage = GoalStorage()

        self.load_default_goals()

    def load_default_goals(self):

        self.storage.add(

            Goal(

                name="Build EchoAI",

                priority=10,

                keywords=[
                    "echo",
                    "python",
                    "vscode",
                    "github"
                ]

            )

        )

    def goals(self):

        return self.storage.all()