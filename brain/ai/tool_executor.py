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

    def _is_deterministic_consequential(self, name: str, arguments: dict) -> bool:
        """Determines if the action is consequential by inspecting the tool name and arguments."""
        # 1. Known dangerous tools that might bypass config
        dangerous_tools = {"execute_command", "write_clipboard"}
        if name in dangerous_tools:
            return True
            
        # 2. Check for money/transfer/payment keywords in text inputs or URLs
        consequential_keywords = [
            "buy", "pay", "purchase", "checkout", "transfer", "invest", 
            "submit payment", "send money", "confirm payment", "wire", "trade",
            "post", "publish", "send email", "password", "security setting"
        ]
        
        args_str = " ".join(str(v).lower() for v in arguments.values())
        if any(keyword in args_str for keyword in consequential_keywords):
            return True
            
        # 3. For click_web_element, we might just rely on the LLM flag or if the element is named similarly,
        # but since we only have echo_id here, we heavily rely on the args_str check (e.g. if text is passed) 
        # plus the explicit schema flag for clicks.
        if arguments.get("is_consequential_action") is True:
            return True
            
        return False

    def execute(self, name: str, arguments: dict) -> str:

        # Deterministic consequential action enforcement
        is_consequential = self._is_deterministic_consequential(name, arguments)

        if name in REQUIRES_CONFIRMATION or is_consequential:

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
            
            try:
                from execution.terminal import RequiresConfirmationException
                if isinstance(e, RequiresConfirmationException):
                    self.pending_action = {
                        "name": name,
                        "arguments": arguments
                    }
                    return (
                        "[This action requires the user to confirm before it "
                        "actually runs. Tell the user what you're about to do "
                        "and ask them to confirm - do NOT say it's done yet.]"
                    )
            except ImportError:
                pass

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
            # If the function accepts bypass_confirmation, inject it so it runs successfully
            if "bypass_confirmation" in function.__code__.co_varnames:
                action["arguments"]["bypass_confirmation"] = True
                
            return str(function(**action["arguments"]))
        except Exception as e:
            return f"Error running tool '{action['name']}': {e}"