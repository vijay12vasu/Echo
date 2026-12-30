"""
File-creation tools available to Echo.
"""

import os
import shutil
import glob
import re
from datetime import datetime

from docx import Document

from config.constants import GENERATED_FILES_DIR
from brain.ai.groq import GroqModel
from brain.ai.gemini import GeminiModel


def _protected_windows_roots() -> tuple[str, ...]:
    """Return normalized protected Windows system roots that Echo may never modify."""
    candidates = [
        r"C:\Windows",
        r"C:\Program Files",
        r"C:\Program Files (x86)",
        r"C:\ProgramData",
        os.environ.get("WINDIR", ""),
        os.environ.get("SystemRoot", ""),
        os.environ.get("ProgramFiles", ""),
        os.environ.get("ProgramFiles(x86)", ""),
        os.environ.get("ProgramData", ""),
    ]
    roots = []
    seen = set()
    for item in candidates:
        if not item:
            continue
        norm = os.path.normcase(os.path.abspath(item)).rstrip("\\/")
        if norm and norm not in seen:
            seen.add(norm)
            roots.append(norm)
    return tuple(roots)


def is_protected_system_path(path: str) -> bool:
    """Return True when a resolved path points to or inside a protected OS directory."""
    norm = os.path.normcase(os.path.abspath(path)).rstrip("\\/")
    for root in _protected_windows_roots():
        if norm == root or norm.startswith(root + os.sep):
            return True
    return False


def is_protected_write_path(path: str) -> bool:
    """Return True for protected Windows OS paths, special volume folders, or Echo internal data/models."""
    if is_protected_system_path(path):
        return True
    norm = os.path.normcase(os.path.abspath(path)).rstrip("\\/")
    drive, _ = os.path.splitdrive(norm)
    if drive:
        for sys_folder in ("$recycle.bin", "system volume information"):
            prefix = os.path.normcase(os.path.join(drive + os.sep, sys_folder)).rstrip("\\/")
            if norm == prefix or norm.startswith(prefix + os.sep):
                return True
    try:
        from config.constants import BASE_DIR
        echo_root = os.path.normcase(os.path.abspath(BASE_DIR)).rstrip("\\/")
        parent_root = os.path.dirname(echo_root)
        for protected_sub in (
            os.path.join(echo_root, "database"),
            os.path.join(echo_root, "models"),
            os.path.join(echo_root, "llama_cpp"),
            os.path.join(parent_root, "echo_runtime"),
            os.path.join(parent_root, "echo_stable"),
        ):
            p_norm = os.path.normcase(os.path.abspath(protected_sub)).rstrip("\\/")
            if norm == p_norm or norm.startswith(p_norm + os.sep):
                return True
    except Exception:
        pass
    return False


def validate_writable_target_path(path: str) -> str:
    """Resolve a path and block writes/deletions inside protected OS or Echo directories."""
    resolved = resolve_user_path(path)
    if is_protected_write_path(resolved):
        raise ValueError(f"Blocked: modifying or creating files inside protected directory '{resolved}' is not allowed.")
    return resolved


def _strip_natural_location_prefix(text: str) -> str:
    cleaned = str(text or "").strip().strip('"').strip("'")
    m = re.match(
        r"^(?:in|inside|on|at)\s+(?:the\s+)?(.+)$",
        cleaned,
        re.IGNORECASE,
    )
    if m:
        candidate = m.group(1).strip()
        cand_low = candidate.lower()
        if (
            re.match(r"^[a-z]\s*(?::|drive)\b", cand_low)
            or any(cand_low == k or cand_low.startswith(k + " ") or cand_low.startswith(k + "\\") or cand_low.startswith(k + "/")
                   for k in ("desktop", "downloads", "documents", "pictures", "videos", "music", "home", "appdata", "localappdata", "user temp", "temp", "onedrive"))
        ):
            return candidate
    return cleaned


def resolve_user_path(path: str) -> str:
    """Resolve Windows drives, standard Explorer folders, env vars, and natural location phrases."""
    if not path:
        raise ValueError("A path is required.")
    raw = _strip_natural_location_prefix(str(path))
    raw = os.path.expandvars(os.path.expanduser(raw.strip().strip('"')))
    if ".." in re.split(r"[\\/]", raw):
        raise ValueError("Parent-directory traversal segments are not allowed.")

    temp_dir = os.environ.get("TEMP") or os.environ.get("TMP") or os.path.join(os.path.expanduser("~"), "AppData", "Local", "Temp")
    local_appdata = os.environ.get("LOCALAPPDATA") or os.path.join(os.path.expanduser("~"), "AppData", "Local")
    roaming_appdata = os.environ.get("APPDATA") or os.path.join(os.path.expanduser("~"), "AppData", "Roaming")
    onedrive_dir = os.environ.get("OneDrive") or os.path.join(os.path.expanduser("~"), "OneDrive")

    normalized = raw.replace("/", os.sep).replace("\\", os.sep)
    lowered = normalized.lower()

    special_bases = (
        ("user temp", temp_dir),
        ("localappdata", local_appdata),
        ("local appdata", local_appdata),
        ("appdata", roaming_appdata),
        ("roaming", roaming_appdata),
        ("temp", temp_dir),
        ("onedrive", onedrive_dir),
    )
    for alias, base in special_bases:
        if lowered == alias or lowered.startswith(alias + os.sep):
            suffix = normalized[len(alias):].lstrip(os.sep)
            return os.path.abspath(os.path.join(base, suffix))

    aliases = {
        "desktop": "Desktop", "downloads": "Downloads", "documents": "Documents",
        "pictures": "Pictures", "videos": "Videos", "music": "Music", "home": "",
        "user home": "", "home folder": "",
    }
    for alias, folder in aliases.items():
        if lowered == alias or lowered.startswith(alias + os.sep):
            suffix = normalized[len(alias):].lstrip(os.sep)
            base = _known_user_folder(folder) if folder else os.path.expanduser("~")
            return os.path.abspath(os.path.join(base, suffix))
    drive_path = re.match(r"^([a-z]):(?:[\\/](.*))?$", raw, re.IGNORECASE)
    if drive_path:
        rest = (drive_path.group(2) or "").replace("/", "\\").lstrip("\\")
        return drive_path.group(1).upper() + ":\\" + rest
    drive_alias = re.match(r"^([a-z])(?:\s+drive)?(?:[\\/](.*))?$", raw, re.IGNORECASE)
    if drive_alias and ("drive" in raw.lower() or len(raw) == 1):
        rest = (drive_alias.group(2) or "").replace("/", "\\").lstrip("\\")
        return drive_alias.group(1).upper() + ":\\" + rest
    return os.path.abspath(raw)


def _known_user_folder(folder: str) -> str:
    """Read a Windows known folder location, with conventional fallback."""
    home = os.path.expanduser("~")
    if os.name == "nt" and folder in ("Desktop", "Downloads", "Documents", "Pictures", "Videos", "Music"):
        try:
            import ctypes
            from uuid import UUID
            known_folder_ids = {
                "Desktop": "B4BFCC3A-DB2C-424C-B029-7FE99A87C641",
                "Downloads": "374DE290-123F-4565-9164-39C4925E467B",
                "Documents": "FDD39AD0-238F-46AF-ADB4-6C85480369C7",
                "Pictures": "33E28130-4E1E-4676-835A-98395C3BC3BB",
                "Videos": "18989B1D-99B5-455B-841C-AB7C74E4DDBC",
                "Music": "4BD8D571-6D19-48D3-BE97-422220080E43",
            }
            class GUID(ctypes.Structure):
                _fields_ = [("Data1", ctypes.c_uint32), ("Data2", ctypes.c_uint16), ("Data3", ctypes.c_uint16), ("Data4", ctypes.c_ubyte * 8)]
            value = UUID(known_folder_ids[folder]).bytes_le
            guid = GUID.from_buffer_copy(value)
            output = ctypes.c_wchar_p()
            result = ctypes.windll.shell32.SHGetKnownFolderPath(ctypes.byref(guid), 0, None, ctypes.byref(output))
            if result == 0 and output.value:
                resolved = output.value
                ctypes.windll.ole32.CoTaskMemFree(output)
                home_candidate = os.path.join(home, folder)
                # If Windows redirected a library to a bare drive root (e.g. D:\) while ~/Folder exists, prefer ~/Folder
                if len(resolved.rstrip("\\/")) <= 2 and os.path.isdir(home_candidate):
                    return home_candidate
                return resolved
        except Exception:
            pass
    return os.path.join(home, folder)


# Dedicated writer models, separate from brain/ai/router.py's chat
# fallback chain - this call's ONLY job is writing good content, with
# its own focused prompt, not squeezed into a tool-call argument
# alongside a giant chat context.
#
# Groq is primary here (not Gemini) specifically because Gemini's free
# tier is a hard 20 requests/day cap (see brain/ai/gemini.py) -
# spending that on document drafts would eat into what's left for
# actual chat replies. Groq (llama-3.3-70b-versatile) has no such cap
# and is a genuinely strong writer.
_writer_groq = GroqModel()
_writer_gemini = GeminiModel()


def _draft_content(title: str, topic: str) -> str:

    prompt = f"""Write the complete body content for a document.

Title: {title}
What it should cover: {topic}

Write well-structured, complete, high-quality content - proper
paragraphs, and genuinely useful substance, not a couple of generic
sentences. Do not repeat the title in your output (it's added
separately). Do not add any preamble like "Here is the document" -
output only the actual content."""

    try:
        return _writer_groq.generate(prompt)
    except Exception:
        return _writer_gemini.generate(prompt)


def create_word_document(filename: str, title: str, topic: str) -> str:
    """Create a Word (.docx) document with real, well-written content
    about the given topic, and open it automatically.

    Use this whenever the user asks to create, write, or save a Word
    document, report, or note as a file.

    Args:
        filename: A short name for the file, without any extension
            (for example "meeting_notes"). Do not include a folder path.
        title: Heading text placed at the top of the document.
        topic: A clear description of what the document should be
            about and cover. Echo writes the actual content itself in
            a dedicated, focused writing pass - this should describe
            the subject/goal, not be the full pre-written text.

    Returns:
        The full file path where the document was saved.
    """

    content = _draft_content(title, topic)

    os.makedirs(GENERATED_FILES_DIR, exist_ok=True)

    safe_name = _sanitize_filename(filename)

    path = os.path.join(GENERATED_FILES_DIR, f"{safe_name}.docx")

    document = Document()

    document.add_heading(title, level=1)

    for paragraph in content.split("\n"):

        if paragraph.strip():
            document.add_paragraph(paragraph)

    document.save(path)

    _open_file(path)

    return path


def _open_file(path: str) -> None:

    try:
        os.startfile(path)
    except Exception as e:
        print(f"Could not auto-open file: {e}")


def _sanitize_filename(filename: str) -> str:

    allowed = (" ", "_", "-")

    cleaned = "".join(c for c in filename if c.isalnum() or c in allowed).strip()

    if not cleaned:
        cleaned = f"document_{datetime.now().strftime('%Y%m%d_%H%M%S')}"

    return cleaned


def read_file(path: str) -> str:
    """Reads the contents of a file."""
    try:
        path = resolve_user_path(path)
        with open(path, 'r', encoding='utf-8') as f:
            return f.read()
    except Exception as e:
        return f"Failed to read file: {e}"


def write_file(path: str, content: str, overwrite: bool = False) -> str:
    """Writes content to a file. Requires overwrite=True to overwrite an existing file."""
    if type(overwrite) is not bool:
        return "Failed to write file: overwrite must be a boolean."
    if not overwrite:
        return create_new_file(path, content)

    try:
        path = _validated_write_path(path)
    except (TypeError, ValueError, OSError) as exc:
        return f"Failed to write file: {exc}"

    try:
        with open(path, 'w', encoding='utf-8') as f:
            f.write(content)
        with open(path, 'r', encoding='utf-8') as f:
            if f.read() != content:
                return f"Write ran but verification failed for '{path}'."
        return f"Successfully wrote to '{path}'."
    except Exception as e:
        return f"Failed to write to file: {e}"


def _validated_write_path(path: str) -> str:
    """Resolve a file path and require an existing, non-protected writable parent directory."""
    resolved = validate_writable_target_path(path)
    if os.path.isdir(resolved):
        raise ValueError("The target path is a directory.")
    parent = os.path.dirname(resolved)
    if not parent or not os.path.isdir(parent):
        raise ValueError("The parent directory does not exist or is not accessible.")
    if not os.path.basename(resolved):
        raise ValueError("A file name is required.")
    return resolved


def create_new_file(path: str, content: str) -> str:
    """Create and verify a file atomically without replacing any existing path."""
    try:
        resolved = _validated_write_path(path)
        if not isinstance(content, str):
            raise TypeError("File content must be text.")
        # Exclusive creation closes the check-then-write race: if another
        # process creates this path first, this operation cannot truncate it.
        with open(resolved, "x", encoding="utf-8", newline="") as file:
            file.write(content)
            file.flush()
        with open(resolved, "r", encoding="utf-8", newline="") as file:
            if file.read() != content:
                return f"Failed to create file: verification failed for '{resolved}'."
        if not os.path.isfile(resolved):
            return f"Failed to create file: '{resolved}' was not created."
        return f"Successfully created '{resolved}'."
    except FileExistsError:
        return "Failed to create file: the target already exists and was not changed."
    except Exception as exc:
        return f"Failed to create file: {exc}"


def append_file(path: str, content: str) -> str:
    """Appends content to the end of a file."""
    try:
        path = validate_writable_target_path(path)
        old_size = os.path.getsize(path) if os.path.exists(path) else 0
        expected_size = old_size + len(content.encode('utf-8'))
        with open(path, 'a', encoding='utf-8') as f:
            f.write(content)
        if not os.path.isfile(path) or os.path.getsize(path) != expected_size:
            return f"Append ran but verification failed for '{path}'."
        return f"Successfully appended to '{path}'."
    except Exception as e:
        return f"Failed to append to file: {e}"


def create_folder(path: str) -> str:
    """Creates a new directory on a safe local drive/folder while blocking protected OS paths."""
    try:
        path = validate_writable_target_path(path)
        drive, _ = os.path.splitdrive(path)
        if drive and os.name == "nt" and not os.path.isdir(drive + "\\"):
            return f"Failed to create folder: Drive '{drive}\\' does not exist or is not accessible."
        os.makedirs(path, exist_ok=True)
        if not os.path.isdir(path):
            return f"Failed to verify created folder '{path}'."
        return f"Successfully created folder '{path}' (verified)."
    except Exception as e:
        return f"Failed to create folder: {e}"


def list_directory(path: str) -> str:
    """Lists files and folders in a directory."""
    try:
        path = resolve_user_path(path)
        if not os.path.isdir(path):
            return f"Directory does not exist or is not accessible: '{path}'."
        items = os.listdir(path)
        if not items:
            return f"Directory '{path}' is empty."
        shown = items[:500]
        result = f"Contents of '{path}':\n" + "\n".join(f"- {i}" for i in shown)
        if len(items) > len(shown):
            result += f"\n...and {len(items) - len(shown)} more entries (list capped at 500)."
        return result
    except Exception as e:
        return f"Failed to list directory: {e}"


import time

_search_cache = {}

def search_local_files(query: str, directory: str = None) -> str:
    """
    Tiered local file search.
    1. Checks cache for recent results.
    2. Uses smart exclusions to avoid full disk scans.
    3. Falls back to deep scan if needed, but limited to common directories unless specified.
    """
    global _search_cache

    query = query.lower()
    cache_key = f"{query}_{directory}"

    if cache_key in _search_cache:
        # Verify cached files still exist
        valid_results = [p for p in _search_cache[cache_key] if os.path.exists(p)]
        if valid_results:
            return "Matches found (cached):\n" + "\n".join(f"- {m}" for m in valid_results[:20])

    exclusions = {".git", "node_modules", "__pycache__", "venv", ".venv", "build", "dist", "AppData"}

    # If no directory specified, search common user directories
    dirs_to_search = [resolve_user_path(directory)] if directory else [
        _known_user_folder("Documents"),
        _known_user_folder("Downloads"),
        _known_user_folder("Desktop"),
        os.path.expanduser("~") # Top level only
    ]
    if directory and not os.path.isdir(dirs_to_search[0]):
        return f"Directory does not exist or is not accessible: '{dirs_to_search[0]}'."

    matches = []
    start_time = time.time()
    searched_directories = []
    scan_errors = []

    for search_dir in dirs_to_search:
        if not os.path.isdir(search_dir):
            continue
        searched_directories.append(search_dir)

        for root, dirs, files in os.walk(search_dir, onerror=scan_errors.append, followlinks=False):
            # Apply exclusions
            dirs[:] = [d for d in dirs if d not in exclusions and not d.startswith('.')]

            # Check directory names
            if query in os.path.basename(root).lower():
                matches.append(root)

            # Check file names
            for f in files:
                if query in f.lower():
                    matches.append(os.path.join(root, f))

            if len(matches) > 50:
                break

            # Timeout to prevent hanging
            if time.time() - start_time > 10.0:
                break

        if len(matches) > 50 or (time.time() - start_time > 10.0):
            break

    if not matches:
        if not searched_directories:
            return "No configured local folders were available to search."
        if time.time() - start_time > 10.0:
            return f"Search reached its 10 second safety limit after searching {', '.join(searched_directories)}; no match was found before stopping."
        if scan_errors:
            return f"Search of {', '.join(searched_directories)} was incomplete; {len(scan_errors)} folder(s) could not be accessed, so no empty-result claim is available."
        return f"No files found matching '{query}'."

    # Sort: exact matches first, shortest path first
    matches.sort(key=lambda p: (query != os.path.basename(p).lower(), len(p)))

    _search_cache[cache_key] = matches
    return "Matches found:\n" + "\n".join(f"- {m}" for m in matches[:20])

def search_files(directory: str, query: str) -> str:
    """Search one explicitly requested directory and distinguish missing from empty."""
    try:
        root = resolve_user_path(directory)
        if not os.path.isdir(root):
            return f"Directory does not exist or is not accessible: '{root}'. No search was reported as empty."
        needle = str(query).lower()
        matches, inaccessible, visited = [], [], 0
        started = time.monotonic()
        for current, dirs, files in os.walk(root, onerror=inaccessible.append, followlinks=False):
            dirs[:] = [name for name in dirs if not os.path.islink(os.path.join(current, name))]
            visited += 1
            for name in files:
                if needle in name.lower():
                    matches.append(os.path.join(current, name))
                    if len(matches) >= 500:
                        return "Search result (capped at 500 matches):\n" + "\n".join(f"- {item}" for item in matches)
            if time.monotonic() - started > 8.0:
                return f"Search stopped at the 8 second safety limit after inspecting {visited} folders; {len(matches)} matches found."
        if matches:
            result = f"Matches found in '{root}':\n" + "\n".join(f"- {item}" for item in matches)
            if inaccessible:
                result += f"\nSearch incomplete: {len(inaccessible)} folder(s) could not be accessed."
            return result
        if inaccessible:
            return f"Search of '{root}' was incomplete: {len(inaccessible)} folder(s) could not be accessed, so no empty-result claim is available."
        return f"Search completed in '{root}': no files matched '{query}'."
    except PermissionError as exc:
        return f"Permission denied while searching '{directory}': {exc}"
    except OSError as exc:
        return f"Search failed for '{directory}': {exc}"


def rename_file(old_path: str, new_path: str) -> str:
    """Renames a file or folder."""
    try:
        old_path, new_path = validate_writable_target_path(old_path), validate_writable_target_path(new_path)
        os.rename(old_path, new_path)
        if not os.path.exists(new_path):
            return f"Rename ran but verification failed for '{new_path}'."
        return f"Successfully renamed '{old_path}' to '{new_path}'."
    except Exception as e:
        return f"Failed to rename: {e}"


def move_file(source: str, destination: str) -> str:
    """Moves a file or folder to a new location."""
    try:
        source, destination = validate_writable_target_path(source), validate_writable_target_path(destination)
        shutil.move(source, destination)
        if os.path.exists(source) or not os.path.exists(destination):
            return f"Move ran but verification failed for '{destination}'."
        return f"Successfully moved '{source}' to '{destination}'."
    except Exception as e:
        return f"Failed to move: {e}"


def copy_file(source: str, destination: str) -> str:
    """Copies a file to a new location."""
    try:
        source, destination = resolve_user_path(source), validate_writable_target_path(destination)
        if os.path.isdir(source):
            shutil.copytree(source, destination)
            effective_destination = destination
        else:
            effective_destination = os.path.join(destination, os.path.basename(source)) if os.path.isdir(destination) else destination
            shutil.copy2(source, destination)
        if not os.path.exists(effective_destination):
            return f"Copy ran but verification failed for '{effective_destination}'."
        if os.path.isfile(source) and os.path.getsize(source) != os.path.getsize(effective_destination):
            return f"Copy ran but file size verification failed for '{effective_destination}'."
        return f"Successfully copied '{source}' to '{effective_destination}'."
    except Exception as e:
        return f"Failed to copy: {e}"


def delete_file(path: str) -> str:
    """Deletes a file."""
    try:
        path = validate_writable_target_path(path)
        os.remove(path)
        if os.path.exists(path):
            return f"Delete ran but verification failed for '{path}'."
        return f"Successfully deleted file '{path}'."
    except Exception as e:
        return f"Failed to delete file: {e}"


def delete_folder(path: str) -> str:
    """Deletes a folder and all its contents."""
    try:
        path = validate_writable_target_path(path)
        if not os.path.isdir(path):
            return f"Folder does not exist: '{path}'."
        shutil.rmtree(path)
        if os.path.exists(path):
            return f"Delete ran but verification failed for '{path}'."
        return f"Successfully deleted folder '{path}'."
    except Exception as e:
        return f"Failed to delete folder: {e}"


def check_file_exists(path: str) -> str:
    """Checks if a file or directory exists."""
    try:
        path = resolve_user_path(path)
        exists = os.path.exists(path)
        is_file = os.path.isfile(path)
        is_dir = os.path.isdir(path)
        if exists:
            type_str = "File" if is_file else ("Directory" if is_dir else "Unknown")
            return f"True: {type_str} exists at '{path}'."
        return f"False: Path '{path}' does not exist."
    except Exception as e:
        return f"Failed to check existence: {e}"


def get_file_info(path: str) -> str:
    """Gets basic metadata about a file or directory."""
    try:
        path = resolve_user_path(path)
        if not os.path.exists(path):
            return f"Path '{path}' does not exist."

        stats = os.stat(path)
        size_mb = stats.st_size / (1024**2)
        created = datetime.fromtimestamp(stats.st_ctime).strftime('%Y-%m-%d %H:%M:%S')
        modified = datetime.fromtimestamp(stats.st_mtime).strftime('%Y-%m-%d %H:%M:%S')
        is_dir = os.path.isdir(path)

        info = (
            f"Path: {path}\n"
            f"Type: {'Directory' if is_dir else 'File'}\n"
            f"Size: {size_mb:.2f} MB\n"
            f"Created: {created}\n"
            f"Modified: {modified}\n"
        )
        return info
    except Exception as e:
        return f"Failed to get file info: {e}"


def _format_bytes_compact(num_bytes: int) -> str:
    value = float(max(0, int(num_bytes or 0)))
    for unit in ("B", "KB", "MB", "GB", "TB"):
        if value < 1024 or unit == "TB":
            return f"{int(value)} B" if unit == "B" else f"{value:.1f} {unit}"
        value /= 1024
    return "0 B"


def browse_folder(path: str = "Desktop", sort_by: str = "name", limit: int = 50) -> str:
    """List subfolders and files with sizes and modified timestamps across any readable local drive/folder."""
    import json
    try:
        resolved = resolve_user_path(path)
        if not os.path.exists(resolved):
            return json.dumps({
                "success": False,
                "operation": "browse_folder",
                "path": resolved,
                "message": f"Folder does not exist: {resolved}",
            }, ensure_ascii=False)
        if not os.path.isdir(resolved):
            return json.dumps({
                "success": False,
                "operation": "browse_folder",
                "path": resolved,
                "message": f"Path is a file, not a folder: {resolved}",
            }, ensure_ascii=False)

        sort_key = str(sort_by or "name").strip().lower()
        if sort_key not in {"name", "size", "modified"}:
            sort_key = "name"
        cap = max(1, min(int(limit or 50), 200))

        folders = []
        files = []
        inaccessible = 0
        with os.scandir(resolved) as it:
            for entry in it:
                try:
                    stat = entry.stat(follow_symlinks=False)
                    mod_iso = datetime.fromtimestamp(stat.st_mtime).strftime("%Y-%m-%d %H:%M")
                    if entry.is_dir(follow_symlinks=False):
                        folders.append({
                            "name": entry.name,
                            "path": entry.path,
                            "type": "folder",
                            "size_bytes": 0,
                            "modified": mod_iso,
                            "_mtime": float(stat.st_mtime),
                        })
                    else:
                        files.append({
                            "name": entry.name,
                            "path": entry.path,
                            "type": "file",
                            "size_bytes": int(stat.st_size),
                            "modified": mod_iso,
                            "_mtime": float(stat.st_mtime),
                        })
                except (OSError, PermissionError):
                    inaccessible += 1

        if sort_key == "size":
            folders.sort(key=lambda x: x["name"].lower())
            files.sort(key=lambda x: (-x["size_bytes"], x["name"].lower()))
        elif sort_key == "modified":
            folders.sort(key=lambda x: -x["_mtime"])
            files.sort(key=lambda x: -x["_mtime"])
        else:
            folders.sort(key=lambda x: x["name"].lower())
            files.sort(key=lambda x: x["name"].lower())

        combined = (folders + files)[:cap]
        for row in combined:
            row.pop("_mtime", None)
        out_folders = [{k: v for k, v in r.items() if k != "_mtime"} for r in folders[:cap]]
        out_files = [{k: v for k, v in r.items() if k != "_mtime"} for r in files[:cap]]

        lines = [f"**Folder:** `{resolved}` ({len(folders)} folder(s), {len(files)} file(s))"]
        for item in combined[:30]:
            if item["type"] == "folder":
                lines.append(f"- 📁 `{item['name']}` ({item['modified']})")
            else:
                lines.append(f"- 📄 `{item['name']}` — {_format_bytes_compact(item['size_bytes'])} ({item['modified']})")
        truncated = (len(folders) + len(files)) > cap
        if truncated:
            lines.append(f"Showing first {len(combined)} of {len(folders) + len(files)} items.")
        if inaccessible:
            lines.append(f"({inaccessible} inaccessible entries skipped.)")

        return json.dumps({
            "success": True,
            "operation": "browse_folder",
            "path": resolved,
            "primary_path": resolved,
            "folder_path": resolved,
            "folders": out_folders,
            "files": out_files,
            "items": combined,
            "total_folders": len(folders),
            "total_files": len(files),
            "count": len(folders) + len(files),
            "truncated": truncated,
            "summary": "\n".join(lines),
        }, ensure_ascii=False)
    except Exception as exc:
        return json.dumps({
            "success": False,
            "operation": "browse_folder",
            "message": str(exc),
        }, ensure_ascii=False)


_SEARCH_SKIP_DIRS = frozenset({
    "$recycle.bin", "system volume information", "windows", "program files",
    "program files (x86)", "programdata", "winsxs", "node_modules", ".git",
    ".venv", "__pycache__", ".mypy_cache", ".pytest_cache",
})


def _is_sensitive_search_name(name: str) -> bool:
    low = str(name or "").lower()
    return low == ".env" or low.startswith(".env.") or low in {"id_rsa", "id_ed25519", "credentials.json"}


def search_files_anywhere(query: str, root: str = "all", max_results: int = 30) -> str:
    """Fast bounded filename search across all user folders/non-system drives or a target root."""
    import fnmatch
    import json
    import time

    clean_query = str(query or "").strip()
    if not clean_query:
        return json.dumps({"success": False, "operation": "search_files_anywhere", "message": "A search query is required."}, ensure_ascii=False)

    cap = max(1, min(int(max_results or 30), 100))
    has_wildcard = any(ch in clean_query for ch in ("*", "?"))
    q_low = clean_query.lower()
    started = time.monotonic()
    deadline = started + 4.5

    search_roots = []
    if str(root or "all").strip().lower() in {"all", "*", ""}:
        for folder in ("Desktop", "Downloads", "Documents", "Pictures", "Videos", "Music"):
            p = _known_user_folder(folder)
            if os.path.isdir(p):
                search_roots.append(p)
        if os.name == "nt":
            sys_drive = (os.environ.get("SystemDrive", "C:") or "C:").rstrip("\\/").upper()
            for ch in "DEFGHIJKLMNOPQRSTUVWXYZ":
                cand = f"{ch}:\\"
                if f"{ch}:" != sys_drive and os.path.isdir(cand):
                    search_roots.append(cand)
    else:
        resolved = resolve_user_path(root)
        if not os.path.exists(resolved):
            return json.dumps({"success": False, "operation": "search_files_anywhere", "message": f"Search root does not exist: {resolved}"}, ensure_ascii=False)
        search_roots.append(resolved)

    matches = []
    seen = set()
    truncated = False
    max_entries = 25000
    visited = 0

    for root_dir in search_roots:
        stack = [root_dir]
        while stack:
            if time.monotonic() >= deadline or visited >= max_entries or len(matches) >= cap:
                truncated = True
                break
            cur = stack.pop()
            try:
                with os.scandir(cur) as it:
                    for entry in it:
                        visited += 1
                        if time.monotonic() >= deadline or visited >= max_entries:
                            truncated = True
                            break
                        if _is_sensitive_search_name(entry.name):
                            continue
                        try:
                            if entry.is_symlink():
                                continue
                            name_low = entry.name.lower()
                            matched = fnmatch.fnmatch(name_low, q_low) if has_wildcard else (q_low in name_low)
                            if entry.is_dir(follow_symlinks=False):
                                if name_low in _SEARCH_SKIP_DIRS:
                                    continue
                                if matched:
                                    norm = os.path.normcase(os.path.abspath(entry.path))
                                    if norm not in seen:
                                        seen.add(norm)
                                        matches.append({"name": entry.name, "path": entry.path, "type": "folder", "size_bytes": 0})
                                stack.append(entry.path)
                            elif matched:
                                norm = os.path.normcase(os.path.abspath(entry.path))
                                if norm not in seen:
                                    seen.add(norm)
                                    size = int(entry.stat(follow_symlinks=False).st_size)
                                    matches.append({"name": entry.name, "path": entry.path, "type": "file", "size_bytes": size})
                        except (OSError, PermissionError):
                            continue
                        if len(matches) >= cap:
                            truncated = True
                            break
            except (OSError, PermissionError):
                continue
        if len(matches) >= cap or time.monotonic() >= deadline:
            break

    lines = [f"Found {len(matches)} match(es) for `{clean_query}`:"]
    for idx, m in enumerate(matches[:20], 1):
        detail = "folder" if m["type"] == "folder" else _format_bytes_compact(m["size_bytes"])
        lines.append(f"{idx}. `{m['name']}` ({detail}) — `{m['path']}`")
    if not matches:
        lines = [f"No matches found for `{clean_query}`."]

    return json.dumps({
        "success": True,
        "operation": "search_files_anywhere",
        "query": clean_query,
        "root": root,
        "primary_path": matches[0]["path"] if len(matches) == 1 else (search_roots[0] if len(search_roots) == 1 else ""),
        "matches": matches,
        "count": len(matches),
        "truncated": truncated,
        "elapsed_seconds": round(time.monotonic() - started, 3),
        "summary": "\n".join(lines),
    }, ensure_ascii=False)


def zip_path(source: str, destination: str = "") -> str:
    """Create a zip archive from a file or folder safely (blocks protected paths)."""
    import json
    import zipfile
    try:
        src = resolve_user_path(source)
        if not os.path.exists(src):
            return json.dumps({"success": False, "operation": "zip_path", "message": f"Source does not exist: {src}"}, ensure_ascii=False)
        dest_raw = destination.strip() if str(destination or "").strip() else (src.rstrip("\\/") + ".zip")
        dest = validate_writable_target_path(dest_raw)
        if os.path.isdir(dest):
            dest = os.path.join(dest, os.path.basename(src.rstrip("\\/")) + ".zip")
        elif not dest.lower().endswith(".zip"):
            dest += ".zip"
        dest = validate_writable_target_path(dest)
        os.makedirs(os.path.dirname(dest), exist_ok=True)

        file_count = 0
        with zipfile.ZipFile(dest, "w", compression=zipfile.ZIP_DEFLATED) as zf:
            if os.path.isfile(src):
                zf.write(src, arcname=os.path.basename(src))
                file_count = 1
            else:
                base_parent = os.path.dirname(src.rstrip("\\/"))
                for dirpath, _dirs, filenames in os.walk(src):
                    for fn in filenames:
                        full = os.path.join(dirpath, fn)
                        rel = os.path.relpath(full, base_parent)
                        zf.write(full, arcname=rel)
                        file_count += 1

        return json.dumps({
            "success": True,
            "operation": "zip_path",
            "source": src,
            "destination": dest,
            "primary_path": dest,
            "file_count": file_count,
            "summary": f"Created zip archive `{dest}` with {file_count} file(s).",
        }, ensure_ascii=False)
    except Exception as exc:
        return json.dumps({"success": False, "operation": "zip_path", "message": str(exc)}, ensure_ascii=False)


def unzip_archive(archive_path: str, destination: str = "") -> str:
    """Extract a zip archive safely with Zip-Slip path traversal protection."""
    import json
    import zipfile
    try:
        src = resolve_user_path(archive_path)
        if not os.path.isfile(src):
            return json.dumps({"success": False, "operation": "unzip_archive", "message": f"Archive does not exist: {src}"}, ensure_ascii=False)
        dest_raw = destination.strip() if str(destination or "").strip() else os.path.splitext(src)[0]
        dest = validate_writable_target_path(dest_raw)
        dest_abs = os.path.normcase(os.path.abspath(dest)).rstrip("\\/")

        with zipfile.ZipFile(src, "r") as zf:
            members = zf.infolist()
            # Validate every archive member BEFORE writing anything to disk
            for info in members:
                name = info.filename.replace("\\", "/")
                if name.startswith("/") or (len(name) >= 2 and name[1] == ":"):
                    raise ValueError(f"Blocked unsafe absolute path in archive: {info.filename}")
                if ".." in re.split(r"[\\/]", info.filename):
                    raise ValueError(f"Blocked Zip-Slip path traversal in archive: {info.filename}")
                target_norm = os.path.normcase(os.path.abspath(os.path.join(dest, info.filename))).rstrip("\\/")
                if target_norm != dest_abs and not target_norm.startswith(dest_abs + os.sep):
                    raise ValueError(f"Blocked archive entry escaping destination: {info.filename}")

            os.makedirs(dest, exist_ok=True)
            zf.extractall(dest)
            extracted = sum(1 for m in members if not m.is_dir())

        return json.dumps({
            "success": True,
            "operation": "unzip_archive",
            "archive_path": src,
            "destination": dest,
            "primary_path": dest,
            "folder_path": dest,
            "extracted_count": extracted,
            "summary": f"Extracted {extracted} file(s) from `{os.path.basename(src)}` into `{dest}`.",
        }, ensure_ascii=False)
    except Exception as exc:
        return json.dumps({"success": False, "operation": "unzip_archive", "message": str(exc)}, ensure_ascii=False)


_CATEGORY_SKIP_DIRS = _SEARCH_SKIP_DIRS | frozenset({
    "appdata",
    "venv",
    "echo_runtime",
    "models",
    "llama_cpp",
    "$windows.~bt",
    "recovery",
    "msocache",
})

_FILE_CATEGORIES = {
    "movies": {
        "extensions": frozenset({".mp4", ".mkv", ".avi", ".mov", ".wmv", ".webm", ".flv", ".m4v"}),
        "default_min_bytes": 100 * 1024 * 1024,
        "label": "movies",
    },
    "videos": {
        "extensions": frozenset({".mp4", ".mkv", ".avi", ".mov", ".wmv", ".webm", ".flv", ".m4v"}),
        "default_min_bytes": 1 * 1024 * 1024,
        "label": "videos",
    },
    "music": {
        "extensions": frozenset({".mp3", ".flac", ".wav", ".aac", ".m4a", ".ogg", ".wma"}),
        "default_min_bytes": 0,
        "label": "music/audio files",
    },
    "photos": {
        "extensions": frozenset({".jpg", ".jpeg", ".png", ".webp", ".heic", ".bmp", ".gif"}),
        "default_min_bytes": 0,
        "label": "photos/images",
    },
    "pdfs": {
        "extensions": frozenset({".pdf"}),
        "default_min_bytes": 0,
        "label": "PDF files",
    },
    "documents": {
        "extensions": frozenset({".pdf", ".docx", ".doc", ".xlsx", ".pptx", ".txt", ".md"}),
        "default_min_bytes": 0,
        "label": "documents",
    },
    "installers": {
        "extensions": frozenset({".exe", ".msi", ".msix", ".zip", ".rar", ".7z"}),
        "default_min_bytes": 0,
        "label": "installers/archives",
    },
}

_CATEGORY_ALIASES = {
    "movie": "movies",
    "movies": "movies",
    "film": "movies",
    "films": "movies",
    "video": "videos",
    "videos": "videos",
    "clip": "videos",
    "clips": "videos",
    "screen recording": "videos",
    "screen recordings": "videos",
    "recording": "videos",
    "recordings": "videos",
    "music": "music",
    "song": "music",
    "songs": "music",
    "audio": "music",
    "track": "music",
    "tracks": "music",
    "photo": "photos",
    "photos": "photos",
    "image": "photos",
    "images": "photos",
    "picture": "photos",
    "pictures": "photos",
    "pic": "photos",
    "pics": "photos",
    "screenshot": "photos",
    "screenshots": "photos",
    "pdf": "pdfs",
    "pdfs": "pdfs",
    "document": "documents",
    "documents": "documents",
    "doc": "documents",
    "docs": "documents",
    "installer": "installers",
    "installers": "installers",
    "setup": "installers",
    "setups": "installers",
    "apps": "installers",
}


def _normalize_file_category(category: str) -> str:
    raw = " ".join(str(category or "").strip().lower().split())
    return _CATEGORY_ALIASES.get(raw, raw)


def _get_category_scan_roots(scope: str = "all", *, deep: bool = False) -> tuple[str, list[str]]:
    raw = str(scope or "all").strip().strip('"\'')
    low = raw.lower()
    if low in {"", "all", "*", "laptop", "my laptop", "pc", "my pc", "this pc", "computer"}:
        roots: list[str] = []
        # 1. Secondary local data drives FIRST (D:\, E:\, etc.) so phone sync folders never starve D:\
        if os.name == "nt":
            sys_drive = (os.environ.get("SystemDrive", "C:") or "C:").rstrip("\\/").upper()
            mounted: list[str] = []
            try:
                import psutil
                for part in psutil.disk_partitions(all=False):
                    opts = str(getattr(part, "opts", "") or "").lower()
                    if "cdrom" in opts:
                        continue
                    mp = str(getattr(part, "mountpoint", "") or "")
                    if mp and mp.rstrip("\\/").upper() != sys_drive and os.path.isdir(mp):
                        mounted.append(mp)
            except Exception:
                mounted = []
            if not mounted:
                for ch in "DEFGHIJKLMNOPQRSTUVWXYZ":
                    cand = f"{ch}:\\"
                    if f"{ch}:" != sys_drive and os.path.isdir(cand):
                        mounted.append(cand)
            roots.extend(mounted)

        # 2. Primary user libraries under ~ (skipping AppData & CrossDevice here)
        home = os.path.expanduser("~")
        if home and os.path.isdir(home):
            seen_roots = {os.path.normcase(os.path.abspath(r)) for r in roots}
            for lib in ("Videos", "Downloads", "Desktop", "Documents", "Music", "Pictures"):
                cand = os.path.join(home, lib)
                norm = os.path.normcase(os.path.abspath(cand))
                if os.path.isdir(cand) and norm not in seen_roots:
                    seen_roots.add(norm)
                    roots.append(cand)
            # Remaining custom non-system subfolders under ~ (defer CrossDevice to end)
            try:
                with os.scandir(home) as it:
                    for entry in it:
                        if not entry.is_dir(follow_symlinks=False):
                            continue
                        nlow = entry.name.lower()
                        if nlow.startswith(".") or nlow in _CATEGORY_SKIP_DIRS or nlow == "crossdevice":
                            continue
                        norm = os.path.normcase(os.path.abspath(entry.path))
                        if norm not in seen_roots:
                            seen_roots.add(norm)
                            roots.append(entry.path)
            except OSError:
                pass
            # 3. Deferred synced phone storage ONLY on deep=True (at the very end)
            if deep:
                cd_path = os.path.join(home, "CrossDevice")
                if os.path.isdir(cd_path):
                    roots.append(cd_path)
        elif os.path.isdir(r"C:\Users"):
            roots.append(r"C:\Users")
        return "This PC", roots

    m_drv = re.fullmatch(r"([a-z])(?:\s*:?\s*(?:\\|drive))?", low, re.I)
    if m_drv:
        drv = f"{m_drv.group(1).upper()}:\\"
        return f"{m_drv.group(1).upper()}:", ([drv] if os.path.isdir(drv) else [])

    resolved = resolve_user_path(raw)
    return resolved, ([resolved] if os.path.isdir(resolved) else [])


_MOVIE_NOISE_NAME_RE = re.compile(
    r"^(?:VID-\d{8}-WA|WhatsApp Video|Screenrecording_|Screen_Recording|Screen Recording|PXL_|IMG_|MOV_)",
    re.I,
)
_MOVIE_NOISE_DIRS = frozenset({
    "whatsapp",
    "screenshots",
    "screen recordings",
    "camera",
    "dcim",
})


def _compact_parent_folder(file_path: str) -> str:
    parent = os.path.dirname(str(file_path or "").strip())
    if not parent:
        return ""
    if len(parent) <= 52:
        return parent
    parts = [p for p in re.split(r"[\\/]+", parent) if p]
    if len(parts) <= 3:
        return parent
    head = parts[0] + (os.sep if len(parts[0]) == 2 and parts[0].endswith(":") else "")
    return f"{head}...{os.sep}{os.sep.join(parts[-2:])}"


def _is_non_movie_capture(entry_name: str, entry_path: str) -> bool:
    if _MOVIE_NOISE_NAME_RE.match(str(entry_name or "")):
        return True
    parent = os.path.dirname(str(entry_path or ""))
    for seg in re.split(r"[\\/]+", parent):
        if seg and seg.strip().lower() in _MOVIE_NOISE_DIRS:
            return True
    return False


def scan_user_files_by_category(
    category: str,
    scope: str = "all",
    max_results: int = 50,
    min_size_mb: Optional[float] = None,
    deep: bool = False,
) -> str:
    """Scan local user drives/folders cleanly by everyday file category (movies, music, photos, pdfs, etc.)."""
    import json
    import time
    from datetime import datetime

    norm_cat = _normalize_file_category(category)
    spec = _FILE_CATEGORIES.get(norm_cat)
    if not spec:
        supported = ", ".join(sorted(_FILE_CATEGORIES.keys()))
        return json.dumps({
            "success": False,
            "operation": "scan_user_files_by_category",
            "message": f"Unknown file category '{category}'. Supported categories: {supported}.",
        }, ensure_ascii=False)

    deep_mode = bool(deep)
    try:
        scope_label, roots = _get_category_scan_roots(scope, deep=deep_mode)
    except TypeError:
        # Backward compatibility when tests monkeypatch 1-arg _get_category_scan_roots(scope)
        scope_label, roots = _get_category_scan_roots(scope)

    if not roots:
        return json.dumps({
            "success": False,
            "operation": "scan_user_files_by_category",
            "category": norm_cat,
            "scope": scope_label,
            "message": f"Scan location not found: {scope_label}.",
        }, ensure_ascii=False)

    # Order roots so CrossDevice is always deferred behind real local drives/libraries
    non_cd_roots = [r for r in roots if os.path.basename(r.rstrip("\\/")).lower() != "crossdevice"]
    cd_roots = [r for r in roots if os.path.basename(r.rstrip("\\/")).lower() == "crossdevice"]
    ordered_roots = non_cd_roots + (cd_roots if deep_mode else [])

    exts = spec["extensions"]
    min_bytes = int(float(min_size_mb) * 1024 * 1024) if min_size_mb is not None else int(spec["default_min_bytes"])
    cap = max(1, min(int(max_results or 50), 200))

    started = time.monotonic()
    budget_seconds = 18.0 if deep_mode else 4.0
    deadline = started + budget_seconds
    max_entries = 400_000 if deep_mode else 120_000
    visited = 0
    truncated = False

    matched_items: list[dict] = []
    seen = set()
    total_count = 0
    total_size_bytes = 0
    smaller_skipped_count = 0
    deferred_cd_dirs: list[str] = []

    def _scan_dir_root(root_dir: str, allow_crossdevice: bool):
        nonlocal visited, truncated, total_count, total_size_bytes, smaller_skipped_count
        stack = [root_dir]
        while stack:
            if time.monotonic() >= deadline or visited >= max_entries:
                truncated = True
                break
            cur = stack.pop()
            try:
                with os.scandir(cur) as it:
                    for entry in it:
                        visited += 1
                        if time.monotonic() >= deadline or visited >= max_entries:
                            truncated = True
                            break
                        if _is_sensitive_search_name(entry.name):
                            continue
                        try:
                            if entry.is_symlink():
                                continue
                            name_low = entry.name.lower()
                            if entry.is_dir(follow_symlinks=False):
                                if name_low in _CATEGORY_SKIP_DIRS:
                                    continue
                                if name_low == "crossdevice":
                                    if not allow_crossdevice:
                                        if deep_mode:
                                            deferred_cd_dirs.append(entry.path)
                                        continue
                                stack.append(entry.path)
                                continue
                            _, ext = os.path.splitext(name_low)
                            if ext not in exts:
                                continue
                            norm_path = os.path.normcase(os.path.abspath(entry.path))
                            if norm_path in seen:
                                continue
                            seen.add(norm_path)
                            st = entry.stat(follow_symlinks=False)
                            size_b = int(st.st_size)
                            if size_b < min_bytes:
                                smaller_skipped_count += 1
                                continue
                            if norm_cat == "movies" and _is_non_movie_capture(entry.name, entry.path):
                                continue
                            total_count += 1
                            total_size_bytes += size_b
                            mod_iso = datetime.fromtimestamp(st.st_mtime).strftime("%Y-%m-%d %H:%M")
                            matched_items.append({
                                "name": entry.name,
                                "path": entry.path,
                                "size_mb": round(size_b / (1024 * 1024), 2),
                                "size_bytes": size_b,
                                "modified_at": mod_iso,
                            })
                        except (OSError, PermissionError):
                            continue
            except (OSError, PermissionError):
                continue

    for root_dir in ordered_roots:
        is_explicit_cd = os.path.basename(root_dir.rstrip("\\/")).lower() == "crossdevice"
        _scan_dir_root(root_dir, allow_crossdevice=is_explicit_cd)
        if time.monotonic() >= deadline or visited >= max_entries:
            truncated = True
            break

    if deep_mode and not truncated and deferred_cd_dirs:
        for cd_dir in deferred_cd_dirs:
            _scan_dir_root(cd_dir, allow_crossdevice=True)
            if time.monotonic() >= deadline or visited >= max_entries:
                truncated = True
                break

    matched_items.sort(key=lambda x: x["size_bytes"], reverse=True)
    returned_items = matched_items[:cap]
    total_size_mb = round(total_size_bytes / (1024 * 1024), 2)
    threshold_mb = round(min_bytes / (1024 * 1024), 1)

    thresh_note = f" (>= {int(threshold_mb) if threshold_mb.is_integer() else threshold_mb} MB)" if min_bytes > 0 else ""
    header = (
        f"Found {total_count} {spec['label']}{thresh_note} in {scope_label} "
        f"({_format_bytes_compact(total_size_bytes)} total):"
    )
    lines = [header]
    for idx, item in enumerate(returned_items[:15], 1):
        parent_label = _compact_parent_folder(item["path"])
        loc_suffix = f" — `{parent_label}`" if parent_label else ""
        lines.append(f"{idx}. `{item['name']}` ({_format_bytes_compact(item['size_bytes'])}){loc_suffix}")
    if total_count > 15:
        lines.append(f"...and {total_count - 15} more (say 'list them' or check saved results).")
    if smaller_skipped_count > 0:
        lines.append(f"Excluded {smaller_skipped_count} smaller clip(s) below {int(threshold_mb)} MB.")
    if truncated and not deep_mode:
        lines.append("Quick scan hit the 4s limit — reply 'yes' or say 'run a deeper scan' to search all drives thoroughly.")
    elif truncated:
        lines.append("Deep scan reached its safety bound; results reflect files scanned so far.")

    primary_path = returned_items[0]["path"] if returned_items else (roots[0] if len(roots) == 1 else "")
    folder_path = os.path.dirname(returned_items[0]["path"]) if returned_items else ""

    return json.dumps({
        "success": True,
        "operation": "scan_user_files_by_category",
        "category": norm_cat,
        "scope": scope_label,
        "deep": deep_mode,
        "min_size_mb": threshold_mb,
        "total_count": total_count,
        "count": total_count,
        "total_size_mb": total_size_mb,
        "smaller_skipped_count": smaller_skipped_count,
        "items": returned_items,
        "truncated": truncated,
        "primary_path": primary_path,
        "folder_path": folder_path,
        "elapsed_seconds": round(time.monotonic() - started, 3),
        "summary": "\n".join(lines),
    }, ensure_ascii=False)
