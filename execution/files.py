"""
File-creation tools available to Echo.
"""

import os
import shutil
import glob
from datetime import datetime

from docx import Document

from config.constants import GENERATED_FILES_DIR
from brain.ai.groq import GroqModel
from brain.ai.gemini import GeminiModel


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
        with open(path, 'r', encoding='utf-8') as f:
            return f.read()
    except Exception as e:
        return f"Failed to read file: {e}"


def write_file(path: str, content: str, overwrite: bool = False) -> str:
    """Writes content to a file. Requires overwrite=True to overwrite an existing file."""
    if os.path.exists(path) and not overwrite:
        return f"File '{path}' already exists. Pass overwrite=True to overwrite."
    
    try:
        with open(path, 'w', encoding='utf-8') as f:
            f.write(content)
        return f"Successfully wrote to '{path}'."
    except Exception as e:
        return f"Failed to write to file: {e}"


def append_file(path: str, content: str) -> str:
    """Appends content to the end of a file."""
    try:
        with open(path, 'a', encoding='utf-8') as f:
            f.write(content)
        return f"Successfully appended to '{path}'."
    except Exception as e:
        return f"Failed to append to file: {e}"


def create_folder(path: str) -> str:
    """Creates a new directory."""
    try:
        os.makedirs(path, exist_ok=True)
        return f"Successfully created folder '{path}'."
    except Exception as e:
        return f"Failed to create folder: {e}"


def list_directory(path: str) -> str:
    """Lists files and folders in a directory."""
    try:
        items = os.listdir(path)
        if not items:
            return f"Directory '{path}' is empty."
        return f"Contents of '{path}':\n" + "\n".join(f"- {i}" for i in items)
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
    dirs_to_search = [directory] if directory else [
        os.path.expanduser("~/Documents"),
        os.path.expanduser("~/Downloads"),
        os.path.expanduser("~/Desktop"),
        os.path.expanduser("~") # Top level only
    ]
    
    matches = []
    start_time = time.time()
    
    for search_dir in dirs_to_search:
        if not os.path.exists(search_dir): continue
        
        for root, dirs, files in os.walk(search_dir):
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
        return f"No files found matching '{query}'."
        
    # Sort: exact matches first, shortest path first
    matches.sort(key=lambda p: (query != os.path.basename(p).lower(), len(p)))
    
    _search_cache[cache_key] = matches
    return "Matches found:\n" + "\n".join(f"- {m}" for m in matches[:20])

def search_files(directory: str, query: str) -> str:
    """Legacy wrapper for glob search."""
    return search_local_files(query, directory)


def rename_file(old_path: str, new_path: str) -> str:
    """Renames a file or folder."""
    try:
        os.rename(old_path, new_path)
        return f"Successfully renamed '{old_path}' to '{new_path}'."
    except Exception as e:
        return f"Failed to rename: {e}"


def move_file(source: str, destination: str) -> str:
    """Moves a file or folder to a new location."""
    try:
        shutil.move(source, destination)
        return f"Successfully moved '{source}' to '{destination}'."
    except Exception as e:
        return f"Failed to move: {e}"


def copy_file(source: str, destination: str) -> str:
    """Copies a file to a new location."""
    try:
        if os.path.isdir(source):
            shutil.copytree(source, destination)
        else:
            shutil.copy2(source, destination)
        return f"Successfully copied '{source}' to '{destination}'."
    except Exception as e:
        return f"Failed to copy: {e}"


def delete_file(path: str) -> str:
    """Deletes a file."""
    try:
        os.remove(path)
        return f"Successfully deleted file '{path}'."
    except Exception as e:
        return f"Failed to delete file: {e}"


def delete_folder(path: str) -> str:
    """Deletes a folder and all its contents."""
    try:
        shutil.rmtree(path)
        return f"Successfully deleted folder '{path}'."
    except Exception as e:
        return f"Failed to delete folder: {e}"