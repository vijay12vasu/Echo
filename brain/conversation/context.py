class ConversationContext:

    def build(self, brain_result):

        return {

            "goal": brain_result["goal"],

            "attention": brain_result["attention"],

            "guardian": brain_result["guardian"],

            "decision": brain_result["decision"]

        }