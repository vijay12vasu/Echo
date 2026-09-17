"""
Decides which tools must wait for the user to say "yes" before they
actually run, versus tools safe to run the moment the AI decides to
use them.

Real input synthesis (click/type/hotkey) goes here now that it's real
- these can submit forms, close dialogs, type into the wrong field, or
do something irreversible, unlike focus_window/open_application which
only ever bring something already on screen to the front. Mouse
movement alone (move_to, scroll) can't change any state, so it stays
ungated - same risk tier as focus_window.
"""

REQUIRES_CONFIRMATION = {
    "click_ui_element",
    "type_into_ui_element",
    "click_at",
    "type_text",
    "hotkey",
    "click_web_element",
    "type_into_web_element",
}