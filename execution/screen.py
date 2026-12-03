"""
Lets Echo look at what's actually on your screen, not just the active
window's title. On-demand only: describe_screen() is a tool the AI
calls when you explicitly ask what's on your screen - nothing captures
or analyzes anything without you asking first.

Automatic background checking (silently refreshing without being
asked) was deliberately removed after weighing it against privacy -
screen content can include things like private/incognito browsing,
and there's no reliable way to detect "this window is currently
private" from outside the browser (incognito is a browser-level
history/cookie feature, not a screen-capture-level one - if it's
visible, a screenshot captures it exactly like anything else). Since
the harm from an unwanted capture is hard to undo, and the benefit of
automatic checking is comparatively small, on-demand-only is the
safer default.

Why a separate, dedicated GeminiModel instance here instead of reusing
the one in brain/ai/router.py: this uses Gemini's lighter Flash-Lite
tier specifically, so screen analysis draws from its own daily quota
and never competes with whatever model is handling your actual chat
replies.
"""

import time

from brain.ai.gemini import GeminiModel
from brain.ai.groq import GroqModel
from brain.vision.capture import capture_active_window, resize_for_vision
from brain.perception.active_window import get_active_window_info
from execution.ui_automation import UIAutomationManager


_VISION_PROMPT = (
    "Describe what's visible on this computer screen in 2-3 concise "
    "sentences. Focus on what the user is actively doing - the "
    "application in use, any visible code, errors, documents, or "
    "content - not generic details like wallpaper or icon layout. If "
    "there's an error message, exact code, or any other text that "
    "matters, quote it precisely as written rather than summarizing "
    "it loosely - getting the exact wording right matters more than "
    "brevity there."
)

_vision_model = GeminiModel(model="gemini-3.1-flash-lite")
_fast_router = GroqModel()

_MAX_WIDTH = 1280

# If the same window is still active and the last capture happened
# more recently than this, reuse the cached description instead of
# spending another API call. Only ever populated by an explicit ask -
# see the module docstring above for why automatic capture was removed.
_DEDUPE_SECONDS = 60

_last_description = None
_last_window = None
_last_capture_time = 0

# A manual, explicit off-switch - see pause_screen_access() /
# resume_screen_access() below. Distinct from "automatic checking is
# removed" above: this lets YOU deliberately block even the on-demand
# tool for a stretch of time (e.g. "I know I'll be doing something
# private for the next 20 minutes, don't let Echo look even if I
# accidentally ask").
_paused = False





def pause_screen_access():
    """Blocks describe_screen entirely until resume_screen_access() is
    called. Wired to a tray menu toggle - see interfaces/tray.py.
    """

    global _paused
    _paused = True


def resume_screen_access():

    global _paused
    _paused = False


def is_paused() -> bool:

    return _paused


def describe_screen() -> str:
    """Takes a screenshot of the user's screen right now and describes
    what's on it. Use this whenever the user asks what's on their
    screen, what they're looking at, or asks Echo to look at their
    screen.

    Reuses the last description instead of spending a new API call if
    the window hasn't changed and the last capture was recent.
    """

    # Must come before any reference to these names below - Python
    # requires "global" to appear before a variable is used anywhere
    # in the function, not just before it's assigned. Putting it here,
    # even though the early return path only reads these names, keeps
    # the whole function unambiguous rather than needing to reason
    # about which branch actually assigns vs. just reads.
    global _last_description, _last_window, _last_capture_time

    if _paused:
        return "Screen access is currently paused - the user has turned this off for now."

    try:
        metadata = get_active_window_info()
        current_window = metadata.get("title", "")
        app_name = metadata.get("app", "")
        
        recent_enough = (time.time() - _last_capture_time) < _DEDUPE_SECONDS
        if _last_description and current_window == _last_window and recent_enough:
            return _last_description
            
        # Level 1 + Level 2: Try Structured UI first
        ui_state = UIAutomationManager.get_instance().inspect_active_window_ui(max_depth=5)
        
        # Decide if we need visual escalation
        escalate_prompt = f"""
        User wants to know what's on the screen.
        Active Window: {current_window} ({app_name})
        Structured UI Dump:
        {ui_state}
        
        Is this text-based structural dump enough to answer 'what is on the screen?' 
        If it's mostly empty, or if it's a game, video, image editor, or complex custom UI, reply 'REQUIRE_VISION'.
        Otherwise, reply 'SUFFICIENT'.
        """
        try:
            decision = _fast_router.generate(escalate_prompt)
        except Exception:
            decision = "REQUIRE_VISION"
            
        if "REQUIRE_VISION" not in decision and "Failed" not in ui_state and len(ui_state) > 100:
            description = f"[Structured Summary (No Vision Needed)] Active App: {app_name}, Title: {current_window}. UI Elements: {ui_state[:500]}..."
            _last_description = description
            _last_window = current_window
            _last_capture_time = time.time()
            return description

        # Level 3 + Level 4: Targeted Capture & Vision Model
        screenshot = capture_active_window()
        screenshot = resize_for_vision(screenshot)

        description = _vision_model.describe_image(screenshot, _VISION_PROMPT)

        _last_description = description
        _last_window = current_window
        _last_capture_time = time.time()

        return description

    except Exception as e:

        return f"Couldn't read the screen: {e}"


def last_seen_summary() -> str:
    """What Brain injects into every regular chat prompt, so a plain
    follow-up question about something already seen ("what was that
    error again") can be answered directly from memory - zero new API
    call. Only ever reflects something YOU explicitly asked to see.
    """

    if _last_description is None:
        return "Echo hasn't looked at the screen yet this session."

    age_minutes = int((time.time() - _last_capture_time) / 60)

    return f"(captured {age_minutes} min ago, window: {_last_window}) {_last_description}"