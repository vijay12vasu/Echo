class GoalDetector:

    PRODUCTIVE_KEYWORDS = {

        "echo",
        "python",
        "leetcode",
        "github",
        "coding",
        "programming",
        "visual studio code",
        "chatgpt"

    }

    DISTRACTION_KEYWORDS = {

        "instagram",
        "facebook",
        "shorts",
        "reels",
        "memes"

    }

    def detect(self, context):

        text = ""

        text += context.get("current_window", "") or ""

        browser = context.get("browser") or {}

        text += " "

        text += browser.get("title", "")

        text = text.lower()

        productive = any(
            word in text
            for word in self.PRODUCTIVE_KEYWORDS
        )

        distracted = any(
            word in text
            for word in self.DISTRACTION_KEYWORDS
        )

        if productive:

            return {

                "goal_state": "working",

                "confidence": 0.9

            }

        if distracted:

            return {

                "goal_state": "distracted",

                "confidence": 0.9

            }

        return {

            "goal_state": "unknown",

            "confidence": 0.5

        }