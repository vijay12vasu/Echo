"""
File-creation tools available to Echo.

IMPORTANT: these functions are passed directly to Ollama as "tools". The
ollama-python library inspects each function's type hints and docstring
to build the schema the model actually sees — the docstring below is not
just documentation for us, it is the model's only manual for how to call
this function correctly. Keep it accurate.
"""

import os
from datetime import datetime

from docx import Document

from config.constants import GENERATED_FILES_DIR


def create_word_document(filename: str, title: str, content: str) -> str:
    """Create a Word (.docx) document containing a title and body text,
    and open it automatically so the user sees it right away.

    Use this whenever the user asks to create, write, or save a Word
    document, report, or note as a file.

    Args:
        filename: A short name for the file, without any extension
            (for example "meeting_notes"). Do not include a folder path.
        title: Heading text placed at the top of the document.
        content: The body text of the document. Separate paragraphs with
            newline characters.

    Returns:
        The full file path where the document was saved.
    """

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
    """Open a file with whatever application Windows has associated with
    its extension — the same thing that happens when you double-click it
    in File Explorer. This is what makes Echo feel like it's actually
    doing something on the desktop, instead of quietly writing to a
    folder you have to go find yourself.

    os.startfile only exists on Windows. That's acceptable here since
    echoAI already depends on other Windows-only libraries elsewhere
    (pywin32, pygetwindow) — if this project ever needs to run
    cross-platform, this is the one function that would need an
    if/else branch for macOS/Linux.

    Wrapped in try/except on purpose: opening the file for the user is a
    nice-to-have layered on top of the real job (creating the file,
    which already succeeded by the time this runs). A failure here
    shouldn't be treated the same as a failure to create the document.
    """

    try:

        os.startfile(path)

    except Exception as e:

        print(f"Could not auto-open file: {e}")


def _sanitize_filename(filename: str) -> str:
    """Reduce a model-provided filename to a single safe path component.

    filename comes from the LLM, not directly from the user, but it is
    still untrusted input as far as the filesystem is concerned: we never
    let it contain a path separator, so there is no way for it to escape
    GENERATED_FILES_DIR (no "../" traversal, no absolute paths). This is
    a small function, but it is the one line of defense between "the
    model hallucinates a weird filename" and "Echo writes a file
    somewhere it shouldn't."
    """

    allowed = (" ", "_", "-")

    cleaned = "".join(c for c in filename if c.isalnum() or c in allowed).strip()

    if not cleaned:
        cleaned = f"document_{datetime.now().strftime('%Y%m%d_%H%M%S')}"

    return cleaned