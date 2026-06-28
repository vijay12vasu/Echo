from brain.goals.models import Goal


class GoalStorage:

    def __init__(self):

        self.goals = []

    def add(self, goal: Goal):

        self.goals.append(goal)

    def all(self):

        return self.goals