import time
import json
import pytest
import subprocess
import os
import sys
from brain.ai.tool_executor import ToolExecutor
from execution.ui_automation import UIAutomationManager

TEST_APP_CODE = """
Add-Type -AssemblyName System.Windows.Forms
Add-Type -AssemblyName System.Drawing

$form = New-Object System.Windows.Forms.Form
$form.Text = "Echo Test App"
$form.Size = New-Object System.Drawing.Size(300,400)

$label = New-Object System.Windows.Forms.Label
$label.Text = "Status: Ready"
$label.Location = New-Object System.Drawing.Point(10, 10)
$label.Size = New-Object System.Drawing.Size(200, 20)
$form.Controls.Add($label)

$entry = New-Object System.Windows.Forms.TextBox
$entry.Location = New-Object System.Drawing.Point(10, 40)
$entry.Size = New-Object System.Drawing.Size(200, 20)
$entry.Name = "test_input"
$form.Controls.Add($entry)

# Unique Button
$btnUnique = New-Object System.Windows.Forms.Button
$btnUnique.Text = "UniqueSubmit"
$btnUnique.Location = New-Object System.Drawing.Point(10, 70)
$btnUnique.Add_Click({ $label.Text = "Status: Submitted " + $entry.Text })
$form.Controls.Add($btnUnique)

# Ambiguous Button 1
$btnAmb1 = New-Object System.Windows.Forms.Button
$btnAmb1.Text = "Submit"
$btnAmb1.Location = New-Object System.Drawing.Point(10, 100)
$form.Controls.Add($btnAmb1)

# Ambiguous Button 2
$btnAmb2 = New-Object System.Windows.Forms.Button
$btnAmb2.Text = "Submit"
$btnAmb2.Location = New-Object System.Drawing.Point(10, 130)
$form.Controls.Add($btnAmb2)

# Disabled Button
$btnDisabled = New-Object System.Windows.Forms.Button
$btnDisabled.Text = "DisabledButton"
$btnDisabled.Location = New-Object System.Drawing.Point(10, 160)
$btnDisabled.Enabled = $false
$form.Controls.Add($btnDisabled)

# Password Field
$pwd = New-Object System.Windows.Forms.TextBox
$pwd.PasswordChar = '*'
$pwd.Text = "secret"
$pwd.Name = "pin_field"
$pwd.AccessibleName = "PIN"
$pwd.Location = New-Object System.Drawing.Point(10, 190)
$form.Controls.Add($pwd)

# Self-Destructing Stale Button
$btnStale = New-Object System.Windows.Forms.Button
$btnStale.Text = "StaleButton"
$btnStale.Location = New-Object System.Drawing.Point(10, 220)
$btnStale.Add_Click({ $form.Controls.Remove($btnStale) })
$form.Controls.Add($btnStale)

$form.ShowDialog() | Out-Null
"""

@pytest.fixture(scope="module")
def test_app():
    test_script_path = os.path.join(os.path.dirname(__file__), "test_app_gui.ps1")
    with open(test_script_path, "w") as f:
        f.write(TEST_APP_CODE)
        
    proc = subprocess.Popen(["powershell", "-ExecutionPolicy", "Bypass", "-File", test_script_path])
    import pygetwindow as gw
    deadline = time.monotonic() + 12.0
    while time.monotonic() < deadline:
        if gw.getWindowsWithTitle("Echo Test App"):
            time.sleep(0.3)
            break
        time.sleep(0.2)
    yield
    proc.terminate()
    if os.path.exists(test_script_path):
        os.remove(test_script_path)

def test_semantic_ui_observation(test_app):
    executor = ToolExecutor()
    
    # 1. Focus window (might fail in CI to steal focus)
    res = executor.execute_action("focus_window", {"app_name": "Echo Test App"})
    
    # 2. Inspect active window UI explicitly by name
    res = executor.execute_action("inspect_active_window_ui", {"window_name": "Echo Test App"})
    assert res.success is True
    data = json.loads(res.result)
    assert "Echo Test App" in data["window"]["title"]
    
    elements = data["elements"]
    assert len(elements) > 0
    names = [e["name"] for e in elements if "name" in e]
    assert "Submit" in names
    
def test_semantic_target_resolution(test_app):
    executor = ToolExecutor()
    executor.execute_action("focus_window", {"app_name": "Echo Test App"})
    
    # Missing target
    res = executor.execute_action("click_ui_element", {"element_description": '{"name": "NonExistentButton"}', "window_name": "Echo Test App"})
    assert res.success is False
    assert res.error_type == "TARGET_NOT_FOUND"
    
    # Ambiguous target
    res = executor.execute_action("click_ui_element", {"element_description": '{"name": "Submit"}', "window_name": "Echo Test App"})
    assert res.success is False
    assert res.error_type == "TARGET_AMBIGUOUS"

    # Disabled target
    res = executor.execute_action("click_ui_element", {"element_description": '{"name": "DisabledButton"}', "window_name": "Echo Test App"})
    assert res.success is False
    assert res.error_type == "TARGET_DISABLED"

    # Wrong window
    res = executor.execute_action("click_ui_element", {"element_description": '{"name": "UniqueSubmit"}', "window_name": "NonExistentAppWindow"})
    assert res.success is False
    assert res.error_type == "WRONG_WINDOW"
    
    # Stale target
    # Click StaleButton, which removes itself
    proposal = executor.execute_action("click_ui_element", {"element_description": '{"name": "StaleButton"}', "window_name": "Echo Test App", "bypass_confirmation": True})
    assert proposal.requires_confirmation is True
    res = executor.run_pending_action(executor.take_pending())
    assert res.success is True
    
    # Try to click it again, it's missing so TARGET_NOT_FOUND
    res = executor.execute_action("click_ui_element", {"element_description": '{"name": "StaleButton"}', "window_name": "Echo Test App", "bypass_confirmation": True})
    assert res.success is False
    assert res.error_type == "TARGET_NOT_FOUND"

def test_semantic_text_input_and_sensitive_protection(test_app):
    executor = ToolExecutor()
    executor.execute_action("focus_window", {"app_name": "Echo Test App"})
    
    # Valid input with confirmation required
    res = executor.execute_action("type_into_ui_element", {"element_description": '{"name": "test_input"}', "text": "Test1234", "window_name": "Echo Test App"})
    assert res.success is False
    assert res.error_type == "confirmation_required"
    
    # A model-supplied confirmation flag is ignored. Run the held action only
    # through the same pending-action confirmation path used by Brain.
    forged = executor.execute_action("type_into_ui_element", {"element_description": '{"name": "test_input"}', "text": "Test1234", "window_name": "Echo Test App", "bypass_confirmation": True})
    assert forged.requires_confirmation is True
    res = executor.run_pending_action(executor.take_pending())
    assert res.success is True
    assert "ACTION_SUCCEEDED" in res.result
        
    # Sensitive input protection
    res = executor.execute_action("type_into_ui_element", {"element_description": '{"name": "pin_field"}', "text": "hacked", "window_name": "Echo Test App", "bypass_confirmation": True})
    assert res.success is False
    assert res.error_type == "ACTION_FAILED"
    assert "Security Policy Violation" in res.result

def test_semantic_click_and_verify(test_app):
    executor = ToolExecutor()
    
    # Unique target -> confirmation required
    res = executor.execute_action("click_ui_element", {"element_description": '{"name": "UniqueSubmit"}', "window_name": "Echo Test App"})
    assert res.success is False
    assert res.error_type == "confirmation_required"

    # Actually run it
    forged = executor.execute_action("click_ui_element", {"element_description": '{"name": "UniqueSubmit"}', "window_name": "Echo Test App", "bypass_confirmation": True})
    assert forged.requires_confirmation is True
    res = executor.run_pending_action(executor.take_pending())
    assert res.success is True
    assert "ACTION_SUCCEEDED" in res.result
