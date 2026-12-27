"""Controlled launch of existing local files and folders on Windows."""

import ctypes
import json
import os
import subprocess

from execution.files import resolve_user_path


def _validate(path, expected=None):
    if not path:
        raise ValueError("A path is required.")
    resolved = resolve_user_path(path)
    if not os.path.exists(resolved):
        raise FileNotFoundError(f"The path no longer exists: {resolved}")
    if os.path.islink(resolved):
        raise ValueError("Opening symbolic links is not supported for this action.")
    is_file, is_folder = os.path.isfile(resolved), os.path.isdir(resolved)
    if expected == "file" and not is_file:
        raise ValueError(f"Expected a file but found a different path type: {resolved}")
    if expected == "folder" and not is_folder:
        raise ValueError(f"Expected a folder but found a different path type: {resolved}")
    if not (is_file or is_folder):
        raise ValueError(f"Path is not a regular file or folder: {resolved}")
    return os.path.realpath(resolved), ("file" if is_file else "folder")


def _launch_default_app(path):
    if os.name != "nt":
        raise OSError("Default Windows file associations are available only on Windows.")
    result = ctypes.windll.shell32.ShellExecuteW(None, "open", path, None, None, 1)
    if result <= 32:
        raise OSError(f"Windows could not launch the default application (ShellExecute code {result}).")
    return int(result)


def _launch_explorer(path, select_file=False):
    if os.name != "nt":
        raise OSError("File Explorer is available only on Windows.")
    args = ["explorer.exe", "/select,", path] if select_file else ["explorer.exe", path]
    proc = subprocess.Popen(args, shell=False, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    return proc.pid


def _json_error(operation, category, message):
    return json.dumps({"success": False, "operation": operation, "error_category": category,
                       "message": str(message), "recoverable": True}, ensure_ascii=False)


def open_file(path: str) -> str:
    """Verify and open an existing file using its Windows default application."""
    try:
        resolved, _ = _validate(path, expected="file")
        launch_code = _launch_default_app(resolved)
        return json.dumps({"success": True, "operation": "open_file", "path": resolved,
                           "name": os.path.basename(resolved), "launch_code": launch_code}, ensure_ascii=False)
    except FileNotFoundError as exc:
        return _json_error("open_file", "stale_path", exc)
    except PermissionError as exc:
        return _json_error("open_file", "permission_denied", exc)
    except (OSError, ValueError) as exc:
        return _json_error("open_file", "launch_failed", exc)


def open_folder(path: str) -> str:
    """Verify and open an existing folder in Windows File Explorer."""
    try:
        resolved, _ = _validate(path, expected="folder")
        pid = _launch_explorer(resolved)
        return json.dumps({"success": True, "operation": "open_folder", "path": resolved,
                           "name": os.path.basename(resolved.rstrip("\\/")) or resolved,
                           "process_id": pid}, ensure_ascii=False)
    except FileNotFoundError as exc:
        return _json_error("open_folder", "stale_path", exc)
    except PermissionError as exc:
        return _json_error("open_folder", "permission_denied", exc)
    except (OSError, ValueError) as exc:
        return _json_error("open_folder", "launch_failed", exc)


def open_path_in_explorer(path: str) -> str:
    """Open an existing folder in Explorer or select an existing file there."""
    try:
        resolved, kind = _validate(path)
        pid = _launch_explorer(resolved, select_file=(kind == "file"))
        folder_path = resolved if kind == "folder" else os.path.dirname(resolved)
        return json.dumps({"success": True, "operation": "open_path_in_explorer", "path": resolved,
                           "primary_path": resolved, "folder_path": folder_path,
                           "path_type": kind, "process_id": pid}, ensure_ascii=False)
    except FileNotFoundError as exc:
        return _json_error("open_path_in_explorer", "stale_path", exc)
    except PermissionError as exc:
        return _json_error("open_path_in_explorer", "permission_denied", exc)
    except (OSError, ValueError) as exc:
        return _json_error("open_path_in_explorer", "launch_failed", exc)


def open_in_explorer(path: str, select: bool = False) -> str:
    """Open any existing folder in File Explorer or highlight an existing file."""
    try:
        resolved, kind = _validate(path)
        use_select = bool(select) or (kind == "file")
        pid = _launch_explorer(resolved, select_file=use_select)
        folder_path = resolved if kind == "folder" else os.path.dirname(resolved)
        return json.dumps({
            "success": True,
            "operation": "open_in_explorer",
            "path": resolved,
            "primary_path": resolved,
            "folder_path": folder_path,
            "path_type": kind,
            "select": use_select,
            "process_id": pid,
        }, ensure_ascii=False)
    except FileNotFoundError as exc:
        return _json_error("open_in_explorer", "stale_path", exc)
    except PermissionError as exc:
        return _json_error("open_in_explorer", "permission_denied", exc)
    except (OSError, ValueError) as exc:
        return _json_error("open_in_explorer", "launch_failed", exc)
