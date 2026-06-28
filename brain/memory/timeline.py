class Timeline:

    def __init__(self):

        self.entries = []

    def add(self, event):

        self.entries.append(event)

    def history(self):

        return self.entries