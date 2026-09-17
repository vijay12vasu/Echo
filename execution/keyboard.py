# execution/keyboard.py
"""
execution/keyboard.py

Real keyboard control, same reasoning as execution/mouse.py. Not yet
an AI tool - primitives only, pending the same confirmation-gating
decision noted there.
"""

import pyautogui
from config.settings import COMPUTER_CONTROL_DEBUG

def _log(msg: str):
    if COMPUTER_CONTROL_DEBUG:
        # Don't log the actual typed text for security reasons (passwords etc)
        if msg.startswith("TYPE"):
            print("[Echo Control] Action: TYPE text (content hidden)")
        else:
            print(f"[Echo Control] Action: {msg}")

pyautogui.PAUSE = 0.02


def type_text(text: str, interval: float = 0.02) -> str:
    """interval is delay between keystrokes - too fast (pyautogui's
    own default is 0) can make some apps drop characters."""
    _log("TYPE")
    pyautogui.write(text, interval=interval)
    return f"Typed: {text}"


def press_key(key: str) -> str:
    """e.g. 'enter', 'tab', 'esc', 'backspace' - see
    pyautogui.KEYBOARD_KEYS for the full valid list."""
    _log(f"PRESS KEY: {key}")
    pyautogui.press(key)
    return f"Pressed '{key}'."


def hotkey(keys: list[str]) -> str:
    """e.g. hotkey(['ctrl', 'c']) for copy. Takes a list rather than
    *args so this can be called by the AI tool-calling system, which
    invokes tools via function(**arguments)."""
    _log(f"HOTKEY: {'+'.join(keys)}")
    pyautogui.hotkey(*keys)
    return f"Pressed hotkey: {'+'.join(keys)}."


def copy_text() -> str:
    """Sends Ctrl+C to copy text."""
    pyautogui.hotkey('ctrl', 'c')
    return "Pressed Ctrl+C to copy."


def paste_text() -> str:
    """Sends Ctrl+V to paste text."""
    pyautogui.hotkey('ctrl', 'v')
    return "Pressed Ctrl+V to paste."


def select_all() -> str:
    """Sends Ctrl+A to select all."""
    pyautogui.hotkey('ctrl', 'a')
    return "Pressed Ctrl+A to select all."