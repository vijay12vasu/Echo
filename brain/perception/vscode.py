import os


class VSCodeObserver:

    def observe(self, context):

        window = context.get("current_window", "")

        if "Code.exe" not in window:
            return None

        project = None

        if "echoAI" in window.lower():
            project = "EchoAI"

        return {
            "editor": "VS Code",
            "project": project,
            "window": window
        }