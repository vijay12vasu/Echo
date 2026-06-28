class Relationship:

    def __init__(self):

        self.trust = 50
        self.friendship = 50
        self.strictness = 50

    def state(self):

        return {
            "trust": self.trust,
            "friendship": self.friendship,
            "strictness": self.strictness
        }