from typing import Dict, Any, Optional
import time

def interact_with_application(app_name: str, objective: str) -> str:
    """
    High-level action: Safely opens or focuses an application and inspects its state.
    Use this instead of manually calling open_application -> focus_window -> inspect_active_window_ui.
    Returns the UI state of the application so you can plan your next specific action.
    """
    from execution.applications import open_application, is_application_running
    from execution.windows import focus_window
    from execution.ui_automation import UIAutomationManager
    
    # 1. Ensure running
    if not is_application_running(app_name):
        open_res = open_application(app_name)
        if "Failed" in open_res and "Error" in open_res:
            return f"Failed to start {app_name}: {open_res}"
        time.sleep(2) # Give it time to load
        
    # 2. Focus
    focus_res = focus_window(app_name)
    if "Failed" in focus_res:
        return f"Application {app_name} might be running but couldn't focus its window: {focus_res}"
        
    time.sleep(0.5) # Wait for UI to settle
    
    # 3. Inspect
    ui_state = UIAutomationManager.get_instance().inspect_active_window_ui()
    
    return f"Focused {app_name}. Current UI State:\n{ui_state}\n\nYou can now use safe_click_ui or safe_type_ui based on this state to achieve: {objective}"

def perform_cross_application_transfer(source_app: str, target_app: str, transfer_goal: str) -> str:
    """
    Sets up a context for moving data between two applications.
    It inspects the source application first.
    """
    return interact_with_application(source_app, f"Extract data for {transfer_goal}. Once extracted, focus {target_app} to insert it.")

def safe_click_ui(echo_id: str, expected_app: str) -> str:
    """
    Clicks a UI element only if the expected application is still focused.
    Prevents clicking the wrong thing if the user interrupted.
    """
    from brain.perception.active_window import get_active_window_info
    from execution.ui_automation import UIAutomationManager
    
    info = get_active_window_info()
    if info.get("app") and expected_app.lower() not in info["app"].lower() and expected_app.lower() not in info.get("title", "").lower():
        return f"Safety Abort: Expected to interact with {expected_app}, but active window is {info.get('app')} ('{info.get('title')}'). Please re-inspect the workspace."
        
    return UIAutomationManager.get_instance().click_ui_element(echo_id)

def safe_type_ui(echo_id: str, text: str, expected_app: str) -> str:
    """
    Types text into a UI element only if the expected application is still focused.
    """
    from brain.perception.active_window import get_active_window_info
    from execution.ui_automation import UIAutomationManager
    
    info = get_active_window_info()
    if info.get("app") and expected_app.lower() not in info["app"].lower() and expected_app.lower() not in info.get("title", "").lower():
        return f"Safety Abort: Expected to type in {expected_app}, but active window is {info.get('app')} ('{info.get('title')}'). Please re-inspect the workspace."
        
    return UIAutomationManager.get_instance().type_into_ui_element(echo_id, text)
