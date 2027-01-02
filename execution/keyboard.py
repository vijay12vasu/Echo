import ctypes
import os
import time
import pyautogui
from config.settings import COMPUTER_CONTROL_DEBUG


def _log(msg: str):
    if COMPUTER_CONTROL_DEBUG:
        if msg.startswith("TYPE"):
            print("[Echo Control] Action: TYPE text (content hidden)")
        else:
            print(f"[Echo Control] Action: {msg}")


pyautogui.FAILSAFE = True

MAX_TEXT_LENGTH = 500

_KEYEVENTF_EXTENDEDKEY = 0x0001
_KEYEVENTF_KEYUP = 0x0002

_KEY_ALIASES = {
    "windows": "win",
    "window": "win",
    "winleft": "win",
    "lwin": "win",
    "super": "win",
    "meta": "win",
    "control": "ctrl",
    "ctrlleft": "ctrl",
    "lctrl": "ctrl",
    "altleft": "alt",
    "lalt": "alt",
    "shiftleft": "shift",
    "lshift": "shift",
    "return": "enter",
    "escape": "esc",
    "spacebar": "space",
    "del": "delete",
    "pgup": "pageup",
    "pgdn": "pagedown",
    "prtsc": "printscreen",
}

_WIN32_VK = {
    "win": 0x5B,
    "winleft": 0x5B,
    "winright": 0x5C,
    "ctrl": 0x11,
    "alt": 0x12,
    "shift": 0x10,
    "backspace": 0x08,
    "tab": 0x09,
    "enter": 0x0D,
    "esc": 0x1B,
    "space": 0x20,
    "pageup": 0x21,
    "pagedown": 0x22,
    "end": 0x23,
    "home": 0x24,
    "left": 0x25,
    "up": 0x26,
    "right": 0x27,
    "down": 0x28,
    "printscreen": 0x2C,
    "delete": 0x2E,
}
for _d in range(10):
    _WIN32_VK[str(_d)] = 0x30 + _d
for _c_idx, _ch in enumerate("abcdefghijklmnopqrstuvwxyz"):
    _WIN32_VK[_ch] = 0x41 + _c_idx
for _f in range(1, 13):
    _WIN32_VK[f"f{_f}"] = 0x6F + _f

_EXTENDED_KEYS = {
    "win", "winleft", "winright", "pageup", "pagedown",
    "end", "home", "left", "up", "right", "down",
    "printscreen", "delete",
}

# Explicitly allowed hotkeys/keys to prevent destructive or arbitrary long combinations
ALLOWED_KEYS = set(pyautogui.KEYBOARD_KEYS) | set(_WIN32_VK.keys()) | set(_KEY_ALIASES.keys())


def normalize_key_name(key: str) -> str:
    """Normalize key aliases to canonical Echo/Windows key names."""
    k = str(key or "").strip().lower()
    return _KEY_ALIASES.get(k, k)


def _win32_keybd_combo(keys: list[str]) -> bool:
    """Dispatch single or multi-key combos natively on Windows using Win32 virtual keys."""
    if os.name != "nt":
        return False
    if not all(k in _WIN32_VK for k in keys):
        return False
    try:
        user32 = ctypes.windll.user32
        # Press modifiers / leading keys in order
        for k in keys[:-1]:
            vk = _WIN32_VK[k]
            flags = _KEYEVENTF_EXTENDEDKEY if k in _EXTENDED_KEYS else 0
            user32.keybd_event(vk, 0, flags, 0)
            time.sleep(0.015)

        # Press and release main target key
        target = keys[-1]
        t_vk = _WIN32_VK[target]
        t_flags = _KEYEVENTF_EXTENDEDKEY if target in _EXTENDED_KEYS else 0
        user32.keybd_event(t_vk, 0, t_flags, 0)
        time.sleep(0.025)
        user32.keybd_event(t_vk, 0, t_flags | _KEYEVENTF_KEYUP, 0)
        time.sleep(0.015)

        # Release leading keys in reverse order
        for k in reversed(keys[:-1]):
            vk = _WIN32_VK[k]
            flags = _KEYEVENTF_EXTENDEDKEY if k in _EXTENDED_KEYS else 0
            user32.keybd_event(vk, 0, flags | _KEYEVENTF_KEYUP, 0)
            time.sleep(0.01)
        return True
    except Exception:
        return False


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
    norm = normalize_key_name(key)
    if norm not in ALLOWED_KEYS:
        return f"Error: '{key}' is not a valid or allowed key."

    _log(f"PRESS KEY: {norm}")
    if not _win32_keybd_combo([norm]):
        pyautogui.press("winleft" if norm == "win" else norm)
    return f"Pressed '{norm}'."


def hotkey(keys: list[str]) -> str:
    """Presses a combination of keys sequentially."""
    if len(keys) > 5:
        return "Error: Maximum of 5 keys allowed in a hotkey combination."

    normalized_keys = []
    for raw_k in keys:
        norm = normalize_key_name(raw_k)
        if norm not in ALLOWED_KEYS:
            return f"Error: '{raw_k}' is not a valid or allowed key."
        normalized_keys.append(norm)

    if not normalized_keys:
        return "Error: No keys provided."

    _log(f"HOTKEY: {'+'.join(normalized_keys)}")
    if not _win32_keybd_combo(normalized_keys):
        mapped = ["winleft" if k == "win" else k for k in normalized_keys]
        pyautogui.hotkey(*mapped)
    return f"Pressed hotkey: {'+'.join(normalized_keys)}."


def copy_text() -> str:
    hotkey(["ctrl", "c"])
    return "Pressed Ctrl+C to copy."


def paste_text() -> str:
    hotkey(["ctrl", "v"])
    return "Pressed Ctrl+V to paste."


def select_all() -> str:
    hotkey(["ctrl", "a"])
    return "Pressed Ctrl+A to select all."
