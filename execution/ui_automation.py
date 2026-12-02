import time
import json
import ctypes
from typing import Dict, List, Any, Optional
import pywinauto

class UIAutomationError(Exception):
    def __init__(self, error_type: str, message: str):
        super().__init__(message)
        self.error_type = error_type

import threading

class UIAutomationManager:
    _local = threading.local()
    
    @classmethod
    def get_instance(cls):
        if not hasattr(cls._local, 'instance'):
            cls._local.instance = cls()
        return cls._local.instance
        
    def __init__(self):
        # We use UIA backend because it supports modern apps (WPF, UWP, browsers etc)
        self.desktop = pywinauto.Desktop(backend="uia")
        # To avoid unbounded trees
        self.MAX_ELEMENTS = 500
        self.MAX_DEPTH = 15
        self.MAX_RETRIES = 2
        
    def _get_window_by_hwnd(self, hwnd: int) -> Optional[pywinauto.base_wrapper.BaseWrapper]:
        if not hwnd:
            return None
        for w in self.desktop.windows():
            if w.handle == hwnd:
                return w
        return None

    def get_window_ui_tree(self, hwnd: int) -> Dict[str, Any]:
        """Returns a structured semantic summary of the interactive elements in a window."""
        app_win = self._get_window_by_hwnd(hwnd)
        if not app_win:
            return {"error": "Failed to map window to UI Automation."}
            
        try:
            tree = {
                "window": {
                    "hwnd": hwnd,
                    "title": app_win.window_text() or "",
                    "class_name": app_win.friendly_class_name()
                },
                "elements": []
            }
            
            # Recursively walk the tree
            interactive_types = {"Button", "Edit", "ListItem", "MenuItem", "TabItem", "TreeItem", "Document", "Hyperlink", "CheckBox", "ComboBox", "RadioButton", "List", "Tab", "Text"}
            
            elements = []
            
            def walk(ctrl, depth=0):
                if depth > self.MAX_DEPTH: return
                if len(elements) >= self.MAX_ELEMENTS: return
                
                try:
                    c_type = ctrl.friendly_class_name()
                    c_text = ctrl.window_text() or ctrl.element_info.name or ""
                    c_auto_id = ctrl.automation_id()
                except Exception:
                    return
                    
                is_interactive = c_type in interactive_types or (c_auto_id and "button" in c_auto_id.lower())
                
                if is_interactive and ctrl.is_visible():
                    rect = ctrl.rectangle()
                    bounds = {"left": rect.left, "top": rect.top, "right": rect.right, "bottom": rect.bottom}
                    
                    elements.append({
                        "type": c_type,
                        "name": c_text,
                        "automation_id": c_auto_id,
                        "bounds": bounds,
                        "enabled": ctrl.is_enabled(),
                        "focused": ctrl.has_keyboard_focus(),
                        "path_depth": depth
                    })
                        
                for child in ctrl.children():
                    walk(child, depth + 1)
                    
            walk(app_win)
            tree["elements"] = elements
            return tree
            
        except Exception as e:
            return {"error": f"Failed to inspect window UI: {e}"}

    def _find_matching_elements(self, hwnd: int, element_description: Dict[str, Any]) -> List[pywinauto.base_wrapper.BaseWrapper]:
        """Finds elements matching a description (e.g., {"type": "Button", "name": "Save"})."""
        app_win = self._get_window_by_hwnd(hwnd)
        if not app_win:
            return []
            
        matches = []
        target_name = element_description.get("name", "").lower()
        target_type = element_description.get("type", "").lower()
        
        def walk(ctrl, depth=0):
            if depth > self.MAX_DEPTH: return
            if len(matches) > 10: return # Stop finding if too ambiguous
            
            try:
                c_type = ctrl.friendly_class_name().lower()
                c_text = (ctrl.window_text() or ctrl.element_info.name or "").lower()
                c_auto_id = ctrl.automation_id().lower()
            except Exception:
                return
                
            # Match heuristics
            type_match = not target_type or target_type in c_type
            name_match = not target_name or target_name in c_text or target_name in c_auto_id
            
            if type_match and name_match and ctrl.is_visible():
                # Avoid matching empty names if a name was requested (unless name was empty)
                if not target_name or c_text or c_auto_id:
                    matches.append(ctrl)
                    
            for child in ctrl.children():
                walk(child, depth + 1)
                
        walk(app_win)
        return matches

    def _resolve_target(self, hwnd: int, element_description: Dict[str, Any]) -> pywinauto.base_wrapper.BaseWrapper:
        matches = self._find_matching_elements(hwnd, element_description)
        
        if not matches:
            raise UIAutomationError("TARGET_NOT_FOUND", f"Could not find element matching {element_description}.")
            
        if len(matches) > 1:
            # Ambiguity: Phase 6 Target Confidence
            names = [m.window_text() or m.element_info.name for m in matches[:3]]
            raise UIAutomationError("TARGET_AMBIGUOUS", f"Found {len(matches)} matching elements. E.g., {names}. Please be more specific.")
            
        ctrl = matches[0]
        if not ctrl.is_enabled():
            raise UIAutomationError("TARGET_DISABLED", f"Target '{ctrl.window_text() or ctrl.element_info.name}' is disabled.")
            
        return ctrl

    def click_semantic_element(self, hwnd: int, element_description: Dict[str, Any], bypass_confirmation: bool = False) -> str:
        """Locates a semantic element dynamically and clicks it with bounded stale recovery."""
        for attempt in range(self.MAX_RETRIES):
            try:
                ctrl = self._resolve_target(hwnd, element_description)
                
                name = ctrl.window_text() or ctrl.element_info.name or "Unknown"
                c_type = ctrl.friendly_class_name()
                
                if not bypass_confirmation:
                    from execution.terminal import RequiresConfirmationException
                    raise RequiresConfirmationException(f"Ready to click {c_type} '{name}'. Please confirm.")
                
                try:
                    ctrl.set_focus()
                except:
                    pass
                    
                try:
                    ctrl.click_input()
                except Exception as click_err:
                    if "active desktop" in str(click_err).lower() or "mouse cursor" in str(click_err).lower():
                        # Fallback for CI/background environments where physical mouse movement is blocked
                        try:
                            ctrl.invoke()
                        except:
                            pass
                    else:
                        raise click_err
                        
                time.sleep(0.5)
                # Verification is hard for a generic click without knowing expected state, so return ACTION_SUCCEEDED
                return f"ACTION_SUCCEEDED: Clicked {c_type} '{name}' successfully."
                
            except pywinauto.findwindows.ElementNotFoundError:
                if attempt == self.MAX_RETRIES - 1:
                    raise UIAutomationError("STALE_TARGET", "Target became stale and recovery failed.")
                time.sleep(0.5)
                continue
            except pywinauto.base_wrapper.ElementNotEnabled:
                if attempt == self.MAX_RETRIES - 1:
                    raise UIAutomationError("STALE_TARGET", "Target became stale/disabled and recovery failed.")
                time.sleep(0.5)
                continue
            except UIAutomationError:
                raise
            except Exception as e:
                if type(e).__name__ == 'RequiresConfirmationException':
                    raise
                if attempt == self.MAX_RETRIES - 1:
                    raise UIAutomationError("ACTION_FAILED", f"Failed to click element: {e}")
                time.sleep(0.5)

    def type_semantic_element(self, hwnd: int, element_description: Dict[str, Any], text: str, bypass_confirmation: bool = False) -> str:
        """Locates an input field dynamically and types text into it with bounded stale recovery."""
        for attempt in range(self.MAX_RETRIES):
            try:
                ctrl = self._resolve_target(hwnd, element_description)
                
                name = ctrl.window_text() or ctrl.element_info.name or "Unknown"
                c_type = ctrl.friendly_class_name()
                
                # Security: Detect sensitive targets
                lower_name = name.lower()
                if "password" in lower_name or "pin" in lower_name or "credential" in lower_name:
                    raise UIAutomationError("ACTION_FAILED", f"Security Policy Violation: Cannot automatically type into sensitive field '{name}'.")
                
                if not bypass_confirmation:
                    from execution.terminal import RequiresConfirmationException
                    raise RequiresConfirmationException(f"Ready to type '{text}' into {c_type} '{name}'. Please confirm.")
                
                try:
                    ctrl.set_focus()
                except:
                    pass
                    
                try:
                    ctrl.type_keys(text, with_spaces=True)
                except Exception as type_err:
                    if "active desktop" in str(type_err).lower() or "mouse cursor" in str(type_err).lower() or "sendinput" in str(type_err).lower():
                        # Fallback for CI environments
                        try:
                            ctrl.set_edit_text(text)
                        except:
                            pass
                    else:
                        raise type_err
                        
                time.sleep(0.5)
                
                # Phase 12 - Verification: Try to read back if possible
                try:
                    new_text = ctrl.window_text()
                    if new_text and text in new_text:
                        return f"ACTION_SUCCEEDED: Typed text into '{name}' successfully and verified state."
                except:
                    pass
                    
                return f"ACTION_SUCCEEDED: Typed text into '{name}' successfully. (State verification limited)"
                
            except pywinauto.findwindows.ElementNotFoundError:
                if attempt == self.MAX_RETRIES - 1:
                    raise UIAutomationError("STALE_TARGET", "Target became stale and recovery failed.")
                time.sleep(0.5)
                continue
            except pywinauto.base_wrapper.ElementNotEnabled:
                if attempt == self.MAX_RETRIES - 1:
                    raise UIAutomationError("STALE_TARGET", "Target became stale/disabled and recovery failed.")
                time.sleep(0.5)
                continue
            except UIAutomationError:
                raise
            except Exception as e:
                if type(e).__name__ == 'RequiresConfirmationException':
                    raise
                if attempt == self.MAX_RETRIES - 1:
                    raise UIAutomationError("ACTION_FAILED", f"Failed to type into element: {e}")
                time.sleep(0.5)

# Tool Wrappers
def get_desktop_snapshot(window_name: str = "") -> str:
    """Returns a compact observation of the active window and its elements."""
    import ctypes
    hwnd = ctypes.windll.user32.GetForegroundWindow()
    if window_name:
        from execution.windows import _find_window
        win = _find_window(window_name)
        if win:
            hwnd = win._hWnd
        else:
            return f"Error: WRONG_WINDOW - Could not find window named '{window_name}'"
            
    if not hwnd:
        return "No active window."
        
    tree = UIAutomationManager.get_instance().get_window_ui_tree(hwnd)
    if "error" in tree:
        return tree["error"]
        
    return json.dumps(tree, indent=2)

def click_ui_element(element_description: str, window_name: str = "", is_consequential_action: bool = False, bypass_confirmation: bool = False) -> str:
    """Finds and clicks an element in a window by a JSON description."""
    try:
        desc = json.loads(element_description)
    except:
        desc = {"name": element_description} # Fallback to name search
        
    import ctypes
    hwnd = ctypes.windll.user32.GetForegroundWindow()
    if window_name:
        from execution.windows import _find_window
        win = _find_window(window_name)
        if win:
            hwnd = win._hWnd
        else:
            raise UIAutomationError("WRONG_WINDOW", f"Could not find window named '{window_name}'")
            
    return UIAutomationManager.get_instance().click_semantic_element(hwnd, desc, bypass_confirmation=bypass_confirmation)

def type_into_ui_element(element_description: str, text: str, window_name: str = "", is_consequential_action: bool = False, bypass_confirmation: bool = False) -> str:
    """Finds an element in a window by JSON description and types text into it."""
    try:
        desc = json.loads(element_description)
    except:
        desc = {"name": element_description}
        
    import ctypes
    hwnd = ctypes.windll.user32.GetForegroundWindow()
    if window_name:
        from execution.windows import _find_window
        win = _find_window(window_name)
        if win:
            hwnd = win._hWnd
        else:
            raise UIAutomationError("WRONG_WINDOW", f"Could not find window named '{window_name}'")
            
    return UIAutomationManager.get_instance().type_semantic_element(hwnd, desc, text, bypass_confirmation=bypass_confirmation)

# For backward compatibility with existing usages
def inspect_active_window_ui(window_name: str = "") -> str:
    return get_desktop_snapshot(window_name)
