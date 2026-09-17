import time
from typing import Dict, List, Optional
import pywinauto

class UIAutomationManager:
    _instance = None
    
    @classmethod
    def get_instance(cls):
        if cls._instance is None:
            cls._instance = cls()
        return cls._instance
        
    def __init__(self):
        # We use UIA backend because it supports modern apps (WPF, UWP, browsers etc)
        self.desktop = pywinauto.Desktop(backend="uia")
        self._element_cache: Dict[str, pywinauto.base_wrapper.BaseWrapper] = {}
        self._next_id = 0
        self._last_inspected_hwnd = None
        
    def _clear_cache(self):
        self._element_cache.clear()
        self._next_id = 0
        self._last_inspected_hwnd = None

    def _verify_cache_validity(self):
        """Checks if the currently active window matches the one we cached."""
        import ctypes
        hwnd = ctypes.windll.user32.GetForegroundWindow()
        if self._last_inspected_hwnd and hwnd != self._last_inspected_hwnd:
            self._clear_cache()
            return False
        return True
        
    def inspect_active_window_ui(self) -> str:
        """Returns a structured semantic summary of the interactive elements in the currently active window."""
        self._clear_cache()
        
        try:
            # Get foreground window
            import ctypes
            hwnd = ctypes.windll.user32.GetForegroundWindow()
            if not hwnd:
                return "No active window to inspect."
                
            self._last_inspected_hwnd = hwnd
                
            # Find the window object in pywinauto
            app_win = None
            for w in self.desktop.windows():
                if w.handle == hwnd:
                    app_win = w
                    break
                    
            if not app_win:
                return "Failed to map active window to UI Automation."
                
            lines = [f"Active Window: '{app_win.window_text()}'"]
            lines.append("Interactive Elements:")
            
            # Recursively walk the tree to find interactive elements (buttons, edits, listitems, etc.)
            # We restrict depth or types to avoid massive dumps.
            interactive_types = {"Button", "Edit", "ListItem", "MenuItem", "TabItem", "TreeItem", "Document", "Hyperlink", "CheckBox", "ComboBox"}
            
            def walk(ctrl, depth=0):
                if depth > 15: return # prevent infinite recursion
                
                try:
                    c_type = ctrl.friendly_class_name()
                    c_text = ctrl.window_text()
                    c_auto_id = ctrl.automation_id()
                except Exception:
                    return
                    
                is_interactive = c_type in interactive_types or (c_auto_id and "button" in c_auto_id.lower())
                
                # Only list it if it has some identifiable text or ID, and is enabled/visible
                if is_interactive and ctrl.is_visible() and ctrl.is_enabled():
                    # Check if it has a useful name
                    name = c_text or ctrl.element_info.name or c_auto_id or ""
                    if name.strip():
                        echo_id = f"ui-{self._next_id}"
                        self._next_id += 1
                        self._element_cache[echo_id] = ctrl
                        
                        lines.append(f"[{echo_id}] {c_type} '{name}'")
                        
                for child in ctrl.children():
                    walk(child, depth + 1)
                    
            walk(app_win)
            
            if len(lines) == 2:
                lines.append("(No identifiable interactive elements found. The window may not expose its accessibility tree properly.)")
                
            return "\n".join(lines)
            
        except Exception as e:
            return f"Failed to inspect active window: {e}"
            
    def click_ui_element(self, echo_id: str) -> str:
        if not self._verify_cache_validity():
            return f"Element {echo_id} not found: The active window has changed since inspection. Please run `inspect_active_window_ui` again to refresh."
            
        if echo_id not in self._element_cache:
            return f"Element {echo_id} not found. The UI state may have changed. Please run `inspect_active_window_ui` again to refresh."
            
        ctrl = self._element_cache[echo_id]
        
        try:
            name = ctrl.window_text() or ctrl.element_info.name or "Unknown"
            c_type = ctrl.friendly_class_name()
            
            # Ensure focus
            try:
                ctrl.set_focus()
            except:
                pass
                
            ctrl.click_input()
            # Wait briefly for UI changes
            time.sleep(1.0)
            return f"Clicked {c_type} '{name}' successfully. Verify the expected state change."
        except Exception as e:
            return f"Failed to click element {echo_id}: {e}"
            
    def type_into_ui_element(self, echo_id: str, text: str) -> str:
        if not self._verify_cache_validity():
            return f"Element {echo_id} not found: The active window has changed since inspection. Please run `inspect_active_window_ui` again to refresh."
            
        if echo_id not in self._element_cache:
            return f"Element {echo_id} not found. The UI state may have changed. Please run `inspect_active_window_ui` again to refresh."
            
        ctrl = self._element_cache[echo_id]
        
        try:
            name = ctrl.window_text() or ctrl.element_info.name or "Unknown"
            
            # Try to ensure focus
            try:
                ctrl.set_focus()
            except:
                pass
                
            ctrl.type_keys(text, with_spaces=True)
            time.sleep(0.5)
            return f"Typed text into '{name}' successfully. Verify the input was accepted."
        except Exception as e:
            return f"Failed to type into element {echo_id}: {e}"

# Wrappers for tools
def inspect_active_window_ui() -> str:
    return UIAutomationManager.get_instance().inspect_active_window_ui()

def click_ui_element(echo_id: str, is_consequential_action: bool = False, bypass_confirmation: bool = False) -> str:
    return UIAutomationManager.get_instance().click_ui_element(echo_id)

def type_into_ui_element(echo_id: str, text: str, is_consequential_action: bool = False, bypass_confirmation: bool = False) -> str:
    return UIAutomationManager.get_instance().type_into_ui_element(echo_id, text)
