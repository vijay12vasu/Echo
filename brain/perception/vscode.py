import os


class VSCodeObserver:

    def observe(self, context):

        window = context.get("current_window", "")

        if "Code.exe" not in window:
            return None

        project = None

        if "Echo" in window.lower():
            project = "Echo"

        return {
            "editor": "VS Code",
            "project": project,
            "window": window
        }