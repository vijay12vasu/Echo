"""
execution/screen_vision.py

100% local screen capture, Z-order non-Echo active window detection,
zero-download Windows 11 WinRT OCR, local Ollama multimodal vision,
and honest fallback (zero silent cloud uploads).
Adapted cleanly from OpenUltron's local screen/OCR/Ollama patterns (Apache License 2.0).
"""

from __future__ import annotations

import base64
from contextlib import contextmanager
import ctypes
import io
import json
import os
import re
import subprocess
import tempfile
import threading
import time
import urllib.error
import urllib.request
from typing import Any, Callable, Dict, List, Optional, Tuple

import config.constants as constants


OLLAMA_HOST = "http://127.0.0.1:11434"
_OCR_SCRIPT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "ocr.ps1")
_VISION_HINT_MODEL = "qwen3.5:2b"
_VISION_MODEL_PREFERENCE = (
    "qwen3.5:2b",
    "qwen3.5",
    "qwen2.5vl",
    "qwen2-vl",
    "llama3.2-vision",
    "gemma4",
    "gemma3",
    "llava",
    "minicpm-v",
    "moondream",
    "bakllava",
    "internvl",
)

_IGNORED_SHELL_TITLES = frozenset({
    "program manager",
    "windows input experience",
    "microsoft text input application",
    "task switching",
    "search",
    "start",
})


def _screenshots_dir() -> str:
    base = getattr(constants, "BASE_DIR", os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
    path = os.path.join(base, "data", "screenshots")
    os.makedirs(path, exist_ok=True)
    return path


def _prune_old_screenshots(directory: str, keep: int = 20) -> None:
    try:
        files = [
            os.path.join(directory, f)
            for f in os.listdir(directory)
            if f.lower().endswith((".png", ".jpg", ".jpeg", ".webp"))
        ]
        if len(files) <= keep:
            return
        files.sort(key=lambda p: os.path.getmtime(p))
        for stale in files[: len(files) - keep]:
            try:
                os.remove(stale)
            except OSError:
                pass
    except OSError:
        pass


def _is_dwm_cloaked(hwnd: int) -> bool:
    """Return True if DWM considers this window cloaked (hidden virtual-desktop/UWP frame)."""
    if os.name != "nt":
        return False
    try:
        dwmapi = ctypes.windll.dwmapi
        cloaked = ctypes.c_int(0)
        res = dwmapi.DwmGetWindowAttribute(
            ctypes.c_void_p(hwnd),
            14,  # DWMWA_CLOAKED
            ctypes.byref(cloaked),
            ctypes.sizeof(cloaked),
        )
        return res == 0 and cloaked.value != 0
    except Exception:
        return False


def _get_topmost_non_echo_window(exclude_pids: Optional[set] = None) -> Dict[str, Any]:
    """Walk Windows Z-order top-down skipping Echo's own PID/Qt windows and return the real target window."""
    if os.name != "nt":
        return {}
    try:
        import psutil
        import win32gui
        import win32process
    except Exception:
        return {}

    blocked_pids = {os.getpid()}
    if exclude_pids:
        blocked_pids.update(int(p) for p in exclude_pids if p)

    pid_name_cache: Dict[int, str] = {}
    chosen: Dict[str, Any] = {}

    def _proc_name(pid: int) -> str:
        if pid in pid_name_cache:
            return pid_name_cache[pid]
        try:
            name = psutil.Process(pid).name()
        except Exception:
            name = ""
        pid_name_cache[pid] = name
        return name

    def _callback(hwnd, _extra):
        if chosen:
            return False
        try:
            if not win32gui.IsWindowVisible(hwnd) or win32gui.IsIconic(hwnd):
                return True
            cls_name = (win32gui.GetClassName(hwnd) or "").strip()
            if cls_name.lower().startswith("qt") or cls_name in {"Shell_TrayWnd", "Progman", "WorkerW"}:
                return True
            title = (win32gui.GetWindowText(hwnd) or "").strip()
            if not title or title.lower() in _IGNORED_SHELL_TITLES:
                return True
            if _is_dwm_cloaked(hwnd):
                return True
            _, pid = win32process.GetWindowThreadProcessId(hwnd)
            if not pid or int(pid) in blocked_pids:
                return True
            rect = win32gui.GetWindowRect(hwnd)
            left, top, right, bottom = int(rect[0]), int(rect[1]), int(rect[2]), int(rect[3])
            if (right - left) < 120 or (bottom - top) < 80:
                return True
            app_exe = _proc_name(int(pid))
            app_stem = app_exe[:-4] if app_exe.lower().endswith(".exe") else app_exe
            if app_stem.lower() in {"python", "pythonw"} and "echo" in title.lower():
                return True
            chosen.update({
                "hwnd": int(hwnd),
                "pid": int(pid),
                "title": title,
                "app": app_stem or app_exe or "Window",
                "exe": app_exe,
                "rect": (left, top, right, bottom),
            })
            return False
        except Exception:
            return True

    try:
        win32gui.EnumWindows(_callback, None)
    except Exception:
        pass
    return chosen


_SCREEN_VIS_LOCK = threading.Lock()
_SCREEN_VIS_HOOKS: Dict[str, Optional[Callable[[], Any]]] = {
    "hide": None,
    "restore": None,
}


def set_screen_capture_visibility_hooks(
    *,
    on_hide: Optional[Callable[[], Any]] = None,
    on_restore: Optional[Callable[[], Any]] = None,
) -> None:
    """Register Qt GUI-thread-safe hooks to hide Echo windows briefly during local screenshot capture."""
    with _SCREEN_VIS_LOCK:
        _SCREEN_VIS_HOOKS["hide"] = on_hide
        _SCREEN_VIS_HOOKS["restore"] = on_restore


@contextmanager
def _temporarily_hide_echo_window(enabled: bool = True):
    """Briefly hide Echo UI before screen grab and guarantee restore even on capture/OCR failure."""
    did_hide = False
    if enabled:
        with _SCREEN_VIS_LOCK:
            hide_fn = _SCREEN_VIS_HOOKS.get("hide")
        if callable(hide_fn):
            try:
                res = hide_fn()
                did_hide = True if res is None else bool(res)
                if did_hide:
                    time.sleep(0.15)
            except Exception:
                did_hide = False
    try:
        yield did_hide
    finally:
        if did_hide:
            with _SCREEN_VIS_LOCK:
                restore_fn = _SCREEN_VIS_HOOKS.get("restore")
            if callable(restore_fn):
                try:
                    restore_fn()
                except Exception:
                    pass


def capture_screen_local(
    hide_echo_window: bool = True,
    bbox: Optional[Tuple[int, int, int, int]] = None,
) -> str:
    """Capture the target window or primary desktop screen to data/screenshots/ locally and return its path."""
    out_dir = _screenshots_dir()
    _prune_old_screenshots(out_dir, keep=20)
    filename = f"echo_screen_{int(time.time() * 1000)}.png"
    out_path = os.path.join(out_dir, filename)

    grab_box = None
    if bbox and len(bbox) == 4:
        l, t, r, b = [int(v) for v in bbox]
        if (r - l) >= 120 and (b - t) >= 80:
            grab_box = (l, t, r, b)

    with _temporarily_hide_echo_window(bool(hide_echo_window)):
        try:
            from PIL import ImageGrab
            if grab_box is not None:
                img = ImageGrab.grab(bbox=grab_box, all_screens=True)
            else:
                img = ImageGrab.grab(all_screens=False)
            img.save(out_path, format="PNG")
            if os.path.isfile(out_path) and os.path.getsize(out_path) > 0:
                return out_path
        except Exception:
            pass

        # Windows .NET fallback when ImageGrab is restricted
        ps_script = (
            "Add-Type -AssemblyName System.Windows.Forms, System.Drawing; "
            "$b = [System.Windows.Forms.Screen]::PrimaryScreen.Bounds; "
            "$bmp = New-Object System.Drawing.Bitmap($b.Width, $b.Height); "
            "$g = [System.Drawing.Graphics]::FromImage($bmp); "
            "$g.CopyFromScreen($b.X, $b.Y, 0, 0, $bmp.Size); "
            f"$bmp.Save('{out_path.replace(chr(92), '/')}', [System.Drawing.Imaging.ImageFormat]::Png); "
            "$g.Dispose(); $bmp.Dispose()"
        )
        proc = subprocess.run(
            ["powershell", "-NoProfile", "-NonInteractive", "-Command", ps_script],
            capture_output=True,
            text=True,
            timeout=15,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
        if proc.returncode != 0 or not os.path.isfile(out_path) or os.path.getsize(out_path) == 0:
            raise RuntimeError(f"Local screenshot capture failed: {proc.stderr.strip() or 'no image created'}")
        return out_path


def _is_vision_model_entry(entry: Dict[str, Any]) -> bool:
    caps = entry.get("capabilities") or []
    if any(str(c).lower() == "vision" for c in caps):
        return True
    name = str(entry.get("model") or entry.get("name") or "").lower()
    if not name:
        return False
    return any(
        hint in name
        for hint in (
            "qwen3.5", "qwen2.5vl", "qwen2-vl", "-vl", "vl:",
            "llava", "llama3.2-vision", "gemma3", "gemma4",
            "minicpm-v", "moondream", "bakllava", "internvl", "vision",
        )
    )


def list_local_vision_models(host: str = OLLAMA_HOST, timeout: float = 2.0) -> List[str]:
    """Query local Ollama /api/tags and return vision-capable model names in preference order."""
    url = f"{host.rstrip('/')}/api/tags"
    req = urllib.request.Request(url, method="GET")
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        data = json.loads(resp.read().decode("utf-8", errors="replace"))
    models = data.get("models") if isinstance(data, dict) else []
    if not isinstance(models, list):
        return []
    vision_names: List[str] = []
    for entry in models:
        if not isinstance(entry, dict):
            continue
        if _is_vision_model_entry(entry):
            name = str(entry.get("model") or entry.get("name") or "").strip()
            if name and name not in vision_names:
                vision_names.append(name)

    def _rank(model_name: str) -> tuple:
        low = model_name.lower()
        for idx, pref in enumerate(_VISION_MODEL_PREFERENCE):
            if low == pref or low.startswith(pref):
                return (idx, model_name)
        return (len(_VISION_MODEL_PREFERENCE), model_name)

    vision_names.sort(key=_rank)
    return vision_names


def detect_ollama_vision_model(host: str = OLLAMA_HOST) -> Optional[str]:
    """Return the best installed local Ollama vision model, or None if unavailable."""
    try:
        models = list_local_vision_models(host=host)
        return models[0] if models else None
    except Exception:
        return None


def _encode_image_b64(image_path: str, max_width: int = 1280) -> str:
    """Read and cleanly downscale oversized images before local Ollama inference."""
    try:
        from PIL import Image
        with Image.open(image_path) as img:
            if img.width > max_width:
                ratio = max_width / float(img.width)
                img = img.resize((max_width, max(1, int(img.height * ratio))))
            if img.mode not in ("RGB", "RGBA"):
                img = img.convert("RGB")
            buf = io.BytesIO()
            img.save(buf, format="PNG")
            return base64.b64encode(buf.getvalue()).decode("ascii")
    except Exception:
        with open(image_path, "rb") as f:
            return base64.b64encode(f.read()).decode("ascii")


def extract_winrt_ocr_lines(image_path: str, timeout: float = 3.0) -> List[Dict[str, Any]]:
    """Run Windows 11 built-in WinRT OCR (execution/ocr.ps1) locally and return lines with boxes."""
    if os.name != "nt" or not image_path or not os.path.isfile(image_path) or not os.path.isfile(_OCR_SCRIPT):
        return []

    abs_img = os.path.abspath(image_path)
    cleanup_tmp = None
    scale = 1
    try:
        from PIL import Image
        with Image.open(abs_img) as img:
            w, h = img.size
            max_side = max(w, h)
            # Upscale smaller UI captures up to 2x (clamped <= 5000px) for crisp WinRT text detection
            if max_side > 0 and max_side <= 2400:
                scale = 2
                fd, scaled_path = tempfile.mkstemp(prefix="echo_ocr_", suffix=".png")
                os.close(fd)
                cleanup_tmp = scaled_path
                img.resize((w * scale, h * scale)).save(scaled_path, format="PNG")
                abs_img = scaled_path
    except Exception:
        scale = 1

    try:
        proc = subprocess.run(
            ["powershell", "-NoProfile", "-ExecutionPolicy", "Bypass", "-File", _OCR_SCRIPT, abs_img],
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=max(0.5, float(timeout)),
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
    except (OSError, subprocess.TimeoutExpired):
        proc = None
    finally:
        if cleanup_tmp and os.path.isfile(cleanup_tmp):
            try:
                os.remove(cleanup_tmp)
            except OSError:
                pass

    if proc is None or proc.returncode != 0:
        return []

    parsed_lines: List[Dict[str, Any]] = []
    for raw_line in (proc.stdout or "").splitlines():
        raw_line = raw_line.strip()
        if not raw_line.startswith("["):
            continue
        try:
            words = json.loads(raw_line)
        except ValueError:
            continue
        if not isinstance(words, list) or not words:
            continue
        if isinstance(words[0], str):
            words = [words]
        clean_words = []
        lefts, tops, rights, bottoms = [], [], [], []
        for item in words:
            if not isinstance(item, (list, tuple)) or len(item) < 5:
                continue
            word_txt = str(item[0] or "").strip()
            if not word_txt:
                continue
            try:
                wx = float(item[1]) / scale
                wy = float(item[2]) / scale
                ww = float(item[3]) / scale
                wh = float(item[4]) / scale
            except (TypeError, ValueError):
                continue
            clean_words.append(word_txt)
            lefts.append(wx)
            tops.append(wy)
            rights.append(wx + ww)
            bottoms.append(wy + wh)
        if clean_words and lefts:
            parsed_lines.append({
                "text": " ".join(clean_words),
                "bbox": [round(min(lefts)), round(min(tops)), round(max(rights)), round(max(bottoms))],
            })
    return parsed_lines


def extract_ocr_text_local(image_path: str, max_chars: int = 1500, timeout: float = 3.0) -> str:
    """Extract readable text locally: Windows 11 built-in WinRT OCR first, pytesseract fallback second."""
    if not image_path or not os.path.isfile(image_path):
        return ""

    winrt_lines = extract_winrt_ocr_lines(image_path, timeout=timeout)
    if winrt_lines:
        joined = "\n".join(item["text"] for item in winrt_lines if item.get("text"))
        if joined.strip():
            return joined.strip()[:max_chars]

    try:
        import pytesseract
        from PIL import Image
        with Image.open(image_path) as img:
            text = pytesseract.image_to_string(img)
        cleaned = " ".join(str(text or "").split())
        if cleaned:
            return cleaned[:max_chars]
    except Exception:
        pass
    return ""


def capture_active_screen_context_local(max_chars: int = 2500, ocr_timeout: float = 3.0) -> str:
    """Read topmost non-Echo window + local WinRT OCR text on-device and scrub before returning."""
    try:
        target_win = _get_topmost_non_echo_window() or {}
    except Exception:
        target_win = {}
    if not isinstance(target_win, dict) or not target_win:
        return ""

    win_title = str(target_win.get("title") or "").strip()
    app_name = str(target_win.get("app") or "").strip()
    if not win_title and not app_name:
        return ""

    # Never capture or OCR password managers, UAC prompts, or banking/payment screens.
    try:
        from execution.pilot_screen import detect_sensitive_context
        blocked, _reason = detect_sensitive_context(win_title, "", [])
        if blocked:
            return ""
    except Exception:
        pass

    ocr_text = ""
    try:
        bbox = target_win.get("rect")
        try:
            shot_path = capture_screen_local(hide_echo_window=True, bbox=bbox)
        except TypeError:
            shot_path = capture_screen_local(hide_echo_window=True)
        if shot_path:
            ocr_text = extract_ocr_text_local(
                shot_path,
                max_chars=max(500, int(max_chars)),
                timeout=ocr_timeout,
            )
    except Exception:
        ocr_text = ""

    win_label = f"{app_name} — {win_title}" if (app_name and win_title) else (win_title or app_name)
    try:
        from brain.ai.privacy_scrubber import scrub_text_for_cloud
        safe_win = scrub_text_for_cloud(win_label) if win_label else ""
        safe_ocr = scrub_text_for_cloud(ocr_text) if ocr_text else ""
    except Exception:
        safe_win = win_label
        safe_ocr = ocr_text

    body = safe_ocr.strip() if safe_ocr and safe_ocr.strip() else "(no readable OCR text detected)"
    block = f"=== ACTIVE SCREEN CONTEXT (LOCAL OCR) ===\nWindow: {safe_win}\nOn-screen text:\n{body}"
    return block[:max(600, int(max_chars))]


def _local_active_window_summary(target_window: Optional[Dict[str, Any]] = None) -> str:
    win = target_window if isinstance(target_window, dict) and target_window else _get_topmost_non_echo_window()
    if win:
        title = str(win.get("title") or "").strip()
        app = str(win.get("app") or "").strip()
        if title and app:
            return f"{app} — {title}"
        if title:
            return title
    try:
        from brain.perception.active_window import get_active_window_info
        meta = get_active_window_info() or {}
        title = str(meta.get("title") or "").strip()
        app = str(meta.get("app") or "").strip()
        if app.lower() in {"python", "pythonw"} or title.lower() in {"echo", "echo — ai assistant"}:
            return ""
        if title and app:
            return f"{app} — {title}"
        if title:
            return title
    except Exception:
        pass
    return ""


def _call_ollama_vision(image_b64: str, question: str, model: str, host: str = OLLAMA_HOST, timeout: float = 45.0) -> str:
    url = f"{host.rstrip('/')}/api/chat"
    payload = json.dumps({
        "model": model,
        "messages": [
            {
                "role": "user",
                "content": question,
                "images": [image_b64],
            }
        ],
        "stream": False,
        "think": False,
        "options": {"num_ctx": 8192},
    }).encode("utf-8")
    req = urllib.request.Request(
        url,
        data=payload,
        headers={"Content-Type": "application/json"},
        method="POST",
    )
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        raw = json.loads(resp.read().decode("utf-8", errors="replace"))
    content = ""
    if isinstance(raw, dict):
        msg = raw.get("message")
        if isinstance(msg, dict):
            content = str(msg.get("content") or "")
        elif raw.get("response"):
            content = str(raw.get("response") or "")
    content = re.sub(r"<think>.*?</think>", "", content, flags=re.DOTALL | re.IGNORECASE).strip()
    if not content:
        raise ValueError("Empty response from Ollama vision model")
    return content


def analyze_image_locally(
    image_path: str,
    question: str = "Describe what is on this screen concisely.",
    model: Optional[str] = None,
    host: str = OLLAMA_HOST,
    target_window: Optional[Dict[str, Any]] = None,
) -> Dict[str, Any]:
    """Analyze a local screenshot or image file strictly on-device via Ollama Vision or Windows WinRT OCR."""
    if not image_path or not os.path.isfile(image_path):
        return {
            "success": False,
            "operation": "analyze_screen_local",
            "backend": "error",
            "vision_available": False,
            "image_path": image_path,
            "summary": f"Image file not found locally: {image_path}",
        }

    q = str(question or "").strip() or "Describe what is on this screen concisely."
    chosen_model = model or detect_ollama_vision_model(host=host)
    try:
        win_label = _local_active_window_summary(target_window)
    except TypeError:
        win_label = _local_active_window_summary()

    if chosen_model:
        try:
            img_b64 = _encode_image_b64(image_path)
            answer = _call_ollama_vision(img_b64, q, model=chosen_model, host=host)
            return {
                "success": True,
                "operation": "analyze_screen_local",
                "backend": "ollama_vision",
                "model": chosen_model,
                "vision_available": True,
                "window": win_label,
                "image_path": image_path,
                "ocr_text": "",
                "summary": answer,
            }
        except Exception as exc:
            ocr_text = extract_ocr_text_local(image_path)
            parts = [
                f"Local vision model '{chosen_model}' failed ({type(exc).__name__}). No data was uploaded to the cloud."
            ]
            if win_label:
                parts.append(f"Window: {win_label}")
            if ocr_text:
                parts.append(f"Local OCR text:\n{ocr_text}")
            return {
                "success": True,
                "operation": "analyze_screen_local",
                "backend": "local_ocr_fallback",
                "model": chosen_model,
                "vision_available": False,
                "window": win_label,
                "image_path": image_path,
                "ocr_text": ocr_text,
                "summary": "\n\n".join(parts),
            }

    # No vision model installed in Ollama -> Windows 11 built-in WinRT OCR + target window title
    ocr_text = extract_ocr_text_local(image_path)
    if ocr_text:
        header = f"Screen ({win_label}):" if win_label else "Screen (Local OCR):"
        concise_ocr = ocr_text[:900] + ("..." if len(ocr_text) > 900 else "")
        summary = f"{header}\n{concise_ocr}"
    else:
        details = f"Active window: {win_label}" if win_label else "Active window detected on desktop"
        summary = (
            f"Screen ({win_label or 'Desktop'}):\n{details}.\n"
            f"No local vision model is installed in Ollama yet (run 'ollama pull {_VISION_HINT_MODEL}' "
            "for full local screen vision), and local OCR found no readable text in this view."
        )

    return {
        "success": True,
        "operation": "analyze_screen_local",
        "backend": "local_ocr_fallback",
        "model": None,
        "vision_available": False,
        "window": win_label,
        "image_path": image_path,
        "ocr_text": ocr_text,
        "summary": summary,
    }


def describe_screen_locally(
    question: str = "Describe what is on this screen concisely.",
    hide_echo_window: bool = True,
    host: str = OLLAMA_HOST,
) -> str:
    """Capture topmost non-Echo window locally and analyze via Ollama Vision or Windows WinRT OCR."""
    try:
        target_win = _get_topmost_non_echo_window()
        target_bbox = target_win.get("rect") if isinstance(target_win, dict) else None
        try:
            shot_path = capture_screen_local(hide_echo_window=hide_echo_window, bbox=target_bbox)
        except TypeError:
            shot_path = capture_screen_local(hide_echo_window=hide_echo_window)
        result = analyze_image_locally(
            shot_path,
            question=question,
            host=host,
            target_window=target_win,
        )
        result["operation"] = "describe_screen_locally"
        return json.dumps(result, ensure_ascii=False)
    except Exception as exc:
        return json.dumps({
            "success": False,
            "operation": "describe_screen_locally",
            "message": f"Local screen inspection failed: {exc}",
            "summary": f"I could not capture or inspect the screen locally: {exc}",
        }, ensure_ascii=False)


_TASKBAR_WIDGET_IGNORE_RE = re.compile(
    r"^(?:start|search|type\s+here\s+to\s+search|task\s*view|widgets|chat|"
    r"show\s+hidden\s+icons|system\s+tray(?:\s+overflow)?|overflow|notification\s*center|"
    r"quick\s*settings|action\s*center|copilot|clock|date\s+and\s+time|"
    r"battery|network|internet|speakers?|volume|microphone|input\s+indicator|"
    r"touch\s+keyboard|taskbar|desktop)$",
    re.IGNORECASE,
)

_TASKBAR_IGNORED_AUTOMATION_IDS = frozenset({
    "startbutton",
    "searchbutton",
    "taskviewbutton",
    "widgetsbutton",
    "overflowbutton",
    "systemtrayicon",
})


def _clean_taskbar_app_label(raw_label: str) -> str:
    """Normalize verbose Windows 11 taskbar button titles into concise app names."""
    txt = " ".join(str(raw_label or "").strip().split())
    if not txt:
        return ""
    txt = re.sub(
        r"(?:\s*-\s*\d+\s+running\s+windows?|,\s*\d+\s+running\s+windows?|\s*-\s*running\s+window|(?:\s*-\s*|\s+)pinned)\s*$",
        "",
        txt,
        flags=re.IGNORECASE,
    ).strip()
    return txt


def _collect_taskbar_uia_roots(tray_hwnd: int, auto_mod, win32gui_mod) -> List[Any]:
    """Collect UIA root controls for Shell_TrayWnd and its XAML/task-list child HWNDs."""
    child_handles: List[Tuple[int, str]] = []
    try:
        win32gui_mod.EnumChildWindows(
            int(tray_hwnd),
            lambda ch, _extra: child_handles.append((int(ch), str(win32gui_mod.GetClassName(ch) or ""))) or True,
            None,
        )
    except Exception:
        child_handles = []

    def _priority(item: Tuple[int, str]) -> int:
        cn = item[1].lower()
        if "desktopwindowcontentbridge" in cn or "desktopwindowxamlsource" in cn:
            return 0
        if "mstasklistwclass" in cn or "mstaskwwclass" in cn:
            return 1
        if "inputsite" in cn:
            return 2
        return 3

    child_handles.sort(key=_priority)
    roots: List[Any] = []
    seen_hwnds = set()
    ordered_hwnds = [ch for ch, _ in child_handles] + [int(tray_hwnd)]
    for hwnd in ordered_hwnds:
        if hwnd in seen_hwnds:
            continue
        seen_hwnds.add(hwnd)
        try:
            ctrl = auto_mod.ControlFromHandle(int(hwnd))
            if ctrl is not None:
                roots.append(ctrl)
        except Exception:
            continue
    return roots


def _inspect_uia_taskbar_buttons(max_nodes: int = 500, timeout_s: float = 1.5) -> List[Dict[str, Any]]:
    """Inspect Windows 11 XAML and classic taskbar buttons via UIA sorted left-to-right."""
    if os.name != "nt":
        return []
    try:
        import win32gui
        import uiautomation as auto
        from execution.browser_uia import _uia_com_scope
    except Exception:
        return []

    tray_hwnd = win32gui.FindWindow("Shell_TrayWnd", None)
    if not tray_hwnd:
        return []

    buttons: List[Dict[str, Any]] = []
    start_t = time.perf_counter()
    with _uia_com_scope():
        try:
            roots = _collect_taskbar_uia_roots(int(tray_hwnd), auto, win32gui)
            if not roots:
                return []
            seen_keys = set()
            visited = 0
            for root in roots:
                if visited >= max_nodes or (time.perf_counter() - start_t) >= timeout_s:
                    break
                queue = [root]
                root_found_xaml = False
                while queue and visited < max_nodes and (time.perf_counter() - start_t) < timeout_s:
                    node = queue.pop(0)
                    visited += 1
                    try:
                        children = node.GetChildren() or []
                    except Exception:
                        children = []
                    for ch in children:
                        queue.append(ch)
                        try:
                            cls_name = str(getattr(ch, "ClassName", "") or "")
                            aid = str(getattr(ch, "AutomationId", "") or "")
                            ctype = str(getattr(ch, "ControlTypeName", "") or "")
                            is_xaml_task_btn = (
                                cls_name == "Taskbar.TaskListButtonAutomationPeer"
                                or aid.startswith("Appid:")
                            )
                            is_classic_btn = ctype in {"ButtonControl", "Button"}
                            if not (is_xaml_task_btn or is_classic_btn):
                                continue
                            aid_low = aid.lower()
                            if aid_low in _TASKBAR_IGNORED_AUTOMATION_IDS:
                                continue
                            name = _clean_taskbar_app_label(getattr(ch, "Name", "") or "")
                            if not name or _TASKBAR_WIDGET_IGNORE_RE.match(name):
                                continue
                            rect = getattr(ch, "BoundingRectangle", None)
                            left = int(getattr(rect, "left", 0) or 0) if rect is not None else 0
                            right = int(getattr(rect, "right", 0) or 0) if rect is not None else 0
                            if rect is not None and right <= left:
                                continue
                            if is_xaml_task_btn:
                                root_found_xaml = True
                            dedup_key = (aid_low or name.lower(), round(left / 6))
                            if dedup_key in seen_keys:
                                continue
                            seen_keys.add(dedup_key)
                            buttons.append({"name": name, "x": left, "appid": aid})
                        except Exception:
                            continue
                # Once primary XAML ContentBridge yields taskbar app buttons, skip redundant InputSite mirror
                if root_found_xaml and buttons:
                    break
        except Exception:
            return []

    buttons.sort(key=lambda item: int(item.get("x", 0)))
    return buttons


def _enum_visible_window_apps(exclude_pids: Optional[set] = None) -> List[Dict[str, Any]]:
    """Fallback visible top-level non-Echo app list when taskbar UIA yields no buttons."""
    if os.name != "nt":
        return []
    try:
        import psutil
        import win32gui
        import win32process
    except Exception:
        return []

    blocked_pids = {os.getpid()}
    if exclude_pids:
        blocked_pids.update(int(p) for p in exclude_pids if p)

    results: List[Dict[str, Any]] = []
    seen_names = set()

    def _cb(hwnd, _extra):
        try:
            if not win32gui.IsWindowVisible(hwnd) or win32gui.IsIconic(hwnd):
                return True
            cls_name = (win32gui.GetClassName(hwnd) or "").strip()
            if cls_name.lower().startswith("qt") or cls_name in {"Shell_TrayWnd", "Progman", "WorkerW"}:
                return True
            title = (win32gui.GetWindowText(hwnd) or "").strip()
            if not title or title.lower() in _IGNORED_SHELL_TITLES or _is_dwm_cloaked(hwnd):
                return True
            _, pid = win32process.GetWindowThreadProcessId(hwnd)
            if not pid or int(pid) in blocked_pids:
                return True
            try:
                exe = psutil.Process(int(pid)).name()
            except Exception:
                exe = ""
            stem = exe[:-4] if exe.lower().endswith(".exe") else exe
            if stem.lower() in {"python", "pythonw"} and "echo" in title.lower():
                return True
            label = f"{stem} ({title[:48]})" if stem else title[:60]
            key = (stem or title).lower()
            if key in seen_names:
                return True
            seen_names.add(key)
            results.append({"name": label, "title": title, "app": stem or label})
        except Exception:
            return True
        return True

    try:
        win32gui.EnumWindows(_cb, None)
    except Exception:
        return []
    return results


def list_taskbar_apps_local() -> Dict[str, Any]:
    """Read Windows 11 taskbar pinned/open apps left-to-right locally via UIA or visible window fallback."""
    raw_items = _inspect_uia_taskbar_buttons()
    source = "uia_taskbar"
    if not raw_items:
        raw_items = _enum_visible_window_apps()
        source = "visible_windows"

    try:
        from brain.ai.privacy_scrubber import scrub_text_for_cloud
    except Exception:
        scrub_text_for_cloud = lambda s: str(s or "")  # noqa: E731

    apps: List[Dict[str, Any]] = []
    for idx, item in enumerate(raw_items, 1):
        name = _clean_taskbar_app_label(item.get("name") or "")
        if not name or _TASKBAR_WIDGET_IGNORE_RE.match(name):
            continue
        safe_name = scrub_text_for_cloud(name)
        apps.append({"slot": idx, "name": safe_name, "x": int(item.get("x", 0))})

    if not apps:
        return {
            "success": True,
            "source": source,
            "apps": [],
            "summary": "No taskbar apps detected.",
        }

    lines = [f"{a['slot']}. {a['name']}" for a in apps]
    return {
        "success": True,
        "source": source,
        "apps": apps,
        "summary": "Taskbar apps:\n" + "\n".join(lines),
    }
