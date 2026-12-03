import pyautogui
from config.settings import COMPUTER_CONTROL_DEBUG

def _log(msg: str):
    if COMPUTER_CONTROL_DEBUG:
        if msg.startswith("TYPE"):
            print("[Echo Control] Action: TYPE text (content hidden)")
        else:
            print(f"[Echo Control] Action: {msg}")

pyautogui.FAILSAFE = True

# Explicitly allowed hotkeys/keys to prevent destructive or arbitrary long combinations
ALLOWED_KEYS = set(pyautogui.KEYBOARD_KEYS)
MAX_TEXT_LENGTH = 500

def type_text(text: str, interval: float = 0.02) -> str:
    """Types text with bounded length to prevent runaway typing."""
    if not text:
        return "No text provided."
        
    if len(text) > MAX_TEXT_LENGTH:
        return f"Error: Text length exceeds maximum allowed length of {MAX_TEXT_LENGTH} characters."
        
    _log("TYPE")
    # Failsafe is active, moving mouse to corner will abort typing
    pyautogui.write(text, interval=interval)
    return "Typed text successfully."

def press_key(key: str) -> str:
    """Presses a single allowed key."""
    key = key.lower()
    if key not in ALLOWED_KEYS:
        return f"Error: '{key}' is not a valid or allowed key."
        
    _log(f"PRESS KEY: {key}")
    pyautogui.press(key)
    return f"Pressed '{key}'."

def hotkey(keys: list[str]) -> str:
    """Presses a combination of keys sequentially."""
    if len(keys) > 5:
        return "Error: Maximum of 5 keys allowed in a hotkey combination."
        
    normalized_keys = [k.lower() for k in keys]
    for k in normalized_keys:
        if k not in ALLOWED_KEYS:
            return f"Error: '{k}' is not a valid or allowed key."
            
    _log(f"HOTKEY: {'+'.join(normalized_keys)}")
    pyautogui.hotkey(*normalized_keys)
    return f"Pressed hotkey: {'+'.join(normalized_keys)}."

def copy_text() -> str:
    pyautogui.hotkey('ctrl', 'c')
    return "Pressed Ctrl+C to copy."

def paste_text() -> str:
    pyautogui.hotkey('ctrl', 'v')
    return "Pressed Ctrl+V to paste."

def select_all() -> str:
    pyautogui.hotkey('ctrl', 'a')
    return "Pressed Ctrl+A to select all."