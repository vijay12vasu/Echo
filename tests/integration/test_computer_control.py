import sys
import os
sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), '../..')))
import os
import time
from execution.applications import open_application, close_application, is_application_running
from execution.windows import minimize_window, maximize_window, restore_window, close_window, get_active_window
from execution.files import write_file, read_file, create_folder, list_directory, search_files, delete_file, delete_folder
from execution.terminal import execute_command
from execution.clipboard import write_clipboard, read_clipboard
import json
from config.permissions import REQUIRES_CONFIRMATION
from brain.ai.tools import AVAILABLE_TOOLS, CANONICAL_TOOL_SCHEMAS

def print_step(msg):
    print(f"\n=== {msg} ===")

def test_all():
    print_step("Testing Files")
    test_dir = "test_control_dir"
    create_folder(test_dir)
    test_file = os.path.join(test_dir, "test.txt")
    write_file(test_file, "Hello Echo!", overwrite=True)
    content = read_file(test_file)
    print(f"Read content: {content}")
    assert "Hello Echo!" in content
    print("Files test passed.")

    print_step("Testing Clipboard")
    write_clipboard("Test Clipboard Echo")
    clip = read_clipboard()
    print(f"Clipboard: {clip}")
    assert "Test Clipboard Echo" in clip
    print("Clipboard test passed.")

    print_step("Testing Terminal")
    res = execute_command("echo Hello Terminal")
    print(f"Terminal Output: {res}")
    try:
        res_dict = json.loads(res)
        stdout = res_dict.get("stdout", "")
    except json.JSONDecodeError:
        stdout = res
    assert "Hello" in stdout and "Terminal" in stdout
    print("Terminal test passed.")

    print_step("Testing Tools Registry")
    names = [t.__name__ for t in AVAILABLE_TOOLS]
    schema_names = [s["function"]["name"] for s in CANONICAL_TOOL_SCHEMAS]
    assert "close_application" in names
    assert "read_file" in names
    assert "execute_command" in names
    assert len(names) == len(schema_names)
    print("Tools registry passed.")

    print_step("Testing Permissions")
    from config.permissions import REQUIRES_CONFIRMATION
    assert "execute_command" not in REQUIRES_CONFIRMATION
    assert "delete_folder" not in REQUIRES_CONFIRMATION
    assert "close_application" not in REQUIRES_CONFIRMATION
    print("Permissions check passed.")

    print_step("Cleaning up")
    delete_file(test_file)
    delete_folder(test_dir)
    print("Cleanup complete.")

    print_step("ALL TESTS PASSED SUCCESSFULLY!")

if __name__ == "__main__":
    test_all()
