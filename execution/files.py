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


def validate_writable_target_path(path: str) -> str:
    """Resolve a path and block writes/deletions inside protected OS directories."""
    resolved = resolve_user_path(path)
    if is_protected_system_path(resolved):
        raise ValueError(f"Blocked: modifying or creating files inside protected OS directory '{resolved}' is not allowed.")
    return resolved


def resolve_user_path(path: str) -> str:
    """Resolve common Windows user-folder names without guessing paths."""
    if not path:
        raise ValueError("A path is required.")
    raw = os.path.expandvars(os.path.expanduser(str(path).strip().strip('"')))
    if ".." in re.split(r"[\\/]", raw):
        raise ValueError("Parent-directory traversal segments are not allowed.")
    aliases = {
        "desktop": "Desktop", "downloads": "Downloads", "documents": "Documents",
        "pictures": "Pictures", "videos": "Videos", "music": "Music", "home": "",
        "user home": "", "home folder": "",
    }
    normalized = raw.replace("/", os.sep).replace("\\", os.sep)
    lowered = normalized.lower()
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
