class DecisionEngine:

    def decide(self, context, attention, goal):

        # Highest priority: distraction
        if goal["goal_state"] == "distracted":

            return {

                "action": "warn",

                "message": "You seem distracted."

            }

        # Productive work
        if attention["focus"] == "productive":

            return {

                "action": "none",

                "message": "Keep working."

            }

        # Unknown
        return {

            "action": "observe",

            "message": "Still observing."

        }