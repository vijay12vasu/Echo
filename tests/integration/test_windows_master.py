import json
import os
import shutil
import time
from unittest.mock import patch
from execution.system import (
    get_hardware_profile, get_live_system_state, get_network_info,
    list_processes, get_process_info
)
from execution.files import (
    create_folder, write_file, read_file, rename_file, copy_file, move_file,
    delete_file, delete_folder, check_file_exists, get_file_info
)
from execution.terminal import execute_command, RequiresConfirmationException
from config.permissions import REQUIRES_CONFIRMATION

def print_step(msg):
    print(f"\n=== {msg} ===")

def test_observation_layer():
    print_step("Testing Observation Layer")
    
    # 1. Hardware & System
    hw = get_hardware_profile()
    assert "OS:" in hw, "Hardware profile should contain OS info"
    
    live = get_live_system_state()
    assert "CPU Usage:" in live, "Live state should contain CPU info"
    
    net = get_network_info()
    assert "Network Interfaces:" in net, "Network info should list interfaces"
    
    # 2. Processes
    procs = list_processes()
    assert "PID:" in procs, "Process list should contain PIDs"
    
    # 3. Get Process Info for a known process
    pid_str = str(os.getpid())
    proc_info = get_process_info(pid_str)
    assert "Memory:" in proc_info, f"Process info should contain Memory, got {proc_info}"
    
    print("Observation layer tests passed.")

def test_safe_file_actions():
    print_step("Testing Safe Actions")
    test_dir = "test_win_master"
    test_file = os.path.join(test_dir, "test.txt")
    renamed_file = os.path.join(test_dir, "renamed.txt")
    copy_dir = "test_win_master_copy"
    
    # Setup
    create_folder(test_dir)
    assert "True" in check_file_exists(test_dir), "Folder should exist"
    
    # Create & Write
    write_file(test_file, "Echo test", overwrite=True)
    assert "True" in check_file_exists(test_file), "File should exist"
    
    # File info
    info = get_file_info(test_file)
    assert "Size:" in info, "File info should contain size"
    
    # Rename
    rename_file(test_file, renamed_file)
    assert "True" in check_file_exists(renamed_file), "Renamed file should exist"
    
    # Copy
    copy_file(test_dir, copy_dir)
    assert "True" in check_file_exists(copy_dir), "Copied folder should exist"
    
    # Cleanup for safe tests
    shutil.rmtree(test_dir, ignore_errors=True)
    shutil.rmtree(copy_dir, ignore_errors=True)
    print("Safe actions tests passed.")

def test_destructive_actions_require_confirmation():
    print_step("Testing Destructive Action Confirmation")
    
    # Check permissions registry
    assert "delete_file" in REQUIRES_CONFIRMATION, "delete_file must require confirmation"
    assert "delete_folder" in REQUIRES_CONFIRMATION, "delete_folder must require confirmation"
    assert "terminate_process" in REQUIRES_CONFIRMATION, "terminate_process must require confirmation"
    assert "execute_command" not in REQUIRES_CONFIRMATION, "read-only terminal commands use risk-based confirmation"
    
    from brain.ai.tool_executor import ToolExecutor
    executor = ToolExecutor()
    
    # Destructive terminal operations wait for explicit user confirmation.
    res = executor.execute_action("execute_command", {"command": "taskkill /PID 12345 /F", "shell": "cmd"})
    assert res.requires_confirmation is True, "destructive terminal operations must require confirmation"
    
    res = executor.execute_action("delete_file", {"path": "dummy.txt"})
    assert res.requires_confirmation is True, "delete_file must require confirmation"
        
    print("Destructive actions confirmation check passed.")

def test_command_security():
    print_step("Testing Command Security")
    
    # Direct tool invocation is rejected; ToolExecutor is the sole gateway.
    result = json.loads(execute_command("hostname", shell="cmd"))
    assert result["status"] == "REJECTED"
        
    print("Command security tests passed.")

if __name__ == "__main__":
    test_observation_layer()
    test_safe_file_actions()
    test_destructive_actions_require_confirmation()
    test_command_security()
    print("\nALL WINDOWS MASTER TESTS PASSED SUCCESSFULLY!")
