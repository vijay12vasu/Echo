"""Read-only, bounded local drive and junk storage analyzer for Windows."""

import ctypes
import os
import re
import time
from typing import Dict, List, Optional, Tuple

import psutil


_REPARSE_POINT_ATTR = 0x0400
_INSTALLER_EXTS = frozenset({".exe", ".msi", ".msix", ".iso", ".zip"})
_LARGE_INSTALLER_BYTES = 50 * 1024 * 1024
_LARGE_FILE_BYTES = 100 * 1024 * 1024

_SKIP_TREE_NAMES = frozenset({
    "node_modules",
    ".git",
    "__pycache__",
    ".venv",
    "venv",
    "windows",
    "program files",
    "program files (x86)",
    "programdata",
    "winsxs",
    "$recycle.bin",
    "system volume information",
    "config.msi",
    "windowsapps",
    "recovery",
    "perflogs",
    "echo_runtime",
    "models",
    "database",
    "llama_cpp",
})

_PROTECTED_ECHO_DIRS = frozenset({"models", "database", "llama_cpp", "echo_runtime"})
_PROTECTED_OS_DIRS = ("windows", "program files", "program files (x86)", "programdata", "system volume information")
_SAFE_USER_FOLDERS = ("Downloads", "Videos", "Desktop", "Documents", "Pictures", "Music")


class _SHQUERYRBINFO(ctypes.Structure):
    _fields_ = [
        ("cbSize", ctypes.c_ulong),
        ("i64Size", ctypes.c_int64),
        ("i64NumItems", ctypes.c_int64),
    ]


def _format_size(num_bytes: int) -> str:
    val = float(max(0, int(num_bytes)))
    for unit in ("B", "KB", "MB", "GB", "TB"):
        if val < 1024.0 or unit == "TB":
            if unit in ("B", "KB"):
                return f"{val:.0f} {unit}"
            return f"{val:.2f} {unit}" if unit == "GB" else f"{val:.1f} {unit}"
        val /= 1024.0
    return "0 B"


def _normalize_drive_letter(drive: str) -> str:
    raw = str(drive or "C").strip()
    m = re.search(r"\b([a-zA-Z])\b", raw) if len(raw) > 2 else None
    m_colon = re.match(r"^\s*([a-zA-Z])\s*(?::|drive\b)", raw, re.IGNORECASE)
    if m_colon:
        return m_colon.group(1).upper()
    if len(raw) == 1 and raw.isalpha():
        return raw.upper()
    if m:
        return m.group(1).upper()
    return "C"


def _is_reparse_or_symlink(entry: os.DirEntry) -> bool:
    try:
        if entry.is_symlink():
            return True
        st = entry.stat(follow_symlinks=False)
        attrs = getattr(st, "st_file_attributes", 0)
        return bool(attrs & _REPARSE_POINT_ATTR)
    except OSError:
        return True


def _is_protected_recommendation_path(path: str, *, allow_windows_temp: bool = False) -> bool:
    """Block OS core folders and Echo's protected dirs from ever being recommended."""
    norm = os.path.normcase(os.path.normpath(str(path or "")))
    if not norm:
        return True
    parts = [p for p in re.split(r"[\\/]+", norm) if p]
    # Check Echo protected dir names anywhere in the path segments
    if any(seg in _PROTECTED_ECHO_DIRS for seg in parts):
        return True
    # Allow C:\Windows\Temp only when explicitly inspecting the Windows Temp folder itself
    win_temp_suffix = os.path.normcase(os.path.join("windows", "temp"))
    if allow_windows_temp and norm.endswith(win_temp_suffix):
        return False
    # Block protected OS subtrees (first dir segment after drive root, e.g. c:\windows)
    for seg in parts[1:3]:
        if seg in _PROTECTED_OS_DIRS:
            return True
    return False


def _query_recycle_bin_bytes(drive_root: str) -> int:
    if os.name != "nt":
        return 0
    try:
        shell32 = ctypes.windll.shell32
        info = _SHQUERYRBINFO()
        info.cbSize = ctypes.sizeof(_SHQUERYRBINFO)
        hr = shell32.SHQueryRecycleBinW(ctypes.c_wchar_p(drive_root), ctypes.byref(info))
        if hr == 0 and info.i64Size > 0:
            return int(info.i64Size)
    except Exception:
        pass
    return 0


def _scan_tree_bounded(
    root: str,
    *,
    deadline: float,
    max_entries: int = 12000,
    large_file_threshold: Optional[int] = None,
    allow_windows_temp: bool = False,
) -> Tuple[int, List[Dict], bool]:
    """Sum file bytes beneath `root` and optionally collect large files within budget."""
    if not root or not os.path.isdir(root):
        return 0, [], False

    total_bytes = 0
    large_files: List[Dict] = []
    visited = 0
    timed_out = False
    stack = [root]

    while stack:
        if time.monotonic() >= deadline or visited >= max_entries:
            timed_out = True
            break
        current = stack.pop()
        try:
            with os.scandir(current) as it:
                for entry in it:
                    if time.monotonic() >= deadline or visited >= max_entries:
                        timed_out = True
                        break
                    visited += 1
                    try:
                        if _is_reparse_or_symlink(entry):
                            continue
                        if entry.is_dir(follow_symlinks=False):
                            name_lower = entry.name.lower()
                            if name_lower in _SKIP_TREE_NAMES:
                                continue
                            if _is_protected_recommendation_path(entry.path, allow_windows_temp=allow_windows_temp):
                                continue
                            stack.append(entry.path)
                        elif entry.is_file(follow_symlinks=False):
                            size = int(entry.stat(follow_symlinks=False).st_size)
                            total_bytes += size
                            if (
                                large_file_threshold is not None
                                and size >= large_file_threshold
                                and not _is_protected_recommendation_path(entry.path, allow_windows_temp=allow_windows_temp)
                            ):
                                large_files.append({
                                    "name": entry.name,
                                    "path": entry.path,
                                    "size_bytes": size,
                                })
                    except OSError:
                        continue
        except OSError:
            continue

    large_files.sort(key=lambda item: item["size_bytes"], reverse=True)
    return total_bytes, large_files[:15], timed_out


def _scan_downloads_installers(downloads_dir: str, *, deadline: float) -> Tuple[int, List[Dict], bool]:
    """Scan Downloads cleanly for large installers/archives >= 50 MB without deleting anything."""
    if not downloads_dir or not os.path.isdir(downloads_dir):
        return 0, [], False
    total = 0
    matches: List[Dict] = []
    timed_out = False
    try:
        with os.scandir(downloads_dir) as it:
            for entry in it:
                if time.monotonic() >= deadline:
                    timed_out = True
                    break
                try:
                    if _is_reparse_or_symlink(entry) or not entry.is_file(follow_symlinks=False):
                        continue
                    ext = os.path.splitext(entry.name)[1].lower()
                    if ext not in _INSTALLER_EXTS:
                        continue
                    size = int(entry.stat(follow_symlinks=False).st_size)
                    if size >= _LARGE_INSTALLER_BYTES:
                        total += size
                        matches.append({"name": entry.name, "path": entry.path, "size_bytes": size})
                except OSError:
                    continue
    except OSError:
        pass
    matches.sort(key=lambda x: x["size_bytes"], reverse=True)
    return total, matches[:10], timed_out


def analyze_drive_storage(
    drive: str = "C",
    *,
    home_dir: Optional[str] = None,
    system_drive: Optional[str] = None,
    temp_dir: Optional[str] = None,
    local_appdata_dir: Optional[str] = None,
    time_budget_seconds: float = 4.5,
    include_recycle_bin: bool = True,
) -> Dict:
    """
    Perform a fast, 100% read-only local analysis of drive usage, safe cleanup
    candidates (Temp, Recycle Bin, CrashDumps, dev caches, large installers),
    and top user folders/files under a strict time budget.
    """
    started = time.monotonic()
    budget = max(0.5, min(float(time_budget_seconds), 6.0))
    deadline = started + budget

    letter = _normalize_drive_letter(drive)
    drive_root = f"{letter}:\\"
    if not os.path.exists(drive_root):
        return {
            "success": False,
            "operation": "analyze_drive_storage",
            "drive": f"{letter}:",
            "message": f"Drive {letter}: does not exist or is not accessible.",
        }

    usage = psutil.disk_usage(drive_root)
    sys_drive_raw = system_drive or os.path.splitdrive(os.environ.get("SystemRoot") or r"C:\Windows")[0] or "C:"
    sys_letter = _normalize_drive_letter(sys_drive_raw)
    is_system_drive = letter == sys_letter

    resolved_home = os.path.abspath(home_dir or os.path.expanduser("~"))
    resolved_local_appdata = os.path.abspath(
        local_appdata_dir or os.environ.get("LOCALAPPDATA") or os.path.join(resolved_home, "AppData", "Local")
    )
    resolved_temp = os.path.abspath(
        temp_dir or os.environ.get("TEMP") or os.path.join(resolved_local_appdata, "Temp")
    )

    safe_to_clean: List[Dict] = []
    large_folders: List[Dict] = []
    large_files: List[Dict] = []
    large_downloads: List[Dict] = []
    any_timed_out = False

    # 1. Recycle Bin (fast Win32 API query)
    if include_recycle_bin:
        rb_bytes = _query_recycle_bin_bytes(drive_root)
        if rb_bytes > 0:
            safe_to_clean.append({
                "label": f"Recycle Bin ({letter}:)",
                "path": f"{drive_root}$Recycle.Bin",
                "size_bytes": rb_bytes,
            })

    # 2. Safe junk & dev caches on target drive
    cache_targets: List[Tuple[str, str, bool]] = []
    if os.path.splitdrive(resolved_temp)[0].rstrip(":").upper() == letter:
        cache_targets.append(("User Temp", resolved_temp, False))

    if is_system_drive:
        win_root = os.environ.get("SystemRoot") or r"C:\Windows"
        if _normalize_drive_letter(win_root) == letter:
            cache_targets.append(("Windows Temp", os.path.join(win_root, "Temp"), True))

        if _normalize_drive_letter(resolved_local_appdata) == letter:
            cache_targets.extend([
                ("Crash Dumps", os.path.join(resolved_local_appdata, "CrashDumps"), False),
                ("pip Cache", os.path.join(resolved_local_appdata, "pip", "Cache"), False),
                ("npm Cache", os.path.join(resolved_local_appdata, "npm-cache"), False),
                ("uv Cache", os.path.join(resolved_local_appdata, "uv", "cache"), False),
            ])

    seen_cache_paths = set()
    for label, target_path, allow_win_temp in cache_targets:
        if time.monotonic() >= deadline:
            any_timed_out = True
            break
        norm_target = os.path.normcase(os.path.abspath(target_path))
        if norm_target in seen_cache_paths or not os.path.isdir(target_path):
            continue
        seen_cache_paths.add(norm_target)
        sub_deadline = min(deadline, time.monotonic() + 0.8)
        sz, _, timed_out = _scan_tree_bounded(
            target_path,
            deadline=sub_deadline,
            max_entries=8000,
            allow_windows_temp=allow_win_temp,
        )
        any_timed_out = any_timed_out or timed_out
        if sz > 0:
            safe_to_clean.append({"label": label, "path": target_path, "size_bytes": sz})

    # Downloads installers/archives >= 50 MB (only if user's Downloads sits on this drive)
    downloads_path = os.path.join(resolved_home, "Downloads")
    if (
        os.path.isdir(downloads_path)
        and os.path.splitdrive(downloads_path)[0].rstrip(":").upper() == letter
        and time.monotonic() < deadline
    ):
        dl_bytes, dl_items, dl_timed = _scan_downloads_installers(downloads_path, deadline=deadline)
        any_timed_out = any_timed_out or dl_timed
        if dl_bytes > 0:
            safe_to_clean.append({
                "label": "Large Downloads Installers/Archives (>=50 MB)",
                "path": downloads_path,
                "size_bytes": dl_bytes,
            })
            large_downloads = dl_items

    # 3. Large User Folders & Large Files (>= 100 MB)
    folder_candidates: List[Tuple[str, str]] = []
    if is_system_drive:
        for folder_name in ("Downloads", "Videos", "Desktop", "Documents", "Pictures", "Music"):
            cand = os.path.join(resolved_home, folder_name)
            if os.path.isdir(cand) and os.path.splitdrive(cand)[0].rstrip(":").upper() == letter:
                folder_candidates.append((folder_name, cand))
    else:
        try:
            with os.scandir(drive_root) as it:
                for entry in it:
                    if time.monotonic() >= deadline:
                        any_timed_out = True
                        break
                    try:
                        if _is_reparse_or_symlink(entry):
                            continue
                        if entry.is_dir(follow_symlinks=False):
                            if entry.name.lower() in _SKIP_TREE_NAMES:
                                continue
                            if _is_protected_recommendation_path(entry.path):
                                continue
                            folder_candidates.append((entry.name, entry.path))
                        elif entry.is_file(follow_symlinks=False):
                            fsize = int(entry.stat(follow_symlinks=False).st_size)
                            if fsize >= _LARGE_FILE_BYTES:
                                large_files.append({"name": entry.name, "path": entry.path, "size_bytes": fsize})
                    except OSError:
                        continue
        except OSError:
            pass

    if folder_candidates and time.monotonic() < deadline:
        remaining = max(0.3, deadline - time.monotonic())
        per_folder = max(0.25, remaining / max(1, len(folder_candidates)))
        for label, folder_path in folder_candidates:
            if time.monotonic() >= deadline:
                any_timed_out = True
                break
            sub_deadline = min(deadline, time.monotonic() + per_folder)
            fbytes, flarge, timed_out = _scan_tree_bounded(
                folder_path,
                deadline=sub_deadline,
                max_entries=10000,
                large_file_threshold=_LARGE_FILE_BYTES,
            )
            any_timed_out = any_timed_out or timed_out
            if fbytes > 0:
                large_folders.append({"name": label, "path": folder_path, "size_bytes": fbytes})
            if flarge:
                large_files.extend(flarge)

    safe_to_clean.sort(key=lambda item: item["size_bytes"], reverse=True)
    large_folders.sort(key=lambda item: item["size_bytes"], reverse=True)
    # Deduplicate & sort large files descending
    dedup_files = {item["path"]: item for item in large_files if not _is_protected_recommendation_path(item["path"])}
    top_large_files = sorted(dedup_files.values(), key=lambda x: x["size_bytes"], reverse=True)[:8]

    total_reclaimable = sum(item["size_bytes"] for item in safe_to_clean)
    elapsed = round(time.monotonic() - started, 3)

    total_gb = round(usage.total / (1024 ** 3), 2)
    used_gb = round(usage.used / (1024 ** 3), 2)
    free_gb = round(usage.free / (1024 ** 3), 2)

    lines = [
        f"**Drive {letter}: Usage**: {used_gb:.1f} GB used / {total_gb:.1f} GB total • {free_gb:.1f} GB free ({usage.percent:.1f}%)",
        "",
        "**Safe to Clean (Junk & Caches)**",
    ]
    if safe_to_clean:
        for item in safe_to_clean[:6]:
            lines.append(f"- {item['label']}: {_format_size(item['size_bytes'])}")
        lines.append(f"- **Total reclaimable:** {_format_size(total_reclaimable)}")
    else:
        lines.append("- No significant junk or cache buildup detected.")

    lines.append("")
    lines.append("**Large Items to Review**")
    if large_folders:
        for folder in large_folders[:5]:
            lines.append(f"- Folder `{folder['name']}`: {_format_size(folder['size_bytes'])}")
    if top_large_files:
        for fitem in top_large_files[:5]:
            lines.append(f"- File `{fitem['name']}`: {_format_size(fitem['size_bytes'])}")
    if large_downloads and not top_large_files:
        for ditem in large_downloads[:3]:
            lines.append(f"- Download `{ditem['name']}`: {_format_size(ditem['size_bytes'])}")
    if not large_folders and not top_large_files and not large_downloads:
        lines.append("- No large user folders or files (>=100 MB) stood out within scan bounds.")

    lines.append("")
    lines.append(
        "Nothing was deleted automatically; protected Windows system directories and Echo folders "
        "(models, database, llama_cpp, echo_runtime) were skipped."
    )

    return {
        "success": True,
        "operation": "analyze_drive_storage",
        "drive": f"{letter}:",
        "total_bytes": int(usage.total),
        "used_bytes": int(usage.used),
        "free_bytes": int(usage.free),
        "total_gb": total_gb,
        "used_gb": used_gb,
        "free_gb": free_gb,
        "percent_used": float(usage.percent),
        "safe_to_clean": safe_to_clean,
        "total_reclaimable_bytes": total_reclaimable,
        "large_folders": large_folders[:8],
        "large_files": top_large_files,
        "large_downloads": large_downloads[:5],
        "protected_skipped": sorted(_PROTECTED_ECHO_DIRS | set(_PROTECTED_OS_DIRS)),
        "elapsed_seconds": elapsed,
        "timed_out": any_timed_out,
        "summary": "\n".join(lines),
    }


def _resolve_category_spec(
    category: str,
    drive: str,
    *,
    home_dir: str,
    sys_drive: str,
    user_temp: str,
    local_appdata: str,
) -> Dict:
    """Map a storage category name or alias to its read-only path and explanation."""
    raw = " ".join(str(category or "").strip().split())
    low = raw.lower()
    letter = _normalize_drive_letter(drive)

    if any(tok in low for tok in ("windows temp", "windows\\temp", "windows_temp")):
        return {
            "label": "Windows Temp",
            "path": os.path.join(f"{sys_drive}:\\", "Windows", "Temp"),
            "kind": "directory",
            "allow_windows_temp": True,
            "explanation": (
                "Windows Temp (`C:\\Windows\\Temp`) holds temporary files created by Windows services, "
                "updaters, and system installers."
            ),
            "safety": (
                "Generally safe to delete old files with Administrator access; skip any files currently locked in use."
            ),
        }

    if any(tok in low for tok in ("user temp", "%temp%", "user_temp")) or low in {"temp", "temp files", "temp folder"}:
        return {
            "label": "User Temp",
            "path": user_temp,
            "kind": "directory",
            "allow_windows_temp": False,
            "explanation": (
                "User Temp (`%TEMP%`) holds temporary scratch files, extracted installers, and app caches "
                "created by programs running under your Windows account."
            ),
            "safety": (
                "Safe to clear old files when apps/installers using them are closed (skip any files currently locked in use)."
            ),
        }

    if "crash" in low or "dump" in low:
        return {
            "label": "Crash Dumps",
            "path": os.path.join(local_appdata, "CrashDumps"),
            "kind": "directory",
            "allow_windows_temp": False,
            "explanation": (
                "Crash Dumps stores memory dump files written after Windows applications crash, useful only for debugging."
            ),
            "safety": "Safe to delete unless you are actively debugging a recent app crash.",
        }

    if "pip" in low:
        return {
            "label": "pip Cache",
            "path": os.path.join(local_appdata, "pip", "Cache"),
            "kind": "directory",
            "allow_windows_temp": False,
            "explanation": (
                "pip Cache stores downloaded Python wheel/source archives so `pip install` can reuse packages locally."
            ),
            "safety": "Safe to clear (packages will simply re-download later if needed).",
        }

    if "npm" in low:
        return {
            "label": "npm Cache",
            "path": os.path.join(local_appdata, "npm-cache"),
            "kind": "directory",
            "allow_windows_temp": False,
            "explanation": (
                "npm Cache stores downloaded Node.js/npm package archives and HTTP registry metadata."
            ),
            "safety": "Safe to clear if you don't need offline npm package reuse (`npm cache clean --force`).",
        }

    if re.search(r"\buv\b", low) or "uv cache" in low:
        return {
            "label": "uv Cache",
            "path": os.path.join(local_appdata, "uv", "cache"),
            "kind": "directory",
            "allow_windows_temp": False,
            "explanation": (
                "uv Cache holds cached Python packages and wheels downloaded by the `uv` package manager."
            ),
            "safety": "Safe to clear anytime (packages re-download if reinstalled).",
        }

    if "recycle" in low or "trash" in low:
        return {
            "label": "Recycle Bin",
            "path": f"{letter}:\\$Recycle.Bin",
            "kind": "recycle_bin",
            "allow_windows_temp": False,
            "explanation": (
                f"Recycle Bin on {letter}: holds recently deleted files waiting for restore or permanent removal."
            ),
            "safety": "Safe to empty only after verifying nothing deleted by mistake needs to be recovered.",
        }

    if "installer" in low or "large download" in low:
        return {
            "label": "Large Downloads Installers/Archives",
            "path": os.path.join(home_dir, "Downloads"),
            "kind": "large_downloads",
            "allow_windows_temp": False,
            "explanation": (
                "Large Downloads Installers/Archives lists old setup `.exe`/`.msi`/`.iso`/`.zip` files "
                "(>= 50 MB) sitting in your Downloads folder."
            ),
            "safety": "Safe to delete installers you already finished installing or no longer need.",
        }

    for folder_name in _SAFE_USER_FOLDERS:
        if folder_name.lower() in low:
            return {
                "label": folder_name,
                "path": os.path.join(home_dir, folder_name),
                "kind": "directory",
                "allow_windows_temp": False,
                "explanation": f"Your personal `{folder_name}` folder (`~\\{folder_name}`).",
                "safety": "Review items manually — only delete files you personally no longer need.",
            }

    candidate = os.path.join(f"{letter}:\\", raw.strip("\\/")) if raw else ""
    if candidate and os.path.isdir(candidate) and not _is_protected_recommendation_path(candidate):
        return {
            "label": raw,
            "path": candidate,
            "kind": "directory",
            "allow_windows_temp": False,
            "explanation": f"User folder `{raw}` on drive {letter}:.",
            "safety": "Review items carefully before deleting anything inside this folder.",
        }

    return {
        "label": raw or "User Temp",
        "path": user_temp,
        "kind": "directory",
        "allow_windows_temp": False,
        "explanation": "Local temporary/storage folder checked read-only.",
        "safety": "Review items before deleting; nothing was removed automatically.",
    }


def _inspect_directory_contents(
    root: str,
    *,
    deadline: float,
    max_entries: int = 6000,
    allow_windows_temp: bool = False,
) -> Tuple[int, int, int, List[Dict], bool, int]:
    """Bounded read-only breakdown returning (bytes, files, subfolders, top_items, timed_out, inaccessible)."""
    total_bytes = 0
    file_count = 0
    subfolder_count = 0
    inaccessible = 0
    timed_out = False
    top_items: List[Dict] = []
    stack = [root]
    visited = 0

    while stack:
        if time.monotonic() >= deadline or visited >= max_entries:
            timed_out = True
            break
        current = stack.pop()
        try:
            with os.scandir(current) as it:
                for entry in it:
                    visited += 1
                    if time.monotonic() >= deadline or visited >= max_entries:
                        timed_out = True
                        break
                    if _is_reparse_or_symlink(entry):
                        continue
                    try:
                        if entry.is_dir(follow_symlinks=False):
                            if _is_protected_recommendation_path(entry.path, allow_windows_temp=allow_windows_temp):
                                continue
                            subfolder_count += 1
                            stack.append(entry.path)
                        elif entry.is_file(follow_symlinks=False):
                            size = int(entry.stat(follow_symlinks=False).st_size)
                            total_bytes += size
                            file_count += 1
                            top_items.append({"name": entry.name, "path": entry.path, "size_bytes": size})
                            if len(top_items) > 40:
                                top_items.sort(key=lambda item: item["size_bytes"], reverse=True)
                                top_items = top_items[:10]
                    except (OSError, PermissionError):
                        inaccessible += 1
        except (OSError, PermissionError):
            inaccessible += 1

    top_items.sort(key=lambda item: item["size_bytes"], reverse=True)
    return total_bytes, file_count, subfolder_count, top_items[:5], timed_out, inaccessible


def inspect_storage_category(
    category: str,
    drive: str = "C",
    *,
    home_dir: Optional[str] = None,
    system_drive: Optional[str] = None,
    temp_dir: Optional[str] = None,
    local_appdata_dir: Optional[str] = None,
    time_budget_seconds: float = 2.0,
) -> Dict:
    """Read-only, bounded drill-down into a specific storage/junk category from a drive scan."""
    started = time.monotonic()
    letter = _normalize_drive_letter(drive)
    home = os.path.abspath(home_dir) if home_dir else os.path.expanduser("~")
    sys_drive = _normalize_drive_letter(system_drive or os.environ.get("SystemDrive", "C"))
    user_temp = temp_dir or os.environ.get("TEMP") or os.environ.get("TMP") or os.path.join(home, "AppData", "Local", "Temp")
    local_appdata = local_appdata_dir or os.environ.get("LOCALAPPDATA") or os.path.join(home, "AppData", "Local")

    spec = _resolve_category_spec(
        category,
        letter,
        home_dir=home,
        sys_drive=sys_drive,
        user_temp=user_temp,
        local_appdata=local_appdata,
    )
    target_path = spec["path"]
    deadline = started + max(0.3, float(time_budget_seconds))

    total_bytes = 0
    file_count = 0
    subfolder_count = 0
    top_items: List[Dict] = []
    timed_out = False
    inaccessible = 0
    exists = True

    if spec["kind"] == "recycle_bin":
        total_bytes = _query_recycle_bin_bytes(f"{letter}:\\")
        exists = os.path.exists(target_path) or total_bytes > 0
    elif spec["kind"] == "large_downloads":
        exists = os.path.isdir(target_path)
        if exists:
            try:
                with os.scandir(target_path) as it:
                    for entry in it:
                        if time.monotonic() >= deadline:
                            timed_out = True
                            break
                        if _is_reparse_or_symlink(entry):
                            continue
                        try:
                            if entry.is_file(follow_symlinks=False):
                                ext = os.path.splitext(entry.name)[1].lower()
                                size = int(entry.stat(follow_symlinks=False).st_size)
                                if ext in _INSTALLER_EXTS and size >= _LARGE_INSTALLER_BYTES:
                                    total_bytes += size
                                    file_count += 1
                                    top_items.append({"name": entry.name, "path": entry.path, "size_bytes": size})
                        except (OSError, PermissionError):
                            inaccessible += 1
            except (OSError, PermissionError):
                inaccessible += 1
            top_items.sort(key=lambda item: item["size_bytes"], reverse=True)
            top_items = top_items[:5]
    else:
        exists = os.path.isdir(target_path)
        if exists:
            (
                total_bytes,
                file_count,
                subfolder_count,
                top_items,
                timed_out,
                inaccessible,
            ) = _inspect_directory_contents(
                target_path,
                deadline=deadline,
                allow_windows_temp=bool(spec.get("allow_windows_temp")),
            )

    elapsed = round(time.monotonic() - started, 3)
    lines = [
        f"**{spec['label']} ({_format_size(total_bytes)})**",
        f"Path: `{target_path}`",
        spec["explanation"],
        f"**Safe to delete?** {spec['safety']}",
    ]
    if spec["kind"] != "recycle_bin":
        lines.append(f"Contents inspected: {file_count} file(s) across {subfolder_count} subfolder(s).")
    if top_items:
        lines.append("Largest items:")
        for item in top_items[:5]:
            lines.append(f"- `{item['name']}` — {_format_size(item['size_bytes'])}")
    elif exists and spec["kind"] != "recycle_bin":
        lines.append("No files were found inside this folder.")
    elif not exists:
        lines.append("This folder does not currently exist or is empty.")
    if inaccessible:
        lines.append(f"({inaccessible} locked or protected entries were skipped.)")
    lines.append("Read-only check — nothing was modified or deleted.")

    return {
        "success": True,
        "operation": "inspect_storage_category",
        "drive": f"{letter}:",
        "category": spec["label"],
        "path": target_path,
        "exists": bool(exists),
        "total_bytes": int(total_bytes),
        "file_count": int(file_count),
        "subfolder_count": int(subfolder_count),
        "explanation": spec["explanation"],
        "safety_advice": spec["safety"],
        "top_items": top_items,
        "inaccessible_entries": int(inaccessible),
        "elapsed_seconds": elapsed,
        "truncated": bool(timed_out),
        "summary": "\n".join(lines),
    }


_CLEARABLE_STORAGE_LABELS = frozenset({
    "User Temp",
    "Windows Temp",
    "Crash Dumps",
    "pip Cache",
    "npm Cache",
    "uv Cache",
    "Recycle Bin",
})


def clear_storage_category(
    category: str,
    drive: str = "C",
    *,
    home_dir: Optional[str] = None,
    system_drive: Optional[str] = None,
    temp_dir: Optional[str] = None,
    local_appdata_dir: Optional[str] = None,
) -> Dict:
    """Safely clear contents of an allowlisted junk/cache category, skipping locked files."""
    started = time.monotonic()
    letter = _normalize_drive_letter(drive)
    home = os.path.abspath(home_dir) if home_dir else os.path.expanduser("~")
    sys_drive = _normalize_drive_letter(system_drive or os.environ.get("SystemDrive", "C"))
    user_temp = temp_dir or os.environ.get("TEMP") or os.environ.get("TMP") or os.path.join(home, "AppData", "Local", "Temp")
    local_appdata = local_appdata_dir or os.environ.get("LOCALAPPDATA") or os.path.join(home, "AppData", "Local")

    spec = _resolve_category_spec(
        category,
        letter,
        home_dir=home,
        sys_drive=sys_drive,
        user_temp=user_temp,
        local_appdata=local_appdata,
    )
    label = spec["label"]
    target_path = spec["path"]

    if label not in _CLEARABLE_STORAGE_LABELS:
        return {
            "success": False,
            "operation": "clear_storage_category",
            "category": label,
            "drive": f"{letter}:",
            "path": target_path,
            "error_category": "not_allowlisted",
            "message": (
                f"Bulk clearing is only allowed for junk/cache categories (User Temp, Windows Temp, Crash Dumps, "
                f"pip/npm/uv Cache, Recycle Bin), not `{label}`."
            ),
        }

    is_win_temp = label == "Windows Temp"
    if label != "Recycle Bin" and _is_protected_recommendation_path(target_path, allow_windows_temp=is_win_temp):
        return {
            "success": False,
            "operation": "clear_storage_category",
            "category": label,
            "drive": f"{letter}:",
            "path": target_path,
            "error_category": "protected_path",
            "message": f"Blocked clearing protected directory `{target_path}`.",
        }

    if label == "Recycle Bin":
        before_bytes = _query_recycle_bin_bytes(f"{letter}:\\")
        try:
            if os.name == "nt":
                import ctypes
                hr = ctypes.windll.shell32.SHEmptyRecycleBinW(None, f"{letter}:\\", 0x0001 | 0x0002 | 0x0004)
                if hr not in (0, -2147418113):
                    return {
                        "success": False,
                        "operation": "clear_storage_category",
                        "category": label,
                        "drive": f"{letter}:",
                        "path": target_path,
                        "message": f"Windows returned code {hr} while emptying Recycle Bin.",
                    }
        except Exception as exc:
            return {
                "success": False,
                "operation": "clear_storage_category",
                "category": label,
                "drive": f"{letter}:",
                "path": target_path,
                "message": str(exc),
            }
        return {
            "success": True,
            "operation": "clear_storage_category",
            "category": label,
            "drive": f"{letter}:",
            "path": target_path,
            "deleted_count": 1 if before_bytes > 0 else 0,
            "skipped_locked_count": 0,
            "freed_bytes": int(before_bytes),
            "summary": f"Cleared Recycle Bin on {letter}: (freed {_format_size(before_bytes)}).",
        }

    if not os.path.isdir(target_path):
        return {
            "success": True,
            "operation": "clear_storage_category",
            "category": label,
            "drive": f"{letter}:",
            "path": target_path,
            "deleted_count": 0,
            "skipped_locked_count": 0,
            "freed_bytes": 0,
            "summary": f"`{label}` (`{target_path}`) is already empty or does not exist.",
        }

    deleted_count = 0
    skipped_locked = 0
    freed_bytes = 0

    def _clear_dir_contents(dir_path: str, remove_self: bool = False):
        nonlocal deleted_count, skipped_locked, freed_bytes
        try:
            with os.scandir(dir_path) as it:
                entries = list(it)
        except (PermissionError, OSError):
            skipped_locked += 1
            return
        for entry in entries:
            if _is_reparse_or_symlink(entry):
                skipped_locked += 1
                continue
            try:
                if entry.is_dir(follow_symlinks=False):
                    if _is_protected_recommendation_path(entry.path, allow_windows_temp=is_win_temp):
                        skipped_locked += 1
                        continue
                    _clear_dir_contents(entry.path, remove_self=True)
                else:
                    size = int(entry.stat(follow_symlinks=False).st_size)
                    os.unlink(entry.path)
                    deleted_count += 1
                    freed_bytes += size
            except (PermissionError, OSError):
                skipped_locked += 1
        if remove_self:
            try:
                os.rmdir(dir_path)
            except (PermissionError, OSError):
                pass

    _clear_dir_contents(target_path, remove_self=False)
    elapsed = round(time.monotonic() - started, 3)
    note = f" ({skipped_locked} locked/in-use item(s) skipped safely.)" if skipped_locked else ""
    summary = f"Cleared **{label}** (`{target_path}`): deleted {deleted_count} file(s), freed {_format_size(freed_bytes)}.{note}"
    return {
        "success": True,
        "operation": "clear_storage_category",
        "category": label,
        "drive": f"{letter}:",
        "path": target_path,
        "deleted_count": int(deleted_count),
        "skipped_locked_count": int(skipped_locked),
        "freed_bytes": int(freed_bytes),
        "elapsed_seconds": elapsed,
        "summary": summary,
    }
