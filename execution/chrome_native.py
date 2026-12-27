import json
import re
import threading
import time
import urllib.parse
from typing import Dict, Any, Optional


CHROME_DISCONNECTED_MSG = (
    "Chrome bridge isn't connected right now. "
    "Open Chrome (or reload the Echo extension in chrome://extensions) and try again."
)
CHROME_PAGE_CHAR_CAP = 12000
_RESTRICTED_URL_PREFIXES = (
    "chrome://",
    "edge://",
    "chrome-extension://",
    "file://",
    "about:",
    "devtools://",
    "view-source:",
    "javascript:",
    "data:",
    "vbscript:",
)
_active_chrome_ipc = None


def set_active_chrome_ipc(ipc_server):
    """Register the active ChromeIPCServer for fast O(1) lookup by Chrome tools."""
    global _active_chrome_ipc
    _active_chrome_ipc = ipc_server


def _get_brain_instance():
    import gc
    for obj in gc.get_objects():
        if type(obj).__name__ == "Brain":
            return obj
    return None


def _get_chrome_ipc():
    brain_instance = _get_brain_instance()
    if brain_instance is not None and hasattr(brain_instance, "chrome_ipc"):
        return brain_instance.chrome_ipc
    return _active_chrome_ipc


def _is_disconnected_error(error_text: str) -> bool:
    low = str(error_text or "").lower()
    return any(tok in low for tok in (
        "not connected",
        "not authenticated",
        "not initialized",
        "brain instance not found",
        "cannot communicate with chrome",
        "chrome bridge isn't connected",
    ))


def _send_chrome_request(action: str, args: Dict[str, Any] = None, timeout: float = 3.0) -> Dict[str, Any]:
    ipc = _get_chrome_ipc()
    if ipc is None:
        return {"ok": False, "disconnected": True, "error": CHROME_DISCONNECTED_MSG}

    if getattr(ipc, "active_pipe", None) is None or getattr(ipc, "active_session_id", None) is None:
        return {"ok": False, "disconnected": True, "error": CHROME_DISCONNECTED_MSG}

    try:
        try:
            response = ipc.send_request(action, args or {}, timeout=timeout)
        except TypeError:
            response = ipc.send_request(action, args or {})
        if isinstance(response, dict):
            return response
        return {"ok": False, "error": "Malformed response from Chrome bridge."}
    except Exception as e:
        msg = str(e)
        if _is_disconnected_error(msg):
            return {"ok": False, "disconnected": True, "error": CHROME_DISCONNECTED_MSG}
        return {"ok": False, "error": msg}


def is_restricted_chrome_url(url: str) -> bool:
    low = str(url or "").strip().lower()
    return not low or any(low.startswith(prefix) for prefix in _RESTRICTED_URL_PREFIXES)


def validate_chrome_url(url: str) -> tuple[bool, str]:
    """Validate and normalize a navigation URL to strict http:// or https://."""
    raw = str(url or "").strip().strip('"\'<>')
    if not raw:
        return False, "Missing URL."
    low = raw.lower()
    for bad in ("javascript:", "data:", "vbscript:", "file://", "chrome://", "edge://", "chrome-extension://", "about:"):
        if low.startswith(bad):
            return False, f"Blocked URL scheme for Chrome navigation: {raw}"
    if "://" not in raw:
        raw = f"https://{raw}"
    parsed = urllib.parse.urlparse(raw)
    if parsed.scheme.lower() not in {"http", "https"} or not parsed.netloc or any(c.isspace() for c in raw):
        return False, f"Invalid http/https URL: {raw}"
    return True, raw


def sanitize_chrome_page_data(title: str, url: str, text: str, *, max_chars: int = CHROME_PAGE_CHAR_CAP) -> Dict[str, Any]:
    """Validate URL scheme and bound extracted page text cleanly."""
    clean_url = str(url or "").strip()
    if clean_url and is_restricted_chrome_url(clean_url):
        return {
            "ok": False,
            "error": f"I cannot read restricted browser or local pages ({clean_url}).",
        }
    clean_text = str(text or "").replace("\x00", "")
    clean_text = re.sub(r"[\x01-\x08\x0b\x0c\x0e-\x1f]", "", clean_text)
    clean_text = re.sub(r"\r\n?", "\n", clean_text)
    clean_text = re.sub(r"\n{3,}", "\n\n", clean_text).strip()
    if len(clean_text) > max_chars:
        clean_text = clean_text[:max_chars].rstrip()
    return {
        "ok": True,
        "title": str(title or "").strip(),
        "url": clean_url,
        "text": clean_text,
    }


def _match_chrome_tab(tabs: list, query: str) -> tuple[Optional[dict], list]:
    """Find best matching tab(s) by case-insensitive title or URL substring."""
    q = " ".join(str(query or "").lower().split())
    if not q:
        return None, []
    exact = []
    partial = []
    for t in tabs:
        if not isinstance(t, dict):
            continue
        title = str(t.get("title") or "").lower()
        url = str(t.get("url") or "").lower()
        host = urllib.parse.urlparse(url).netloc.lower() if url else ""
        if q == title or q == host or q == url:
            exact.append(t)
        elif q in title or q in url:
            partial.append(t)
    matches = exact if exact else partial
    if len(matches) == 1:
        return matches[0], matches
    if matches:
        return matches[0], matches
    return None, []


def fetch_active_chrome_page(include_content: bool = True, timeout: float = 3.0) -> Dict[str, Any]:
    """Fetch active Chrome tab metadata and optional sanitized page text."""
    if not include_content:
        resp = _send_chrome_request("get_state", {}, timeout=timeout)
        if not resp.get("ok"):
            return {
                "ok": False,
                "disconnected": bool(resp.get("disconnected")) or _is_disconnected_error(resp.get("error", "")),
                "error": CHROME_DISCONNECTED_MSG if resp.get("disconnected") else str(resp.get("error") or "Failed to inspect active Chrome tab."),
            }
        res = resp.get("result") or {}
        if not res:
            return {"ok": False, "error": "No active Chrome tab found."}
        return {
            "ok": True,
            "id": res.get("id"),
            "title": str(res.get("title") or ""),
            "url": str(res.get("url") or ""),
            "text": "",
        }

    resp = _send_chrome_request("get_active_tab_content", {}, timeout=timeout)
    if not resp.get("ok"):
        err_msg = str(resp.get("error") or "")
        if "unknown action" in err_msg.lower() or "allowlist" in err_msg.lower():
            state_resp = _send_chrome_request("get_state", {}, timeout=timeout)
            text_resp = _send_chrome_request("read_webpage", {}, timeout=timeout)
            if state_resp.get("ok") and text_resp.get("ok"):
                st = state_resp.get("result") or {}
                san = sanitize_chrome_page_data(st.get("title", ""), st.get("url", ""), text_resp.get("result", ""))
                if not san.get("ok"):
                    return san
                return {"ok": True, "id": st.get("id"), **san}
        return {
            "ok": False,
            "disconnected": bool(resp.get("disconnected")) or _is_disconnected_error(err_msg),
            "error": CHROME_DISCONNECTED_MSG if resp.get("disconnected") else (err_msg or "Failed to read active Chrome page."),
        }

    res = resp.get("result") or {}
    san = sanitize_chrome_page_data(res.get("title", ""), res.get("url", ""), res.get("text", ""))
    if not san.get("ok"):
        return san
    return {
        "ok": True,
        "id": res.get("id"),
        "title": san["title"],
        "url": san["url"],
        "text": san["text"],
    }


def chrome_list_tabs() -> str:
    """List all open Chrome tabs with IDs, titles, URLs, and active status."""
    resp = _send_chrome_request("list_tabs", {}, timeout=3.0)
    if not resp.get("ok"):
        if resp.get("disconnected") or _is_disconnected_error(resp.get("error", "")):
            return CHROME_DISCONNECTED_MSG
        return f"Failed to list Chrome tabs: {resp.get('error')}"
    tabs = resp.get("result", [])
    if not tabs:
        return "No Chrome tabs are currently open."
    lines = ["Open Chrome Tabs:"]
    for t in tabs:
        if not isinstance(t, dict):
            continue
        marker = "*" if t.get("active") else " "
        lines.append(f"[{marker}] ID: {t.get('id')} - {t.get('title') or 'Untitled'} ({t.get('url') or ''})")
    return "\n".join(lines)


def chrome_get_active_page(include_content: bool = True) -> str:
    """Get active Chrome tab title, URL, and optionally sanitized readable page text."""
    page = fetch_active_chrome_page(include_content=include_content, timeout=3.0)
    if not page.get("ok"):
        return page.get("error") or CHROME_DISCONNECTED_MSG
    if not include_content:
        return f"Active Chrome Tab: {page.get('title') or 'Untitled'}\nURL: {page.get('url') or ''}"
    return json.dumps({
        "success": True,
        "id": page.get("id"),
        "title": page.get("title", ""),
        "url": page.get("url", ""),
        "text": page.get("text", ""),
    }, ensure_ascii=False)


def chrome_open_tab(url: str) -> str:
    """Open a validated http:// or https:// URL in a new Chrome tab."""
    ok, normalized_or_err = validate_chrome_url(url)
    if not ok:
        return normalized_or_err
    resp = _send_chrome_request("new_tab", {"url": normalized_or_err}, timeout=3.0)
    if not resp.get("ok"):
        if resp.get("disconnected") or _is_disconnected_error(resp.get("error", "")):
            return CHROME_DISCONNECTED_MSG
        return f"Failed to open Chrome tab: {resp.get('error')}"
    res = resp.get("result") or {}
    title = res.get("title") or normalized_or_err
    final_url = res.get("url") or normalized_or_err
    return f"Opened in Chrome: {title} ({final_url}) [Tab ID: {res.get('id')}]."


def chrome_switch_tab(tab_id: Optional[int] = None, query: Optional[str] = None) -> str:
    """Switch Chrome focus to a tab matched by tab_id or case-insensitive title/URL query."""
    target_id = tab_id
    if target_id is None and query:
        list_resp = _send_chrome_request("list_tabs", {}, timeout=3.0)
        if not list_resp.get("ok"):
            if list_resp.get("disconnected") or _is_disconnected_error(list_resp.get("error", "")):
                return CHROME_DISCONNECTED_MSG
            return f"Failed to inspect Chrome tabs: {list_resp.get('error')}"
        matched, _ = _match_chrome_tab(list_resp.get("result", []), query)
        if matched is None:
            return f"No open Chrome tab matched '{query}'."
        target_id = matched.get("id")
    if target_id is None:
        return "Specify a Chrome tab ID or tab name/URL to switch to."

    resp = _send_chrome_request("activate_tab", {"tab_id": int(target_id)}, timeout=3.0)
    if not resp.get("ok"):
        if resp.get("disconnected") or _is_disconnected_error(resp.get("error", "")):
            return CHROME_DISCONNECTED_MSG
        return f"Failed to switch Chrome tab: {resp.get('error')}"
    res = resp.get("result") or {}
    return f"Switched to Chrome tab {res.get('id', target_id)}: {res.get('title') or ''} ({res.get('url') or ''})."


def chrome_close_tab(tab_id: Optional[int] = None, query: Optional[str] = None) -> str:
    """Close ONLY a single matched Chrome tab by tab_id, title/URL query, or active tab."""
    target_id = tab_id
    matched_label = ""
    if target_id is None and query:
        list_resp = _send_chrome_request("list_tabs", {}, timeout=3.0)
        if not list_resp.get("ok"):
            if list_resp.get("disconnected") or _is_disconnected_error(list_resp.get("error", "")):
                return CHROME_DISCONNECTED_MSG
            return f"Failed to inspect Chrome tabs: {list_resp.get('error')}"
        matched, all_matches = _match_chrome_tab(list_resp.get("result", []), query)
        if not all_matches:
            return f"No open Chrome tab matched '{query}'."
        if len(all_matches) > 1:
            preview = ", ".join(str(t.get("title") or t.get("url") or t.get("id")) for t in all_matches[:3])
            return f"Multiple Chrome tabs matched '{query}' ({preview}). Specify a more exact tab name so only one tab is closed."
        target_id = matched.get("id")
        matched_label = f" ({matched.get('title') or matched.get('url') or target_id})"

    args = {"tab_id": int(target_id)} if target_id is not None else {}
    resp = _send_chrome_request("close_tab", args, timeout=3.0)
    if not resp.get("ok"):
        if resp.get("disconnected") or _is_disconnected_error(resp.get("error", "")):
            return CHROME_DISCONNECTED_MSG
        return f"Failed to close Chrome tab: {resp.get('error')}"
    return f"Closed Chrome tab{matched_label}."


def get_browser_state() -> str:
    """Gets the current active tab state (URL, Title, ID) from the secure Chrome Extension."""
    resp = _send_chrome_request("get_state")
    if resp.get("ok"):
        res = resp.get("result", {})
        if not res:
            return "No active tab found."
        return f"Active Tab: {res.get('title')} (URL: {res.get('url')}, ID: {res.get('id')})"
    if resp.get("disconnected"):
        return CHROME_DISCONNECTED_MSG
    return f"Error from browser: {resp.get('error')}"

def open_url(url: str) -> str:
    """Opens a URL in the current active tab."""
    ok, clean_or_err = validate_chrome_url(url)
    if not ok:
        return clean_or_err
    resp = _send_chrome_request("navigate", {"url": clean_or_err})
    if resp.get("ok"):
        res = resp.get("result", {})
        return f"Navigated to {res.get('url')}."
    if resp.get("disconnected"):
        return CHROME_DISCONNECTED_MSG
    return f"Failed to navigate: {resp.get('error')}"

def new_tab(url: str) -> str:
    """Opens a URL in a new tab."""
    ok, clean_or_err = validate_chrome_url(url)
    if not ok:
        return clean_or_err
    resp = _send_chrome_request("new_tab", {"url": clean_or_err})
    if resp.get("ok"):
        res = resp.get("result", {})
        return f"Opened new tab at {res.get('url')} (Tab ID: {res.get('id')})."
    if resp.get("disconnected"):
        return CHROME_DISCONNECTED_MSG
    return f"Failed to open new tab: {resp.get('error')}"

def close_tab(tab_id: Optional[int] = None) -> str:
    """Closes the specified tab, or the active tab if none specified."""
    args = {"tab_id": tab_id} if tab_id else {}
    resp = _send_chrome_request("close_tab", args)
    if resp.get("ok"):
        return "Tab closed successfully."
    if resp.get("disconnected"):
        return CHROME_DISCONNECTED_MSG
    return f"Failed to close tab: {resp.get('error')}"

def list_tabs() -> str:
    """Lists all open tabs in the browser."""
    return chrome_list_tabs()

def activate_tab(tab_id: int) -> str:
    """Activates and focuses the specified tab by ID."""
    return chrome_switch_tab(tab_id=tab_id)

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
    if resp.get("disconnected"):
        return CHROME_DISCONNECTED_MSG
    return f"Failed to inspect page: {resp.get('error')}"

def click_web_element(echo_id: str, is_consequential_action: bool = False, bypass_confirmation: bool = False) -> str:
    """Clicks a web element identified by its echo_id."""
    resp = _send_chrome_request("click", {"echo_id": echo_id})
    if resp.get("ok"):
        return f"Clicked element {echo_id} successfully. Verify the expected change occurred by reading the page state."
    if resp.get("disconnected"):
        return CHROME_DISCONNECTED_MSG
    return f"Failed to click element {echo_id}: {resp.get('error')}"

def type_into_web_element(echo_id: str, text: str, is_consequential_action: bool = False, bypass_confirmation: bool = False) -> str:
    """Types text into a web element identified by its echo_id."""
    resp = _send_chrome_request("type", {"echo_id": echo_id, "text": text})
    if resp.get("ok"):
        return f"Typed text into element {echo_id} successfully. Verify the input was accepted."
    if resp.get("disconnected"):
        return CHROME_DISCONNECTED_MSG
    return f"Failed to type into element {echo_id}: {resp.get('error')}"

def read_webpage() -> str:
    """Reads the visible text of the current webpage."""
    resp = _send_chrome_request("read_webpage")
    if resp.get("ok"):
        return resp.get("result", "")
    if resp.get("disconnected"):
        return CHROME_DISCONNECTED_MSG
    return f"Failed to read webpage: {resp.get('error')}"

def scroll_webpage(direction: str) -> str:
    """Scrolls the current webpage 'up' or 'down'."""
    resp = _send_chrome_request("scroll_webpage", {"direction": direction})
    if resp.get("ok"):
        return f"Scrolled {direction} successfully."
    if resp.get("disconnected"):
        return CHROME_DISCONNECTED_MSG
    return f"Failed to scroll: {resp.get('error')}"

def go_back() -> str:
    """Navigates back in browser history."""
    resp = _send_chrome_request("go_back")
    if resp.get("ok"):
        return "Went back successfully."
    if resp.get("disconnected"):
        return CHROME_DISCONNECTED_MSG
    return f"Failed to go back: {resp.get('error')}"

def search_web(query: str) -> str:
    """Searches the web using a search engine and returns the resulting page."""
    url = f"https://duckduckgo.com/?q={urllib.parse.quote(query)}"
    resp = _send_chrome_request("navigate", {"url": url})
    if resp.get("ok"):
        return f"Searched for '{query}'. Current URL: {resp.get('result', {}).get('url')}"
    if resp.get("disconnected"):
        return CHROME_DISCONNECTED_MSG
    return f"Failed to search web: {resp.get('error')}"
