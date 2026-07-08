"""
Executes tool calls requested by the model - or, for tools flagged in
config/permissions.py, holds the request instead of running it, so
Brain can ask the user to confirm first.

One shared instance is used across every provider and lives for the
whole life of Brain, not just one message (created once in
Brain.__init__, handed to AIRouter). That's what lets "yes" on message
2 find the action proposed on message 1 - the state has to outlive a
single call for confirmation to work at all.
"""

from brain.ai.tools import TOOL_FUNCTIONS
from config.permissions import REQUIRES_CONFIRMATION


class ToolExecutor:

    def __init__(self):

        # Set whenever a tool needing confirmation gets requested.
        # take_pending() reads and clears it in one step so a stale
        # pending action can never accidentally run twice.
        self.pending_action = None

    def execute(self, name: str, arguments: dict) -> str:

        if name in REQUIRES_CONFIRMATION:

            self.pending_action = {
                "name": name,
                "arguments": arguments
            }

            return (
                "[This action requires the user to confirm before it "
                "actually runs. Tell the user what you're about to do "
                "and ask them to confirm - do NOT say it's done yet.]"
            )

        function = TOOL_FUNCTIONS.get(name)

        if function is None:
            return f"Error: tool '{name}' is not available."

        try:

            result = function(**arguments)

            return str(result)

        except Exception as e:

            return f"Error running tool '{name}': {e}"

    def take_pending(self):
        """Returns the pending action (or None) and clears it - can
        only ever be consumed once."""

        pending = self.pending_action
        self.pending_action = None
        return pending

    def run_pending(self, action) -> str:
        """Actually performs a previously-held action, once the user
        has confirmed it. Bypasses the AI entirely - deterministic
        function call, nothing for the model to reason about."""

        function = TOOL_FUNCTIONS.get(action["name"])

        if function is None:
            return f"Error: tool '{action['name']}' is not available."

        try:
            return str(function(**action["arguments"]))
        except Exception as e:
            return f"Error running tool '{action['name']}': {e}"