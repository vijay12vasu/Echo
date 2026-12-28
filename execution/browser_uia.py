"""
execution/browser_uia.py

Zero-extension universal browser awareness and tab control via Windows UI Automation.
Works across all Chrome accounts/profiles, Edge, Brave, Firefox, Opera, and Vivaldi
without requiring any browser extension.
"""

from __future__ import annotations

import json
import os
import re
import subprocess
import time
import urllib.parse
from contextlib import contextmanager
from typing import Any, Dict, List, Optional, Tuple


_CHROMIUM_LOCAL_STATE_PATHS: Dict[str, str] = {
    "chrome": os.path.expandvars(r"%LOCALAPPDATA%\Google\Chrome\User Data\Local State"),
    "edge": os.path.expandvars(r"%LOCALAPPDATA%\Microsoft\Edge\User Data\Local State"),
    "brave": os.path.expandvars(r"%LOCALAPPDATA%\BraveSoftware\Brave-Browser\User Data\Local State"),
}

_EMAIL_RE = re.compile(r"\b([A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,})\b")


BROWSER_PROCESS_MAP: Dict[str, str] = {
    "chrome.exe": "chrome",
    "msedge.exe": "edge",
    "brave.exe": "brave",
    "firefox.exe": "firefox",
    "opera.exe": "opera",
    "vivaldi.exe": "vivaldi",
}

_BROWSER_ALIASES: Dict[str, str] = {
    "chrome": "chrome",
    "google chrome": "chrome",
    "edge": "edge",
    "microsoft edge": "edge",
    "msedge": "edge",
    "brave": "brave",
    "firefox": "firefox",
    "mozilla firefox": "firefox",
    "opera": "opera",
    "vivaldi": "vivaldi",
}

_BROWSER_EXE_CANDIDATES: Dict[str, List[str]] = {
    "chrome": [
        r"C:\Program Files\Google\Chrome\Application\chrome.exe",
        r"C:\Program Files (x86)\Google\Chrome\Application\chrome.exe",
        os.path.expandvars(r"%LOCALAPPDATA%\Google\Chrome\Application\chrome.exe"),
    ],
    "edge": [
        r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe",
        r"C:\Program Files\Microsoft\Edge\Application\msedge.exe",
    ],
    "brave": [
        r"C:\Program Files\BraveSoftware\Brave-Browser\Application\brave.exe",
        r"C:\Program Files (x86)\BraveSoftware\Brave-Browser\Application\brave.exe",
        os.path.expandvars(r"%LOCALAPPDATA%\BraveSoftware\Brave-Browser\Application\brave.exe"),
    ],
    "firefox": [
        r"C:\Program Files\Mozilla Firefox\firefox.exe",
        r"C:\Program Files (x86)\Mozilla Firefox\firefox.exe",
    ],
    "opera": [
        os.path.expandvars(r"%LOCALAPPDATA%\Programs\Opera\opera.exe"),
    ],
    "vivaldi": [
        os.path.expandvars(r"%LOCALAPPDATA%\Vivaldi\Application\vivaldi.exe"),
    ],
}

_RESTRICTED_URL_PREFIXES = (
    "chrome://",
    "edge://",
    "chrome-extension://",
    "extension://",
    "moz-extension://",
    "file://",
    "about:",
    "devtools://",
    "view-source:",
    "javascript:",
    "data:",
    "vbscript:",
)

_BROWSER_TITLE_SUFFIXES = (
    " - Google Chrome",
    " - Microsoft​ Edge",
    " - Microsoft Edge",
    " - Brave",
    " — Mozilla Firefox",
    " - Mozilla Firefox",
    " - Opera",
    " - Vivaldi",
)


@contextmanager
def _uia_com_scope():
    """Initialize UIA COM apartment cleanly on worker threads."""
    try:
        import uiautomation as auto

        init_cls = getattr(auto, "UIAutomationInitializerInThread", None)
        if init_cls is not None:
            with init_cls():
                yield auto
        else:
            yield auto
    except Exception:
        yield None


def normalize_browser_filter(browser_filter: Optional[str]) -> Optional[str]:
    if not browser_filter:
        return None
    low = " ".join(str(browser_filter).strip().lower().split())
    if low in {"browser", "web", "any", "all"}:
        return None
    return _BROWSER_ALIASES.get(low, low if low in BROWSER_PROCESS_MAP.values() else None)


def _strip_browser_suffix(title: str) -> str:
    txt = str(title or "").strip()
    for suffix in _BROWSER_TITLE_SUFFIXES:
        if txt.endswith(suffix):
            return txt[: -len(suffix)].strip()
    # Chrome profile suffixes often look like "... - Google Chrome - Personal"
    m = re.match(r"^(.+?)\s+-\s+Google Chrome(?:\s+-\s+.+)?$", txt)
    if m:
        return m.group(1).strip()
    return txt


def is_restricted_url(url: str) -> bool:
    low = str(url or "").strip().lower()
    if not low:
        return False
    return any(low.startswith(prefix) for prefix in _RESTRICTED_URL_PREFIXES)


def _validate_http_url(url: str) -> Tuple[bool, str]:
    raw = str(url or "").strip().strip('"\'<>')
    if not raw:
        return False, "Missing URL."
    low = raw.lower()
    for bad in ("javascript:", "data:", "vbscript:", "file://", "chrome://", "edge://", "chrome-extension://", "about:"):
        if low.startswith(bad):
            return False, f"Blocked URL scheme for browser navigation: {raw}"
    if "://" not in raw:
        raw = f"https://{raw}"
    parsed = urllib.parse.urlparse(raw)
    if parsed.scheme.lower() not in {"http", "https"} or not parsed.netloc or any(c.isspace() for c in raw):
        return False, f"Invalid http/https URL: {raw}"
    return True, raw


def _enumerate_browser_windows(browser_filter: Optional[str] = None) -> List[Dict[str, Any]]:
    """Return top-level visible browser windows in OS Z-order, ignoring Echo's own PID."""
    if os.name != "nt":
        return []
    target_browser = normalize_browser_filter(browser_filter)
    try:
        import psutil
        import win32gui
        import win32process
    except Exception:
        return []

    own_pid = os.getpid()
    pid_name_cache: Dict[int, str] = {}
    windows: List[Dict[str, Any]] = []

    def _proc_name(pid: int) -> str:
        if pid in pid_name_cache:
            return pid_name_cache[pid]
        try:
            name = psutil.Process(pid).name().lower()
        except Exception:
            name = ""
        pid_name_cache[pid] = name
        return name

    def _callback(hwnd, _extra):
        try:
            if not win32gui.IsWindowVisible(hwnd):
                return True
            cls_name = (win32gui.GetClassName(hwnd) or "").lower()
            if cls_name.startswith("qt"):
                return True
            title = (win32gui.GetWindowText(hwnd) or "").strip()
            if not title:
                return True
            _, pid = win32process.GetWindowThreadProcessId(hwnd)
            if not pid or pid == own_pid:
                return True
            exe_name = _proc_name(pid)
            browser = BROWSER_PROCESS_MAP.get(exe_name)
            if not browser:
                return True
            if target_browser and browser != target_browser:
                return True
            windows.append({
                "browser": browser,
                "window_title": title,
                "window_hwnd": int(hwnd),
                "pid": int(pid),
                "minimized": bool(win32gui.IsIconic(hwnd)),
            })
        except Exception:
            pass
        return True

    try:
        win32gui.EnumWindows(_callback, None)
    except Exception:
        return []
    return windows


def _load_chromium_profile_map(
    browser_name: str,
    local_state_path: Optional[str] = None,
) -> List[Dict[str, str]]:
    """Read-only Chromium Local State profile metadata (info_cache)."""
    b_low = str(browser_name or "").strip().lower()
    path = local_state_path or _CHROMIUM_LOCAL_STATE_PATHS.get(b_low)
    if not path or not os.path.isfile(path):
        return []
    try:
        with open(path, "r", encoding="utf-8", errors="ignore") as f:
            data = json.load(f)
        info_cache = (data.get("profile") or {}).get("info_cache") or {}
        if not isinstance(info_cache, dict):
            return []
        profiles: List[Dict[str, str]] = []
        for prof_dir, meta in info_cache.items():
            if not isinstance(meta, dict):
                continue
            profiles.append({
                "profile_dir": str(prof_dir or ""),
                "profile_name": str(meta.get("name") or "").strip(),
                "gaia_name": str(meta.get("gaia_name") or "").strip(),
                "gaia_given_name": str(meta.get("gaia_given_name") or "").strip(),
                "shortcut_name": str(meta.get("shortcut_name") or "").strip(),
                "account_email": str(meta.get("user_name") or "").strip(),
            })
        return profiles
    except Exception:
        return []


def _extract_title_profile_hint(window_title: str) -> str:
    txt = str(window_title or "").strip()
    m_chrome = re.match(r"^.+?\s+-\s+Google Chrome\s+-\s+(.+)$", txt)
    if m_chrome:
        return m_chrome.group(1).strip()
    m_edge = re.match(r"^.+?\s+-\s+([^-]+?)\s+-\s+Microsoft\u200b?\s*Edge$", txt)
    if m_edge:
        return m_edge.group(1).strip()
    return ""


def _detect_window_profile(
    auto,
    root,
    win_info: Dict[str, Any],
    deadline: float,
    profiles: Optional[List[Dict[str, str]]] = None,
) -> Tuple[str, str]:
    """Resolve active profile_name and account_email for a Chromium browser window via UIA + Local State."""
    browser_name = str(win_info.get("browser") or "").lower()
    if browser_name not in {"chrome", "edge", "brave"}:
        return "", ""

    low_win_title = str(win_info.get("window_title") or "").lower()
    if any(tok in low_win_title for tok in ("inprivate", "incognito", "(guest)")):
        return "", ""

    prof_list = profiles if profiles is not None else _load_chromium_profile_map(browser_name)
    title_hint = _extract_title_profile_hint(win_info.get("window_title", ""))
    avatar_texts: List[str] = []

    if auto is not None and root is not None:
        doc_type = getattr(auto.ControlType, "DocumentControl", None)
        btn_type = getattr(auto.ControlType, "ButtonControl", None)
        menu_type = getattr(auto.ControlType, "MenuItemControl", None)
        stack: List[Tuple[Any, int]] = [(root, 0)]
        visited = 0
        while stack and time.monotonic() < deadline and visited < 220:
            ctrl, depth = stack.pop(0)
            visited += 1
            try:
                ctype = getattr(ctrl, "ControlType", None)
                if ctype == doc_type:
                    continue
                cname = str(getattr(ctrl, "Name", "") or "").strip()
                cls_name = str(getattr(ctrl, "ClassName", "") or "")
                auto_id = str(getattr(ctrl, "AutomationId", "") or "")
                is_avatar = (
                    "avatar" in cls_name.lower()
                    or "avatar" in auto_id.lower()
                    or "profile" in auto_id.lower()
                    or (ctype in {btn_type, menu_type} and (
                        "profile" in cname.lower()
                        or "signed in" in cname.lower()
                        or "@" in cname
                        or "guest" in cname.lower()
                    ))
                )
                if is_avatar and cname:
                    avatar_texts.append(cname)
                elif ctype in {btn_type, menu_type} and cname and prof_list:
                    # Also match exact profile display name/gaia name shown directly on button
                    cn_low = cname.lower()
                    for pr in prof_list:
                        if any(
                            v and v.lower() == cn_low
                            for v in (pr["profile_name"], pr["gaia_name"], pr["gaia_given_name"], pr["shortcut_name"])
                        ):
                            avatar_texts.append(cname)
                            break
                if depth < 7:
                    children = ctrl.GetChildren()
                    if children:
                        for ch in children:
                            stack.append((ch, depth + 1))
            except Exception:
                continue

    combined_hints = avatar_texts + ([title_hint] if title_hint else [])
    for hint in combined_hints:
        if any(tok in hint.lower() for tok in ("guest", "incognito", "inprivate")):
            return "", ""

    # 1. Direct email match in UIA avatar text or window hint
    for hint in combined_hints:
        em = _EMAIL_RE.search(hint)
        if em:
            email = em.group(1)
            for pr in prof_list:
                if pr["account_email"].lower() == email.lower():
                    pname = pr["profile_name"] or pr["gaia_name"] or pr["shortcut_name"]
                    return pname, pr["account_email"]
            return title_hint or "", email

    # 2. Match against Local State info_cache display names / gaia names
    if prof_list and combined_hints:
        best_match = None
        best_score = 0
        for hint in combined_hints:
            h_low = hint.lower()
            for pr in prof_list:
                candidates = [
                    (pr["gaia_name"], 4),
                    (pr["profile_name"], 3),
                    (pr["shortcut_name"], 3),
                    (pr["gaia_given_name"], 2),
                ]
                for val, score in candidates:
                    v_low = val.lower()
                    if not v_low or v_low in {"chrome", "edge", "brave", "profile", "you"}:
                        continue
                    if v_low == h_low or re.search(rf"\b{re.escape(v_low)}\b", h_low):
                        # Prefer profiles that actually carry an account_email on tie
                        adj = score + (1 if pr["account_email"] else 0)
                        if adj > best_score:
                            best_score = adj
                            best_match = pr
        if best_match is not None:
            pname = best_match["profile_name"] or best_match["gaia_name"] or best_match["shortcut_name"]
            return pname, best_match["account_email"]

    # 3. Safe single-profile fallback when Chromium only has 1 signed-in profile and UIA saw an avatar button
    signed_in = [pr for pr in prof_list if pr["account_email"]]
    if len(signed_in) == 1 and avatar_texts:
        only = signed_in[0]
        pname = only["profile_name"] or only["gaia_name"] or only["shortcut_name"]
        return pname, only["account_email"]

    return title_hint, ""


def _extract_tabs_from_window(
    auto,
    win_info: Dict[str, Any],
    deadline: float,
    profiles: Optional[List[Dict[str, str]]] = None,
) -> List[Dict[str, Any]]:
    """Extract TabItem controls cleanly from one browser HWND within a strict time bound."""
    hwnd = int(win_info["window_hwnd"])
    try:
        root = auto.ControlFromHandle(hwnd)
        if not root:
            return []
    except Exception:
        return []

    profile_name, account_email = _detect_window_profile(auto, root, win_info, min(deadline, time.monotonic() + 0.6), profiles=profiles)

    tab_type = getattr(auto.ControlType, "TabItemControl", None)
    tabs: List[Dict[str, Any]] = []
    seen_titles = set()
    active_window_sub = _strip_browser_suffix(win_info.get("window_title", "")).lower()

    stack: List[Tuple[Any, int]] = [(root, 0)]
    nodes_visited = 0
    max_nodes = 350

    while stack and time.monotonic() < deadline and nodes_visited < max_nodes:
        ctrl, depth = stack.pop(0)
        nodes_visited += 1
        try:
            ctype = getattr(ctrl, "ControlType", None)
            if ctype == tab_type:
                raw_name = str(getattr(ctrl, "Name", "") or "").strip()
                clean_title = re.sub(r"\s+(?:Audio playing|Muted|New tab badge).*$", "", raw_name, flags=re.I).strip()
                if clean_title and clean_title.lower() not in {"tab actions", "search tabs"}:
                    is_selected = False
                    try:
                        sel = ctrl.GetSelectionItemPattern()
                        if sel is not None:
                            is_selected = bool(sel.IsSelected)
                    except Exception:
                        pass
                    if not is_selected and active_window_sub and clean_title.lower().startswith(active_window_sub[:24]):
                        is_selected = True
                    dedup_key = (hwnd, len(tabs), clean_title)
                    if dedup_key not in seen_titles:
                        seen_titles.add(dedup_key)
                        tabs.append({
                            "browser": win_info["browser"],
                            "profile_name": profile_name,
                            "account_email": account_email,
                            "window_title": win_info["window_title"],
                            "window_hwnd": hwnd,
                            "tab_index": len(tabs) + 1,
                            "title": clean_title,
                            "active": is_selected,
                            "_control": ctrl,
                        })
                continue
            if depth < 8:
                children = ctrl.GetChildren()
                if children:
                    for ch in children:
                        stack.append((ch, depth + 1))
        except Exception:
            continue

    # Fallback: if a minimized or custom browser window exposed 0 TabItems, surface its window title as 1 tab
    if not tabs and win_info.get("window_title"):
        tabs.append({
            "browser": win_info["browser"],
            "profile_name": profile_name,
            "account_email": account_email,
            "window_title": win_info["window_title"],
            "window_hwnd": hwnd,
            "tab_index": 1,
            "title": _strip_browser_suffix(win_info["window_title"]) or win_info["window_title"],
            "active": True,
            "_control": None,
        })
    return tabs


def uia_list_browser_tabs(browser_filter: Optional[str] = None, timeout: float = 3.0) -> List[Dict[str, Any]]:
    """List open tabs across all matching browser windows without any extension."""
    windows = _enumerate_browser_windows(browser_filter=browser_filter)
    if not windows:
        return []
    deadline = time.monotonic() + max(0.5, min(float(timeout or 3.0), 5.0))
    all_tabs: List[Dict[str, Any]] = []
    with _uia_com_scope() as auto:
        if auto is None:
            for idx, w in enumerate(windows, 1):
                all_tabs.append({
                    "browser": w["browser"],
                    "window_title": w["window_title"],
                    "window_hwnd": w["window_hwnd"],
                    "tab_index": idx,
                    "title": _strip_browser_suffix(w["window_title"]),
                    "active": (idx == 1 and not w.get("minimized")),
                })
            return all_tabs

        for w in windows:
            if time.monotonic() >= deadline:
                break
            win_tabs = _extract_tabs_from_window(auto, w, deadline)
            for item in win_tabs:
                item.pop("_control", None)
                all_tabs.append(item)
    return all_tabs


def _read_address_bar_and_document(auto, hwnd: int, include_content: bool, deadline: float) -> Tuple[str, str]:
    """Read address bar URL and sanitized visible Document text from one browser HWND."""
    try:
        root = auto.ControlFromHandle(hwnd)
        if not root:
            return "", ""
    except Exception:
        return "", ""

    edit_type = getattr(auto.ControlType, "EditControl", None)
    doc_type = getattr(auto.ControlType, "DocumentControl", None)
    url = ""
    doc_ctrl = None

    stack: List[Tuple[Any, int]] = [(root, 0)]
    nodes = 0
    while stack and time.monotonic() < deadline and nodes < 450:
        ctrl, depth = stack.pop(0)
        nodes += 1
        try:
            ctype = getattr(ctrl, "ControlType", None)
            cname = str(getattr(ctrl, "Name", "") or "")
            if not url and ctype == edit_type:
                lname = cname.lower()
                if any(k in lname for k in ("address", "search bar", "location", "url", "omnibox")) or (
                    depth <= 7 and not any(k in lname for k in ("find", "search tabs", "password"))
                ):
                    try:
                        val_pat = ctrl.GetValuePattern()
                        cand = str((val_pat.Value if val_pat else "") or "").strip()
                        if cand and ("." in cand or "://" in cand or cand.startswith(("chrome://", "edge://", "about:", "localhost"))):
                            url = cand
                    except Exception:
                        pass
            if ctype == doc_type and doc_ctrl is None:
                doc_ctrl = ctrl
                if not include_content:
                    if url:
                        break
                continue
            if depth < 10:
                children = ctrl.GetChildren()
                if children:
                    for ch in children:
                        stack.append((ch, depth + 1))
        except Exception:
            continue

    if url and "://" not in url and "." in url and " " not in url:
        url = f"https://{url}"

    if not include_content or doc_ctrl is None or (url and is_restricted_url(url)):
        return url, ""

    # Extract readable visible text from DocumentControl subtree, skipping password/offscreen controls
    text_chunks: List[str] = []
    seen_recent = set()
    doc_stack: List[Tuple[Any, int]] = [(doc_ctrl, 0)]
    doc_nodes = 0
    total_chars = 0
    max_chars = 12000

    text_types = {
        getattr(auto.ControlType, "TextControl", None),
        getattr(auto.ControlType, "HyperlinkControl", None),
        getattr(auto.ControlType, "ButtonControl", None),
        getattr(auto.ControlType, "HeaderControl", None),
        getattr(auto.ControlType, "ListItemControl", None),
    }

    while doc_stack and time.monotonic() < deadline and doc_nodes < 800 and total_chars < max_chars:
        ctrl, depth = doc_stack.pop(0)
        doc_nodes += 1
        try:
            ctype = getattr(ctrl, "ControlType", None)
            cname = str(getattr(ctrl, "Name", "") or "").strip()
            is_pwd = False
            try:
                is_pwd = bool(getattr(ctrl, "IsPassword", False))
            except Exception:
                pass
            if is_pwd or (ctype == edit_type and "password" in cname.lower()):
                continue
            try:
                if getattr(ctrl, "IsOffscreen", False):
                    continue
            except Exception:
                pass

            if ctype in text_types or ctype == doc_type:
                if cname and len(cname) >= 2 and cname not in seen_recent:
                    seen_recent.add(cname)
                    text_chunks.append(cname)
                    total_chars += len(cname) + 1
            if depth < 14 and total_chars < max_chars:
                children = ctrl.GetChildren()
                if children:
                    for ch in children:
                        doc_stack.append((ch, depth + 1))
        except Exception:
            continue

    combined = "\n".join(text_chunks).replace("\x00", "")
    combined = re.sub(r"\n{3,}", "\n\n", combined).strip()
    if len(combined) > max_chars:
        combined = combined[:max_chars].rstrip()
    return url, combined


def uia_get_active_browser_page(
    browser_filter: Optional[str] = None,
    include_content: bool = True,
    timeout: float = 3.0,
) -> Dict[str, Any]:
    """Read active tab title, URL, and sanitized Document text from the topmost browser window."""
    windows = _enumerate_browser_windows(browser_filter=browser_filter)
    if not windows:
        return {"ok": False, "no_browser": True, "error": "No open browser window found."}

    non_minimized = [w for w in windows if not w.get("minimized")]
    target_win = non_minimized[0] if non_minimized else windows[0]
    deadline = time.monotonic() + max(0.5, min(float(timeout or 3.0), 5.0))
    title = _strip_browser_suffix(target_win["window_title"])
    url = ""
    text = ""
    profile_name = ""
    account_email = ""

    with _uia_com_scope() as auto:
        if auto is not None:
            win_tabs = _extract_tabs_from_window(auto, target_win, min(deadline, time.monotonic() + 1.0))
            selected = next((t for t in win_tabs if t.get("active")), win_tabs[0] if win_tabs else None)
            if selected:
                if selected.get("title"):
                    title = selected["title"]
                profile_name = str(selected.get("profile_name") or "")
                account_email = str(selected.get("account_email") or "")
            url, text = _read_address_bar_and_document(auto, target_win["window_hwnd"], include_content, deadline)

    if include_content and url and is_restricted_url(url):
        return {
            "ok": False,
            "browser": target_win["browser"],
            "profile_name": profile_name,
            "account_email": account_email,
            "title": title,
            "url": url,
            "error": f"I cannot read restricted internal browser or local pages ({url}).",
        }

    return {
        "ok": True,
        "browser": target_win["browser"],
        "profile_name": profile_name,
        "account_email": account_email,
        "window_hwnd": target_win["window_hwnd"],
        "title": title,
        "url": url,
        "text": text,
    }


def _find_browser_executable(browser_name: Optional[str]) -> Optional[str]:
    if not browser_name:
        return None
    for cand in _BROWSER_EXE_CANDIDATES.get(browser_name, []):
        if cand and os.path.isfile(cand):
            return cand
    return None


def uia_open_browser_tab(url: str, browser_filter: Optional[str] = None) -> Dict[str, Any]:
    """Validate http/https URL and open it cleanly via target browser or OS default handler."""
    ok, normalized_or_err = _validate_http_url(url)
    if not ok:
        return {"ok": False, "error": normalized_or_err}

    target_browser = normalize_browser_filter(browser_filter)
    try:
        if target_browser:
            exe = _find_browser_executable(target_browser)
            if exe:
                subprocess.Popen([exe, normalized_or_err], close_fds=True)
                return {"ok": True, "browser": target_browser, "url": normalized_or_err}
        if os.name == "nt":
            os.startfile(normalized_or_err)
            return {"ok": True, "browser": target_browser or "default", "url": normalized_or_err}
        return {"ok": False, "error": "Unsupported platform for browser launch."}
    except Exception as exc:
        return {"ok": False, "error": f"Failed to open URL in browser: {exc}"}


def _focus_browser_window(hwnd: int) -> bool:
    try:
        import win32con
        import win32gui

        if win32gui.IsIconic(hwnd):
            win32gui.ShowWindow(hwnd, win32con.SW_RESTORE)
        win32gui.SetForegroundWindow(hwnd)
        return True
    except Exception:
        return False


def _match_tab_entry(tabs: List[Dict[str, Any]], query: str) -> List[Dict[str, Any]]:
    q = " ".join(str(query or "").strip().lower().split())
    if not q:
        return []
    m_idx = re.fullmatch(r"(?:tab\s*)?#?(\d+)", q)
    if m_idx:
        idx = int(m_idx.group(1))
        exact_idx = [t for t in tabs if int(t.get("tab_index", -1)) == idx]
        if exact_idx:
            return exact_idx

    exact = [t for t in tabs if str(t.get("title") or "").lower() == q]
    if exact:
        return exact
    return [
        t for t in tabs
        if q in str(t.get("title") or "").lower() or q in str(t.get("window_title") or "").lower()
    ]


def uia_switch_browser_tab(
    query: str,
    browser_filter: Optional[str] = None,
    timeout: float = 3.0,
) -> Dict[str, Any]:
    """Focus the browser window containing a matching tab and select that tab via UIA."""
    windows = _enumerate_browser_windows(browser_filter=browser_filter)
    if not windows:
        return {"ok": False, "no_browser": True, "error": "No open browser window found."}

    deadline = time.monotonic() + max(0.5, min(float(timeout or 3.0), 5.0))
    collected: List[Dict[str, Any]] = []
    with _uia_com_scope() as auto:
        if auto is None:
            return {"ok": False, "error": "Windows UI Automation is unavailable in this environment."}
        for w in windows:
            if time.monotonic() >= deadline:
                break
            collected.extend(_extract_tabs_from_window(auto, w, deadline))

        matches = _match_tab_entry(collected, query)
        if not matches:
            return {"ok": False, "error": f"No open browser tab matched '{query}'."}

        target = matches[0]
        _focus_browser_window(int(target["window_hwnd"]))
        ctrl = target.get("_control")
        if ctrl is not None:
            try:
                sel = ctrl.GetSelectionItemPattern()
                if sel is not None:
                    sel.Select()
            except Exception:
                try:
                    ctrl.Click(simulateMove=False)
                except Exception:
                    pass
        return {
            "ok": True,
            "browser": target["browser"],
            "title": target["title"],
            "tab_index": target["tab_index"],
            "window_hwnd": target["window_hwnd"],
        }


def uia_close_browser_tab(
    query: Optional[str] = None,
    browser_filter: Optional[str] = None,
    timeout: float = 3.0,
) -> Dict[str, Any]:
    """Close ONLY a single matched browser tab (by query or current active tab); never bulk-closes."""
    windows = _enumerate_browser_windows(browser_filter=browser_filter)
    if not windows:
        return {"ok": False, "no_browser": True, "error": "No open browser window found."}

    deadline = time.monotonic() + max(0.5, min(float(timeout or 3.0), 5.0))
    with _uia_com_scope() as auto:
        if auto is None:
            return {"ok": False, "error": "Windows UI Automation is unavailable in this environment."}

        q_clean = " ".join(str(query or "").strip().split())
        if q_clean and q_clean.lower() not in {"current", "active", "this"}:
            collected: List[Dict[str, Any]] = []
            for w in windows:
                if time.monotonic() >= deadline:
                    break
                collected.extend(_extract_tabs_from_window(auto, w, deadline))
            matches = _match_tab_entry(collected, q_clean)
            if not matches:
                return {"ok": False, "error": f"No open browser tab matched '{q_clean}'."}
            if len(matches) > 1:
                preview = ", ".join(m["title"] for m in matches[:3])
                return {
                    "ok": False,
                    "error": f"Multiple browser tabs matched '{q_clean}' ({preview}). Specify a more exact tab title so only one tab is closed.",
                }
            target = matches[0]
        else:
            non_minimized = [w for w in windows if not w.get("minimized")]
            win = non_minimized[0] if non_minimized else windows[0]
            win_tabs = _extract_tabs_from_window(auto, win, deadline)
            if not win_tabs:
                return {"ok": False, "error": "Could not locate an active browser tab to close."}
            target = next((t for t in win_tabs if t.get("active")), win_tabs[0])

        hwnd = int(target["window_hwnd"])
        _focus_browser_window(hwnd)
        ctrl = target.get("_control")
        closed = False

        if ctrl is not None:
            # Prefer selecting the target tab then clicking its nested Close ButtonControl
            try:
                sel = ctrl.GetSelectionItemPattern()
                if sel is not None:
                    sel.Select()
            except Exception:
                pass
            try:
                btn_type = getattr(auto.ControlType, "ButtonControl", None)
                for ch in (ctrl.GetChildren() or []):
                    if getattr(ch, "ControlType", None) == btn_type:
                        cname = str(getattr(ch, "Name", "") or "").lower()
                        if "close" in cname:
                            try:
                                ch.GetInvokePattern().Invoke()
                            except Exception:
                                ch.Click(simulateMove=False)
                            closed = True
                            break
            except Exception:
                pass

        if not closed:
            # Guard: only send Ctrl+W if OS foreground window is actually our target browser HWND
            try:
                import ctypes
                import win32gui

                if int(win32gui.GetForegroundWindow()) == hwnd:
                    VK_CONTROL = 0x11
                    VK_W = 0x57
                    KEYEVENTF_KEYUP = 0x0002
                    ctypes.windll.user32.keybd_event(VK_CONTROL, 0, 0, 0)
                    ctypes.windll.user32.keybd_event(VK_W, 0, 0, 0)
                    ctypes.windll.user32.keybd_event(VK_W, 0, KEYEVENTF_KEYUP, 0)
                    ctypes.windll.user32.keybd_event(VK_CONTROL, 0, KEYEVENTF_KEYUP, 0)
                    closed = True
            except Exception:
                pass

        if not closed:
            return {"ok": False, "error": f"Could not close browser tab '{target['title']}'."}

        return {
            "ok": True,
            "browser": target["browser"],
            "title": target["title"],
            "window_hwnd": hwnd,
        }
