import time
from unittest.mock import patch
from brain.ai.tool_executor import ToolExecutor
from execution.terminal import RequiresConfirmationException

def print_step(msg):
    print(f"\n=== {msg} ===")

def test_observation_layer():
    print_step("Testing Desktop Observation Layer")
    executor = ToolExecutor()
    
    res = executor.execute_action("get_screen_info", {})
    assert res.success is True
    assert "Primary Display:" in res.result
    
    res = executor.execute_action("get_active_window", {})
    assert res.success is True
    assert "Active Window" in res.result or "No active window" in res.result
    
    res = executor.execute_action("list_windows", {})
    assert res.success is True
    assert "Visible Usable Windows:" in res.result or "No open windows" in res.result
    
    res = executor.execute_action("get_cursor_position", {})
    assert res.success is True
    assert "x" in str(res.result)
    
    print("Observation tests passed.")

def test_mouse_control():
    print_step("Testing Mouse Control")
    executor = ToolExecutor()
    
    # 1. Coordinate Validation
    res = executor.execute_action("move_cursor", {"x": 999999, "y": 999999})
    assert "Error: Coordinates" in res.result
    
    # 2. Valid Move
    res = executor.execute_action("move_cursor", {"x": 100, "y": 100})
    assert res.success is True
    
    # 3. Confirmation required for click
    res = executor.execute_action("click", {"x": 100, "y": 100})
    assert res.requires_confirmation is True
    
    print("Mouse control tests passed.")

def test_keyboard_control():
    print_step("Testing Keyboard Control")
    executor = ToolExecutor()
    
    # 1. Valid Type (Needs confirmation)
    res = executor.execute_action("type_text", {"text": "hello"})
    assert res.requires_confirmation is True
    
    from execution.keyboard import press_key, hotkey
    
    # 2. Invalid Key directly
    res_key = press_key("invalid_key_name")
    assert "Error: 'invalid_key_name' is not a valid" in res_key
    
    # 3. Hotkey Limits directly
    res_hk = hotkey(["ctrl", "alt", "shift", "a", "b", "c"])
    assert "Error: Maximum of 5 keys allowed" in res_hk
    
    # 4. Confirmation required for keyboard tools
    assert executor.execute_action("press_key", {"key": "enter"}).requires_confirmation is True
    assert executor.execute_action("hotkey", {"keys": ["ctrl", "c"]}).requires_confirmation is True
    assert executor.execute_action("paste_text", {}).requires_confirmation is True
    
    print("Keyboard control tests passed.")

def test_window_control():
    print_step("Testing Window Control")
    executor = ToolExecutor()
    
    # Invalid target
    res = executor.execute_action("focus_window", {"app_name": "NonExistentApp999"})
    assert res.success is True
    assert "couldn't find a window" in res.result
    
    # Close window needs confirmation
    res = executor.execute_action("close_window", {"app_name": "test"})
    assert res.requires_confirmation is True
    
    print("Window control tests passed.")

if __name__ == "__main__":
    test_observation_layer()
    test_mouse_control()
    test_keyboard_control()
    test_window_control()
    print("\nALL COMPUTER CONTROL TESTS PASSED SUCCESSFULLY!")
