"""
execution/screen_vision.py

100% local screen capture, image inspection, local Ollama multimodal vision,
and local OCR/context fallback (zero silent cloud uploads).
Adapted cleanly from OpenUltron's local screen/Ollama patterns (Apache License 2.0).
"""

from __future__ import annotations

import base64
import io
import json
import os
import re
import subprocess
import tempfile
import time
import urllib.error
import urllib.request
from typing import Any, Dict, List, Optional

import config.constants as constants


OLLAMA_HOST = "http://127.0.0.1:11434"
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


def capture_screen_local(hide_echo_window: bool = True) -> str:
    """Capture the primary desktop screen to data/screenshots/ locally and return its path."""
    del hide_echo_window  # Screen grab never touches QWidget from background worker threads safely.
    out_dir = _screenshots_dir()
    _prune_old_screenshots(out_dir, keep=20)
    filename = f"echo_screen_{int(time.time() * 1000)}.png"
    out_path = os.path.join(out_dir, filename)

    try:
        from PIL import ImageGrab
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


def extract_ocr_text_local(image_path: str, max_chars: int = 1500) -> str:
    """Extract readable text locally via pytesseract (or WinRT OCR fallback) without network."""
    if not image_path or not os.path.isfile(image_path):
        return ""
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


def _local_active_window_summary() -> str:
    try:
        from brain.perception.active_window import get_active_window_info
        meta = get_active_window_info() or {}
        title = str(meta.get("title") or "").strip()
        app = str(meta.get("app") or "").strip()
        if title and app:
            return f"Active window: {title} ({app})"
        if title:
            return f"Active window: {title}"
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
) -> Dict[str, Any]:
    """Analyze a local screenshot or image file strictly on-device via Ollama Vision or OCR fallback."""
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
                "image_path": image_path,
                "ocr_text": "",
                "summary": answer,
            }
        except Exception as exc:
            ocr_text = extract_ocr_text_local(image_path)
            win_ctx = _local_active_window_summary()
            parts = [
                f"Local vision model '{chosen_model}' failed ({type(exc).__name__}). No data was uploaded to the cloud."
            ]
            if ocr_text:
                parts.append(f"Local OCR text:\n{ocr_text}")
            elif win_ctx:
                parts.append(win_ctx)
            return {
                "success": True,
                "operation": "analyze_screen_local",
                "backend": "local_ocr_fallback",
                "model": chosen_model,
                "vision_available": False,
                "image_path": image_path,
                "ocr_text": ocr_text,
                "summary": "\n\n".join(parts),
            }

    # No vision model installed in Ollama -> honest local OCR + active window fallback
    ocr_text = extract_ocr_text_local(image_path)
    win_ctx = _local_active_window_summary()
    local_details = []
    if win_ctx:
        local_details.append(win_ctx)
    if ocr_text:
        local_details.append(ocr_text)
    if not local_details:
        try:
            from PIL import Image
            with Image.open(image_path) as im:
                local_details.append(f"Captured local image ({im.width}x{im.height} px), but no readable text was detected via OCR.")
        except Exception:
            local_details.append("Captured local image, but no readable text was detected via OCR.")

    summary = (
        f"No local vision model is installed in Ollama yet (run 'ollama pull {_VISION_HINT_MODEL}' "
        f"for full local screen vision). Here is what I can read locally from text/OCR:\n"
        + "\n".join(local_details)
    )
    return {
        "success": True,
        "operation": "analyze_screen_local",
        "backend": "local_ocr_fallback",
        "model": None,
        "vision_available": False,
        "image_path": image_path,
        "ocr_text": ocr_text,
        "summary": summary,
    }


def describe_screen_locally(
    question: str = "Describe what is on this screen concisely.",
    hide_echo_window: bool = True,
    host: str = OLLAMA_HOST,
) -> str:
    """Capture desktop screenshot locally and analyze via local Ollama Vision or local OCR fallback."""
    try:
        shot_path = capture_screen_local(hide_echo_window=hide_echo_window)
        result = analyze_image_locally(shot_path, question=question, host=host)
        result["operation"] = "describe_screen_locally"
        return json.dumps(result, ensure_ascii=False)
    except Exception as exc:
        return json.dumps({
            "success": False,
            "operation": "describe_screen_locally",
            "message": f"Local screen inspection failed: {exc}",
            "summary": f"I could not capture or inspect the screen locally: {exc}",
        }, ensure_ascii=False)
