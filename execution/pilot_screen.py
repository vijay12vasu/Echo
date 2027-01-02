"""
execution/pilot_screen.py

UIA-first + zero-download Windows WinRT OCR fallback inspector for Echo Safe Pilot Mode.
Strictly excludes Echo's own windows/PID, redacts/blocks password and banking contexts,
and never sends desktop screenshots to cloud providers.
Adapted cleanly from OpenUltron's UIA + WinRT OCR screen text inspection (Apache License 2.0).
"""

from __future__ import annotations

import os
import re
import socket
import time
from collections import deque
from typing import Any, Dict, List, Optional, Tuple

from execution.browser_uia import _uia_com_scope
from execution.screen_vision import (
    _get_topmost_non_echo_window,
    capture_screen_local,
    extract_winrt_ocr_lines,
)


_PASSWORD_NAME_RE = re.compile(
    r"\b(?:password|passcode|passwd|pin\s*code|cvv|cvc|security\s*code|secret\s*key)\b",
    re.IGNORECASE,
)

_SENSITIVE_WINDOW_RE = re.compile(
    r"\b(?:"
    r"1password|bitwarden|keepass|lastpass|dashlane|nordpass|proton\s*pass|"
    r"credential\s*manager|windows\s*security|user\s*account\s*control|"
    r"online\s*banking|net\s*banking|internet\s*banking|"
    r"checkout|make\s+payment|payment\s+details|credit\s*card|debit\s*card|"
    r"paypal|stripe\s+checkout|razorpay|chase\.com|hdfcbank|icicibank|sbi\s+online"
    r")\b",
    re.IGNORECASE,
)

_INTERACTIVE_UIA_TYPES = {
    "Button",
    "Edit",
    "Document",
    "ComboBox",
    "CheckBox",
    "RadioButton",
    "MenuItem",
    "TabItem",
    "Hyperlink",
    "Link",
    "ListItem",
    "TreeItem",
    "Slider",
    "SplitButton",
    "Custom",
}

_BROWSER_ADDRESS_NAMES = re.compile(
    r"address\s+and\s+search\s+bar|search\s+with\s+.*|enter\s+address|location",
    re.IGNORECASE,
)


def _window_rect(hwnd: int) -> Optional[Tuple[int, int, int, int]]:
    if os.name != "nt" or not hwnd:
        return None
    try:
        import win32gui
        rect = win32gui.GetWindowRect(int(hwnd))
        l, t, r, b = int(rect[0]), int(rect[1]), int(rect[2]), int(rect[3])
        if (r - l) >= 80 and (b - t) >= 60:
            return (l, t, r, b)
    except Exception:
        pass
    return None


_KNOWN_BROWSER_STEMS = frozenset({
    "chrome", "msedge", "edge", "brave", "firefox", "opera", "vivaldi",
})


def is_browser_app_name(app_name: Optional[str]) -> bool:
    low = str(app_name or "").strip().lower()
    if low.endswith(".exe"):
        low = low[:-4]
    return low in _KNOWN_BROWSER_STEMS


def _find_window_by_title_or_topmost(
    target_title: Optional[str] = None,
    exclude_pids: Optional[set] = None,
) -> Dict[str, Any]:
    """Locate an already-open non-Echo window by query or return the topmost non-Echo window."""
    if not target_title or os.name != "nt":
        return _get_topmost_non_echo_window(exclude_pids=exclude_pids)

    query = str(target_title).strip().lower()
    if not query:
        return _get_topmost_non_echo_window(exclude_pids=exclude_pids)

    # If caller asked generically for "browser", prefer topmost window if it's already a browser.
    if query == "browser":
        top = _get_topmost_non_echo_window(exclude_pids=exclude_pids)
        if top and is_browser_app_name(top.get("app")):
            return top

    try:
        import psutil
        import win32gui
        import win32process
    except Exception:
        return _get_topmost_non_echo_window(exclude_pids=exclude_pids)

    blocked_pids = {os.getpid()}
    if exclude_pids:
        blocked_pids.update(int(p) for p in exclude_pids if p)

    matched: Dict[str, Any] = {}

    def _cb(hwnd, _extra):
        if matched:
            return False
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
            if not pid or int(pid) in blocked_pids:
                return True
            try:
                proc_name = psutil.Process(int(pid)).name()
            except Exception:
                proc_name = ""
            app_stem = proc_name[:-4] if proc_name.lower().endswith(".exe") else proc_name
            stem_low = app_stem.lower()
            is_match = (
                (query == "browser" and is_browser_app_name(stem_low))
                or (query == "edge" and stem_low in {"msedge", "edge"})
                or (query in title.lower() or query in stem_low)
            )
            if is_match:
                rect = _window_rect(hwnd)
                if rect:
                    matched.update({
                        "hwnd": int(hwnd),
                        "pid": int(pid),
                        "title": title,
                        "app": app_stem or "Window",
                        "exe": proc_name,
                        "rect": rect,
                    })
                    return False
        except Exception:
            pass
        return True

    try:
        win32gui.EnumWindows(_cb, None)
    except Exception:
        pass
    return matched or _get_topmost_non_echo_window(exclude_pids=exclude_pids)


def extract_window_ocr_elements(
    hwnd: int,
    *,
    rect: Optional[Tuple[int, int, int, int]] = None,
    start_id: int = 1,
    timeout: float = 3.0,
) -> List[Dict[str, Any]]:
    """Capture the target window locally and extract clickable text elements via Windows WinRT OCR."""
    win_rect = rect or _window_rect(hwnd)
    if not win_rect:
        return []
    try:
        shot_path = capture_screen_local(hide_echo_window=True, bbox=win_rect)
        ocr_lines = extract_winrt_ocr_lines(shot_path, timeout=timeout)
    except Exception:
        return []

    win_l, win_t, _, _ = win_rect
    elements: List[Dict[str, Any]] = []
    next_id = int(start_id)
    for line in ocr_lines:
        txt = str(line.get("text") or "").strip()
        box = line.get("bbox") or []
        if not txt or len(box) != 4:
            continue
        abs_box = [
            int(win_l + box[0]),
            int(win_t + box[1]),
            int(win_l + box[2]),
            int(win_t + box[3]),
        ]
        elements.append({
            "id": next_id,
            "name": txt[:140],
            "control_type": "OCRText",
            "bbox": abs_box,
            "enabled": True,
            "is_password": bool(_PASSWORD_NAME_RE.search(txt)),
            "source": "ocr",
        })
        next_id += 1
    return elements


def detect_sensitive_context(
    window_title: str,
    url: str = "",
    elements: Optional[List[Dict[str, Any]]] = None,
) -> Tuple[bool, str]:
    """Hard-block Pilot whenever a password field, UAC/credential dialog, password manager, or payment screen appears."""
    title_str = str(window_title or "").strip()
    url_str = str(url or "").strip()
    combined_meta = f"{title_str} {url_str}".strip()

    if _SENSITIVE_WINDOW_RE.search(combined_meta):
        return True, "Detected sensitive credential, password manager, banking, or payment screen."

    for el in (elements or []):
        if not isinstance(el, dict):
            continue
        if el.get("is_password") is True:
            return True, "Detected a password input field on the active screen."
        el_name = str(el.get("name") or "")
        ctype = str(el.get("control_type") or "")
        if ctype in {"Edit", "Document", "ComboBox"} and _PASSWORD_NAME_RE.search(el_name):
            return True, f"Detected sensitive input control ('{el_name[:40]}')."
        if _PASSWORD_NAME_RE.search(el_name) and re.search(r"\b(?:enter|type|confirm|verify)\b", el_name, re.I):
            return True, "Detected a sensitive credential prompt on screen."

    return False, ""


_CAPTCHA_CHECKPOINT_RE = re.compile(
    r"\b(?:"
    r"captcha|re-?captcha|hcaptcha|turnstile|cf-challenge|"
    r"verify\s+you\s+are\s+human|are\s+you\s+(?:a\s+)?robot|"
    r"human\s+verification|i'?m\s+not\s+a\s+robot|"
    r"puzzle\s+verification|just\s+a\s+moment"
    r")\b|cdn-cgi/challenge|challenges\.cloudflare\.com|google\.com/recaptcha",
    re.IGNORECASE,
)

_OTP_2FA_CHECKPOINT_RE = re.compile(
    r"\b(?:"
    r"two-?factor|2fa|multi-?factor|mfa|authenticator\s+code|"
    r"enter\s+(?:the\s+)?(?:otp|verification\s+code|6-digit\s+code|one-time\s+(?:code|passcode))|"
    r"(?:otp|verification\s+code)\s+(?:sent|required|prompt)|"
    r"verify\s+your\s+identity|check\s+your\s+(?:phone|email)\s+for\s+(?:a\s+)?code|"
    r"approve\s+sign-?in"
    r")\b",
    re.IGNORECASE,
)


def detect_human_checkpoint(
    window_title: str,
    url: str = "",
    elements: Optional[List[Dict[str, Any]]] = None,
) -> Tuple[bool, str]:
    """Identify human-in-the-loop CAPTCHA or 2FA/OTP gates that warrant auto-pause rather than hard refusal."""
    blocked, _ = detect_sensitive_context(window_title, url, elements)
    if blocked:
        # Password fields, Credential Manager, UAC, and banking screens stay strictly hard-blocked.
        return False, ""

    chunks = [str(window_title or "").strip(), str(url or "").strip()]
    for el in (elements or []):
        if isinstance(el, dict) and el.get("name"):
            chunks.append(str(el.get("name") or "").strip())
    haystack = " ".join(c for c in chunks if c)
    if not haystack:
        return False, ""

    if _CAPTCHA_CHECKPOINT_RE.search(haystack):
        return True, "CAPTCHA / human verification detected."
    if _OTP_2FA_CHECKPOINT_RE.search(haystack):
        return True, "2FA / verification code prompt detected."
    return False, ""


def _is_local_cdp_listening(cdp_url: str = "http://127.0.0.1:9222", timeout_s: float = 0.15) -> bool:
    """Fast non-blocking probe to ensure Playwright CDP attach is only attempted when a debug port is open."""
    try:
        m = re.match(r"^https?://([^:/]+):(\d+)", str(cdp_url or "").strip(), re.IGNORECASE)
        host = m.group(1) if m else "127.0.0.1"
        port = int(m.group(2)) if m else 9222
        if host not in {"127.0.0.1", "localhost"}:
            return False
        with socket.create_connection((host, port), timeout=timeout_s):
            return True
    except OSError:
        return False


def extract_browser_dom_elements(
    *,
    window_title: str = "",
    url: str = "",
    win_rect: Optional[Tuple[int, int, int, int]] = None,
    start_id: int = 1,
    max_elements: int = 35,
    cdp_url: Optional[str] = None,
    timeout_s: float = 2.0,
) -> Tuple[List[Dict[str, Any]], str]:
    """Safely read non-password visible DOM landmarks from an already-open local CDP browser."""
    if detect_sensitive_context(window_title, url, [])[0] or detect_human_checkpoint(window_title, url, [])[0]:
        return [], url

    target_cdp = str(cdp_url or os.environ.get("ECHO_BROWSER_CDP_URL") or "http://127.0.0.1:9222").strip()
    if not _is_local_cdp_listening(target_cdp):
        return [], url

    try:
        from playwright.sync_api import sync_playwright
    except Exception:
        return [], url

    timeout_ms = max(400, min(int(float(timeout_s) * 1000), 2500))
    win_l = int(win_rect[0]) if win_rect and len(win_rect) == 4 else 0
    win_t = int(win_rect[1]) if win_rect and len(win_rect) == 4 else 0
    chrome_top_offset = 76 if win_rect and len(win_rect) == 4 else 0

    dom_script = """() => {
        const out = [];
        const sel = 'a, button, input:not([type="password"]), textarea, select, [role="button"], [role="link"], [role="textbox"], [role="searchbox"], h1, h2';
        const nodes = document.querySelectorAll(sel);
        for (const el of nodes) {
            if (out.length >= 45) break;
            const style = window.getComputedStyle(el);
            if (!style || style.visibility === 'hidden' || style.display === 'none') continue;
            const r = el.getBoundingClientRect();
            if (!r || r.width < 6 || r.height < 6) continue;
            if (r.bottom < 0 || r.top > window.innerHeight) continue;
            const tAttr = (el.getAttribute('type') || '').toLowerCase();
            if (tAttr === 'password' || tAttr === 'hidden') continue;
            const ac = (el.getAttribute('autocomplete') || '').toLowerCase();
            if (ac.includes('password') || ac.includes('cc-')) continue;
            const tag = (el.tagName || '').toLowerCase();
            const role = (el.getAttribute('role') || '').toLowerCase();
            const label = (
                el.innerText ||
                el.getAttribute('aria-label') ||
                el.getAttribute('placeholder') ||
                el.getAttribute('title') ||
                el.getAttribute('value') ||
                ''
            ).replace(/\\s+/g, ' ').trim();
            if (!label && tag !== 'input' && tag !== 'textarea' && tag !== 'select') continue;
            let ctype = 'Button';
            if (tag === 'a' || role === 'link') ctype = 'Link';
            else if (tag === 'input' || tag === 'textarea' || role === 'textbox' || role === 'searchbox') ctype = 'Edit';
            else if (tag === 'select') ctype = 'ComboBox';
            else if (tag === 'h1' || tag === 'h2') ctype = 'Text';
            out.push({
                name: label.slice(0, 120) || ctype,
                control_type: ctype,
                bbox: [Math.round(r.left), Math.round(r.top), Math.round(r.right), Math.round(r.bottom)],
            });
        }
        return out;
    }"""

    results: List[Dict[str, Any]] = []
    resolved_url = url
    pw = None
    try:
        pw = sync_playwright().start()
        browser = pw.chromium.connect_over_cdp(target_cdp, timeout=timeout_ms)
        pages = []
        for ctx in getattr(browser, "contexts", []) or []:
            pages.extend(getattr(ctx, "pages", []) or [])
        if not pages:
            return [], resolved_url

        chosen_page = None
        url_low = str(url or "").lower().strip()
        title_low = str(window_title or "").lower().strip()
        for p in pages:
            try:
                p_url = str(getattr(p, "url", "") or "")
                p_title = str(p.title() or "")
                if url_low and url_low in p_url.lower():
                    chosen_page = p
                    break
                if title_low and p_title and p_title.lower() in title_low:
                    chosen_page = p
            except Exception:
                continue
        if chosen_page is None:
            chosen_page = pages[0]

        page_title = str(chosen_page.title() or window_title or "")
        page_url = str(getattr(chosen_page, "url", "") or url or "")
        if detect_sensitive_context(page_title, page_url, [])[0] or detect_human_checkpoint(page_title, page_url, [])[0]:
            return [], page_url

        resolved_url = page_url
        raw_items = chosen_page.evaluate(dom_script) or []
        next_id = int(start_id)
        for item in raw_items:
            if len(results) >= max_elements or not isinstance(item, dict):
                break
            name = str(item.get("name") or "").strip()
            box = item.get("bbox") or []
            if len(box) != 4 or _PASSWORD_NAME_RE.search(name):
                continue
            abs_box = [
                win_l + int(box[0]),
                win_t + chrome_top_offset + int(box[1]),
                win_l + int(box[2]),
                win_t + chrome_top_offset + int(box[3]),
            ]
            results.append({
                "id": next_id,
                "name": name[:140],
                "control_type": str(item.get("control_type") or "Control"),
                "bbox": abs_box,
                "enabled": True,
                "is_password": False,
                "source": "dom",
            })
            next_id += 1
    except Exception:
        return [], resolved_url
    finally:
        if pw is not None:
            try:
                pw.stop()
            except Exception:
                pass

    return results, resolved_url


def get_echo_window_rects(exclude_pids: Optional[set] = None) -> List[Tuple[int, int, int, int]]:
    """Return bounding rects of Echo's own visible windows so Pilot avoids scrolling/clicking over them."""
    if os.name != "nt":
        return []
    try:
        import win32gui
        import win32process
    except Exception:
        return []

    own_pids = {os.getpid()}
    if exclude_pids:
        own_pids.update(int(p) for p in exclude_pids if p)
    rects: List[Tuple[int, int, int, int]] = []

    def _cb(hwnd, _extra):
        try:
            if not win32gui.IsWindowVisible(hwnd) or win32gui.IsIconic(hwnd):
                return True
            cls_name = (win32gui.GetClassName(hwnd) or "").lower()
            _, pid = win32process.GetWindowThreadProcessId(hwnd)
            if (pid and int(pid) in own_pids) or cls_name.startswith("qt"):
                r = win32gui.GetWindowRect(hwnd)
                l, t, right, b = int(r[0]), int(r[1]), int(r[2]), int(r[3])
                if (right - l) >= 40 and (b - t) >= 40:
                    rects.append((l, t, right, b))
        except Exception:
            pass
        return True

    try:
        win32gui.EnumWindows(_cb, None)
    except Exception:
        pass
    return rects


def compute_safe_content_point(
    window_rect: Optional[Tuple[int, int, int, int]],
    echo_rects: Optional[List[Tuple[int, int, int, int]]] = None,
) -> Optional[Tuple[int, int]]:
    """Pick a safe coordinate inside the target window's main content area (~60% X, ~50% Y), avoiding Echo windows."""
    if not window_rect or len(window_rect) != 4:
        return None
    l, t, r, b = [int(v) for v in window_rect]
    w, h = r - l, b - t
    if w < 40 or h < 40:
        return ((l + r) // 2, (t + b) // 2)

    avoid = list(echo_rects or [])

    def _overlaps_echo(px: int, py: int) -> bool:
        for el, et, er, eb in avoid:
            if el <= px <= er and et <= py <= eb:
                return True
        return False

    # Prefer main content pane (~60% width skips left sidebars, ~50% height skips toolbars)
    candidates = [(0.60, 0.50)]
    for fx in (0.65, 0.45, 0.78, 0.30, 0.55):
        for fy in (0.50, 0.35, 0.70, 0.25, 0.80):
            candidates.append((fx, fy))

    for fx, fy in candidates:
        px = l + int(w * fx)
        py = t + int(h * fy)
        if not _overlaps_echo(px, py):
            return (px, py)
    return (l + int(w * 0.60), t + int(h * 0.50))


def focus_target_window(
    app_query: Optional[str] = None,
    exclude_pids: Optional[set] = None,
) -> Dict[str, Any]:
    """Locate a matching non-Echo window (or topmost non-Echo), restore & foreground it cleanly."""
    target = _find_window_by_title_or_topmost(target_title=app_query, exclude_pids=exclude_pids)
    if not target:
        return {}
    hwnd = int(target.get("hwnd") or 0)
    if os.name == "nt" and hwnd:
        try:
            import win32gui
            if win32gui.IsIconic(hwnd):
                win32gui.ShowWindow(hwnd, 9)  # SW_RESTORE
            try:
                win32gui.BringWindowToTop(hwnd)
            except Exception:
                pass
            try:
                win32gui.SetForegroundWindow(hwnd)
            except Exception:
                pass
            time.sleep(0.05)
            # Refresh rect after restore/foreground
            fresh_rect = _window_rect(hwnd)
            if fresh_rect:
                target["rect"] = fresh_rect
        except Exception:
            pass
    return target


def inspect_active_window_elements(
    exclude_pids: Optional[set] = None,
    max_elements: int = 80,
    target_title: Optional[str] = None,
    timeout_s: float = 2.5,
) -> Dict[str, Any]:
    """Return UIA accessibility elements (+ bounded WinRT OCR fallback) with hard COM worker timeout."""
    import threading

    target = _find_window_by_title_or_topmost(target_title=target_title, exclude_pids=exclude_pids)
    if not target:
        return {
            "success": False,
            "window_title": "",
            "app": "",
            "hwnd": 0,
            "pid": 0,
            "rect": None,
            "url": "",
            "elements": [],
            "used_ocr": False,
        }

    hwnd = int(target.get("hwnd") or 0)
    win_title = str(target.get("title") or "")
    app_name = str(target.get("app") or "")
    win_rect = target.get("rect")
    elements: List[Dict[str, Any]] = []
    detected_url = ""
    started = time.monotonic()

    def _run_uia_walk():
        nonlocal detected_url
        with _uia_com_scope() as auto:
            if auto is None or not hwnd:
                return
            try:
                root_ctrl = auto.ControlFromHandle(hwnd)
                if root_ctrl is None:
                    return
                queue = deque([(root_ctrl, 0)])
                visited = 0
                while queue and len(elements) < max_elements and visited < 500:
                    if time.monotonic() - started > min(1.5, float(timeout_s)):
                        break
                    ctrl, depth = queue.popleft()
                    visited += 1
                    try:
                        ctype = str(getattr(ctrl, "ControlTypeName", "") or "").replace("Control", "")
                        name = str(getattr(ctrl, "Name", "") or "").strip()
                        is_enabled = bool(getattr(ctrl, "IsEnabled", True))
                        is_pwd = bool(getattr(ctrl, "IsPassword", False))
                        rect = getattr(ctrl, "BoundingRectangle", None)
                        bbox = None
                        if rect is not None:
                            l = int(getattr(rect, "left", 0))
                            t = int(getattr(rect, "top", 0))
                            r = int(getattr(rect, "right", 0))
                            b = int(getattr(rect, "bottom", 0))
                            if (r - l) > 1 and (b - t) > 1:
                                bbox = [l, t, r, b]

                        if not detected_url and ctype == "Edit" and _BROWSER_ADDRESS_NAMES.search(name):
                            try:
                                vp = ctrl.GetValuePattern()
                                if vp and vp.Value:
                                    detected_url = str(vp.Value).strip()[:300]
                            except Exception:
                                pass

                        if (
                            bbox is not None
                            and depth > 0
                            and (name or is_pwd or ctype in {"Edit", "Document", "ComboBox"})
                            and (ctype in _INTERACTIVE_UIA_TYPES or is_pwd)
                        ):
                            elements.append({
                                "id": len(elements) + 1,
                                "name": (name or ctype)[:140],
                                "control_type": ctype or "Control",
                                "bbox": bbox,
                                "enabled": is_enabled,
                                "is_password": is_pwd or bool(_PASSWORD_NAME_RE.search(name)),
                                "source": "uia",
                            })

                        if depth < 10:
                            child = ctrl.GetFirstChildControl()
                            child_count = 0
                            while child is not None and child_count < 45:
                                queue.append((child, depth + 1))
                                child = child.GetNextSiblingControl()
                                child_count += 1
                    except Exception:
                        continue
            except Exception:
                pass

    # Run UIA in a short bounded thread so a wedged COM tree never hangs Pilot
    worker = threading.Thread(target=_run_uia_walk, name="EchoPilotUIA", daemon=True)
    worker.start()
    worker.join(timeout=max(0.5, float(timeout_s)))

    # Hard privacy & checkpoint gates run BEFORE any browser DOM assist or OCR fallback
    blocked, _ = detect_sensitive_context(win_title, detected_url, elements)
    ckpt_hit, _ = (False, "") if blocked else detect_human_checkpoint(win_title, detected_url, elements)

    used_dom = False
    used_ocr = False
    if not blocked and not ckpt_hit and is_browser_app_name(app_name) and len(elements) < 6:
        dom_items, dom_url = extract_browser_dom_elements(
            window_title=win_title,
            url=detected_url,
            win_rect=win_rect,
            start_id=len(elements) + 1,
            max_elements=max(0, max_elements - len(elements)),
            timeout_s=min(2.5, float(timeout_s)),
        )
        if dom_url and not detected_url:
            detected_url = dom_url
        if dom_items:
            used_dom = True
            elements.extend(dom_items[: max(0, max_elements - len(elements))])

    if not blocked and not ckpt_hit and ((not used_dom and len(elements) < 4) or len(elements) == 0) and hwnd:
        ocr_items = extract_window_ocr_elements(
            hwnd,
            rect=win_rect,
            start_id=len(elements) + 1,
            timeout=3.0,
        )
        if ocr_items:
            used_ocr = True
            elements.extend(ocr_items[: max(0, max_elements - len(elements))])

    return {
        "success": True,
        "window_title": win_title,
        "app": app_name,
        "hwnd": hwnd,
        "pid": int(target.get("pid") or 0),
        "rect": win_rect,
        "url": detected_url,
        "elements": elements[:max_elements],
        "used_ocr": used_ocr,
        "used_dom": used_dom,
    }
