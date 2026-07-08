"""
Central registry of tools Echo is allowed to offer to the AI model.

Why a separate registry instead of importing execution functions
straight into brain.py? Because Brain shouldn't need to know *what*
tools exist - only that it has some tools to offer. Keeping "what Echo
can actually do" in one small, reviewable list also means adding a new
capability later is a one-line change here, not a change to Brain's
control flow.

Next layer, not built yet: config/permissions.py should eventually
decide which of these tools can run automatically vs. which need
confirmation first. Opening an application is low-risk (same as you
double-clicking an icon), so no permission gate yet - but this will
matter once tools can do things like send messages or delete files.
"""

from execution.files import create_word_document
from execution.reminders import set_reminder
from execution.applications import open_application


AVAILABLE_TOOLS = [
    create_word_document,
    set_reminder,
    open_application,
]

TOOL_FUNCTIONS = {tool.__name__: tool for tool in AVAILABLE_TOOLS}


# Ollama and Gemini can both build a tool's description automatically
# just by reading a Python function's type hints and docstring. Groq's
# SDK can't do that - it needs the description written out by hand.
#
# IMPORTANT: if you add a new tool to AVAILABLE_TOOLS above, you must
# also add a matching entry here, or Groq simply won't know that tool
# exists.
GROQ_TOOL_SCHEMAS = [
    {
        "type": "function",
        "function": {
            "name": "create_word_document",
            "description": (
                "Create a Word (.docx) document containing a title and "
                "body text. Use this whenever the user asks to create, "
                "write, or save a Word document, report, or note as a "
                "file."
            ),
            "parameters": {
                "type": "object",
                "properties": {
                    "filename": {
                        "type": "string",
                        "description": (
                            "A short name for the file, without any "
                            "extension (for example 'meeting_notes'). "
                            "Do not include a folder path."
                        )
                    },
                    "title": {
                        "type": "string",
                        "description": "Heading text placed at the top of the document."
                    },
                    "content": {
                        "type": "string",
                        "description": (
                            "The body text of the document. Separate "
                            "paragraphs with newline characters."
                        )
                    }
                },
                "required": ["filename", "title", "content"]
            }
        }
    },
    {
        "type": "function",
        "function": {
            "name": "set_reminder",
            "description": (
                "Schedule a reminder that Echo will bring up on its own "
                "once it's due. Use this whenever the user asks to be "
                "reminded, notified, or told something at a later time."
            ),
            "parameters": {
                "type": "object",
                "properties": {
                    "message": {
                        "type": "string",
                        "description": "What Echo should say when the reminder fires."
                    },
                    "when": {
                        "type": "string",
                        "description": (
                            "When to remind the user. Either a clock time "
                            "today (e.g. '2pm', '14:30') or a relative "
                            "offset (e.g. 'in 20 minutes', 'in 1 hour')."
                        )
                    }
                },
                "required": ["message", "when"]
            }
        }
    },
    {
        "type": "function",
        "function": {
            "name": "open_application",
            "description": (
                "Opens a desktop application by name (e.g. 'chrome', "
                "'notepad', 'vscode', 'spotify'). Use this whenever the "
                "user asks to open, launch, or start an application."
            ),
            "parameters": {
                "type": "object",
                "properties": {
                    "app_name": {
                        "type": "string",
                        "description": "Name of the application to open."
                    }
                },
                "required": ["app_name"]
            }
        }
    }
]