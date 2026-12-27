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

from enum import Enum

REQUIRES_CONFIRMATION = {
    # UI Interaction
    "click",
    "type_text",
    "hotkey",
    "press_key",
    "paste_text",
    "close_window",

    # Web Interaction
    "click_web_element",
    "type_into_web_element",

    # File Modification
    "write_file",
    "append_file",
    "delete_file",
    "delete_folder",
    "rename_file",
    "move_file",
    "copy_file",

    # Process
    "terminate_process",
    "manage_windows_service",

    # Power & Destructive Trash / Cleanup
    "shutdown_pc",
    "restart_pc",
    "empty_recycle_bin",
    "clear_storage_category",
}class FileWriteRisk(str, Enum):
    CREATE_NEW_FILE = "CREATE_NEW_FILE"
    OVERWRITE_EXISTING_FILE = "OVERWRITE_EXISTING_FILE"
    APPEND_EXISTING_FILE = "APPEND_EXISTING_FILE"
    OTHER_WRITE_OPERATION = "OTHER_WRITE_OPERATION"


def classify_file_write_risk(name: str, *, target_exists: bool = False, overwrite: bool = False) -> FileWriteRisk:
    """Classify file writes; ToolExecutor applies the trusted-intent exception."""
    if name == "append_file":
        return FileWriteRisk.APPEND_EXISTING_FILE
    if name != "write_file":
        return FileWriteRisk.OTHER_WRITE_OPERATION
    if target_exists or overwrite:
        return FileWriteRisk.OVERWRITE_EXISTING_FILE
    return FileWriteRisk.CREATE_NEW_FILE
