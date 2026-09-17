"""
execution/clipboard.py

Interact with the OS clipboard.
"""

import pyperclip

def read_clipboard() -> str:
    """Reads the current text from the clipboard."""
    try:
        text = pyperclip.paste()
        return text if text else "Clipboard is empty or does not contain text."
    except Exception as e:
        return f"Failed to read clipboard: {e}"

def write_clipboard(text: str) -> str:
    """Writes text to the clipboard."""
    try:
        pyperclip.copy(text)
        return "Successfully copied text to clipboard."
    except Exception as e:
        return f"Failed to write to clipboard: {e}"
