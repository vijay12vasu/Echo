"""
Decides which tools must wait for the user to say "yes" before they
actually run, versus tools safe to run the moment the AI decides to
use them.

Empty for now - opening apps isn't risky enough to need confirmation.
This stays here so future tools (deleting files, sending messages,
anything harder to undo) have a one-line place to opt into
confirmation without touching AIRouter/ToolExecutor at all.
"""

REQUIRES_CONFIRMATION = set()