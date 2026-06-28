class AttentionEngine:

    PRODUCTIVE_APPS = {

        "Visual Studio Code",
        "PyCharm",
        "LeetCode",
        "ChatGPT",
        "GitHub",
        "Terminal"

    }

    DISTRACTING_APPS = {

        "Instagram",
        "Facebook",
        "YouTube"

    }

    def analyze(self, context):

        window = context.get("current_window", "")

        if any(app.lower() in window.lower() for app in self.PRODUCTIVE_APPS):

            return {

                "focus": "productive",

                "confidence": 0.9

            }

        if any(app.lower() in window.lower() for app in self.DISTRACTING_APPS):

            return {

                "focus": "distracted",

                "confidence": 0.9

            }

        return {

            "focus": "unknown",

            "confidence": 0.5

        }