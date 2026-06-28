from datetime import datetime


class ContextBuilder:

    def build(self, perception):

        return {

            "time": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),

            **perception,

            "goal": None,

            "memory": {},

            "relationship": {},

            "state": {}

        }