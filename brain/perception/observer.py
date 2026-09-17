from typing import Dict, Any, Set, Optional
from brain.perception.active_window import get_active_window_info
from brain.perception.battery import get_battery
from brain.perception.clipboard import get_clipboard
from brain.perception.browser import get_browser
from brain.perception.all_windows import get_all_windows
from brain.perception.input_activity import get_idle_seconds
from brain.perception.vscode import VSCodeObserver
from brain.perception.context import SituationalSnapshot, ContextScope

class Observer:
    """
    Lightweight, on-demand observer for situational awareness.
    Does NOT continuously poll or capture full desktop state unless explicitly requested.
    """

    def __init__(self):
        self.vscode = VSCodeObserver()
        self._last_snapshot: Optional[SituationalSnapshot] = None

    def observe(self, scopes: Optional[Set[ContextScope]] = None, force_refresh: bool = False) -> Dict[str, Any]:
        """
        Legacy wrapper returning a dict. Will transition to get_snapshot.
        If no scopes are provided, it acts like the old greedy observe().
        """
        if not scopes:
            scopes = {
                ContextScope.ACTIVE_WINDOW, ContextScope.ALL_WINDOWS, 
                ContextScope.CLIPBOARD, ContextScope.BROWSER, 
                ContextScope.SYSTEM_HEALTH, ContextScope.IDE_STATE
            }
        
        snap = self.get_snapshot(scopes, force_refresh)
        
        # Build legacy dictionary format for compatibility
        context = {
            "current_window": snap.active_window_title,
            "active_process": snap.active_app,
            "idle_seconds": snap.idle_seconds,
        }
        
        if ContextScope.ALL_WINDOWS in scopes:
            context["all_windows"] = snap.all_windows
        if ContextScope.BATTERY_HEALTH in scopes if hasattr(ContextScope, "BATTERY_HEALTH") else ContextScope.SYSTEM_HEALTH in scopes:
            context["battery"] = snap.battery_percent
        if ContextScope.CLIPBOARD in scopes:
            context["clipboard"] = snap.clipboard_preview
        if ContextScope.BROWSER in scopes:
            context["browser"] = snap.browser_url # It expects a dict normally but let's check legacy
        
        if ContextScope.IDE_STATE in scopes:
            context["vscode"] = snap.ide_state

        return context

    def get_snapshot(self, scopes: Set[ContextScope], force_refresh: bool = False) -> SituationalSnapshot:
        """
        Selectively captures environmental context based on requested scopes.
        Protects laptop performance by skipping expensive checks.
        """
        if not force_refresh and self._last_snapshot and not self._last_snapshot.is_stale(max_age=15.0):
            # If the requested scopes are a subset of the cached snapshot, return it
            if scopes.issubset(self._last_snapshot.scopes_gathered):
                return self._last_snapshot
                
        snap = SituationalSnapshot(scopes_gathered=set(scopes))
        
        # Level 1: Active window metadata is almost always useful and very cheap
        if ContextScope.ACTIVE_WINDOW in scopes or not scopes:
            active_info = get_active_window_info()
            snap.active_app = active_info.get("app")
            snap.active_window_title = active_info.get("title")
            snap.idle_seconds = get_idle_seconds()
            
        if ContextScope.ALL_WINDOWS in scopes:
            snap.all_windows = get_all_windows()
            
        if ContextScope.SYSTEM_HEALTH in scopes:
            snap.battery_percent = get_battery()
            
        if ContextScope.CLIPBOARD in scopes:
            snap.clipboard_preview = get_clipboard()
            
        if ContextScope.BROWSER in scopes:
            # We must be careful not to trigger expensive CDP connections if not a browser
            # We should only check browser if active app is a browser, or if explicitly forced
            is_browser_active = snap.active_app and any(b in snap.active_app.lower() for b in ["chrome", "edge", "msedge", "firefox", "brave"])
            if is_browser_active or force_refresh:
                browser_data = get_browser()
                if isinstance(browser_data, dict):
                    snap.browser_url = browser_data.get("url")
                    snap.browser_page_title = browser_data.get("title")

        if ContextScope.IDE_STATE in scopes:
            # Requires full context dict for legacy vscode observer
            temp_context = {"current_window": snap.active_window_title, "active_process": snap.active_app}
            snap.ide_state = self.vscode.observe(temp_context)

        snap.update_hash()
        self._last_snapshot = snap
        return snap