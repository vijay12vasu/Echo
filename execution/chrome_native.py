import threading
import json
import time
from typing import Dict, Any, Optional

def _get_brain_instance():
    import gc
    for obj in gc.get_objects():
        if type(obj).__name__ == "Brain":
            return obj
    return None

def _send_chrome_request(action: str, args: Dict[str, Any] = None) -> Dict[str, Any]:
    brain_instance = _get_brain_instance()
    if not brain_instance:
        return {"ok": False, "error": "Brain instance not found. Cannot communicate with Chrome."}
    
    if not hasattr(brain_instance, "chrome_ipc"):
        return {"ok": False, "error": "Chrome IPC server is not initialized."}
        
    try:
        response = brain_instance.chrome_ipc.send_request(action, args or {}, timeout=10.0)
        return response
    except Exception as e:
        return {"ok": False, "error": str(e)}

def get_browser_state() -> str:
    """Gets the current active tab state (URL, Title, ID) from the secure Chrome Extension."""
    resp = _send_chrome_request("get_state")
    if resp.get("ok"):
        res = resp.get("result", {})
        if not res:
            return "No active tab found."
        return f"Active Tab: {res.get('title')} (URL: {res.get('url')}, ID: {res.get('id')})"
    return f"Error from browser: {resp.get('error')}"

def open_url(url: str) -> str:
    """Opens a URL in the current active tab."""
    if not url.startswith("http") and not url.startswith("file://"):
        url = "https://" + url
    resp = _send_chrome_request("navigate", {"url": url})
    if resp.get("ok"):
        res = resp.get("result", {})
        return f"Navigated to {res.get('url')}."
    return f"Failed to navigate: {resp.get('error')}"

def new_tab(url: str) -> str:
    """Opens a URL in a new tab."""
    if not url.startswith("http") and not url.startswith("file://"):
        url = "https://" + url
    resp = _send_chrome_request("new_tab", {"url": url})
    if resp.get("ok"):
        res = resp.get("result", {})
        return f"Opened new tab at {res.get('url')} (Tab ID: {res.get('id')})."
    return f"Failed to open new tab: {resp.get('error')}"

def close_tab(tab_id: Optional[int] = None) -> str:
    """Closes the specified tab, or the active tab if none specified."""
    args = {"tab_id": tab_id} if tab_id else {}
    resp = _send_chrome_request("close_tab", args)
    if resp.get("ok"):
        return "Tab closed successfully."
    return f"Failed to close tab: {resp.get('error')}"

def list_tabs() -> str:
    """Lists all open tabs in the browser."""
    resp = _send_chrome_request("list_tabs")
    if resp.get("ok"):
        tabs = resp.get("result", [])
        if not tabs:
            return "No tabs open."
        lines = ["Open Tabs:"]
        for t in tabs:
            marker = "*" if t.get("active") else " "
            lines.append(f"[{marker}] ID: {t.get('id')} - {t.get('title')} ({t.get('url')})")
        return "\n".join(lines)
    return f"Failed to list tabs: {resp.get('error')}"

def activate_tab(tab_id: int) -> str:
    """Activates and focuses the specified tab by ID."""
    resp = _send_chrome_request("activate_tab", {"tab_id": tab_id})
    if resp.get("ok"):
        res = resp.get("result", {})
        return f"Activated tab {res.get('id')} ({res.get('url')})."
    return f"Failed to activate tab: {resp.get('error')}"

def inspect_webpage() -> str:
    """Returns a semantic summary of the current webpage."""
    resp = _send_chrome_request("inspect_webpage")
    if resp.get("ok"):
        data = resp.get("result", {})
        lines = [f"Page Title: {data.get('title')}", f"URL: {data.get('url')}", "Interactive Elements:"]
        for el in data.get('elements', []):
            state = "" if el.get('enabled') else " (disabled)"
            lines.append(f"[{el.get('echo_id')}] {el.get('type')} '{el.get('text')}'{state}")
        return "\n".join(lines)
    return f"Failed to inspect page: {resp.get('error')}"

def click_web_element(echo_id: str, is_consequential_action: bool = False, bypass_confirmation: bool = False) -> str:
    """Clicks a web element identified by its echo_id."""
    resp = _send_chrome_request("click", {"echo_id": echo_id})
    if resp.get("ok"):
        return f"Clicked element {echo_id} successfully. Verify the expected change occurred by reading the page state."
    return f"Failed to click element {echo_id}: {resp.get('error')}"

def type_into_web_element(echo_id: str, text: str, is_consequential_action: bool = False, bypass_confirmation: bool = False) -> str:
    """Types text into a web element identified by its echo_id."""
    resp = _send_chrome_request("type", {"echo_id": echo_id, "text": text})
    if resp.get("ok"):
        return f"Typed text into element {echo_id} successfully. Verify the input was accepted."
    return f"Failed to type into element {echo_id}: {resp.get('error')}"

def read_webpage() -> str:
    """Reads the visible text of the current webpage."""
    resp = _send_chrome_request("read_webpage")
    if resp.get("ok"):
        return resp.get("result", "")
    return f"Failed to read webpage: {resp.get('error')}"

def scroll_webpage(direction: str) -> str:
    """Scrolls the current webpage 'up' or 'down'."""
    resp = _send_chrome_request("scroll_webpage", {"direction": direction})
    if resp.get("ok"):
        return f"Scrolled {direction} successfully."
    return f"Failed to scroll: {resp.get('error')}"

def go_back() -> str:
    """Navigates back in browser history."""
    resp = _send_chrome_request("go_back")
    if resp.get("ok"):
        return "Went back successfully."
    return f"Failed to go back: {resp.get('error')}"

def search_web(query: str) -> str:
    """Searches the web using a search engine and returns the resulting page."""
    import urllib.parse
    url = f"https://duckduckgo.com/?q={urllib.parse.quote(query)}"
    resp = _send_chrome_request("navigate", {"url": url})
    if resp.get("ok"):
        return f"Searched for '{query}'. Current URL: {resp.get('result', {}).get('url')}"
    return f"Failed to search web: {resp.get('error')}"
