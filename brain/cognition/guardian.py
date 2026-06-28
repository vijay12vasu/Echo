class Guardian:

    def evaluate(self, context, attention, goal):

        # Productive work
        if goal["goal_state"] == "working":
            return {
                "interrupt": False,
                "reason": "User is working."
            }

        # Distraction
        if goal["goal_state"] == "distracted":
            return {
                "interrupt": True,
                "reason": "User is distracted."
            }

        # Unknown
        return {
            "interrupt": False,
            "reason": "Continue observing."
        }