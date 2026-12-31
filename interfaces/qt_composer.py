"""
interfaces/qt_composer.py

Modern, floating chat composer for the Echo desktop application.
Inspired by clean, minimal dark design aesthetics, crafted with Echo's distinct
charcoal and violet identity.

Features:
- Floating rounded container with subtle border and focus glow
- Plus (+) interaction button with minimal expandable action menu
- Attachment tray with compact removable chips (files, images, screenshots)
- Safe local file validation and context extraction (zero silent cloud leaks)
- Text-only composer with send button state and responsive sizing
"""

import os
import re
from datetime import datetime
from typing import List, Optional

from PySide6.QtCore import Qt, Signal, Slot, QSize, QTimer
from PySide6.QtGui import QIcon, QFont, QAction, QColor, QKeySequence, QShortcut
from PySide6.QtWidgets import (
    QWidget, QFrame, QVBoxLayout, QHBoxLayout, QLabel,
    QLineEdit, QPushButton, QMenu, QFileDialog, QSizePolicy
)


MAX_ATTACHMENT_SIZE_BYTES = 50 * 1024 * 1024  # 50 MB
BLOCKED_EXTENSIONS = {
    ".exe", ".bat", ".cmd", ".ps1", ".vbs", ".msi", ".dll",
    ".com", ".scr", ".pif", ".cpl", ".jar", ".vbe", ".wsf", ".wsh"
}


class Attachment:
    """Represents a validated file or image attached to the composer."""
    def __init__(self, path: str, name: str, kind: str, size_bytes: int):
        self.path = os.path.normpath(path)
        self.name = name
        self.kind = kind  # 'file', 'image', 'screenshot'
        self.size_bytes = size_bytes

    @property
    def formatted_size(self) -> str:
        size = float(self.size_bytes)
        for unit in ("B", "KB", "MB", "GB"):
            if size < 1024 or unit == "GB":
                return f"{size:.1f} {unit}" if unit != "B" else f"{int(size)} B"
            size /= 1024
        return f"{self.size_bytes} B"


def validate_attachment(path: str) -> Attachment:
    """Validates an attachment path for existence, safety, and size."""
    if not path or not os.path.isfile(path):
        raise FileNotFoundError(f"File not found: {path}")

    _, ext = os.path.splitext(path.lower())
    if ext in BLOCKED_EXTENSIONS:
        raise PermissionError(f"Executable file types ({ext}) cannot be attached.")

    size = os.path.getsize(path)
    if size > MAX_ATTACHMENT_SIZE_BYTES:
        raise ValueError(f"File exceeds maximum allowed size of 50 MB.")

    image_exts = {".png", ".jpg", ".jpeg", ".webp", ".bmp", ".gif"}
    kind = "image" if ext in image_exts else "file"
    name = os.path.basename(path)

    return Attachment(path=path, name=name, kind=kind, size_bytes=size)


def extract_attachment_context(attachments: List[Attachment]) -> str:
    """
    Extracts text and metadata locally from attachments to provide genuine
    context for Echo's conversation without executing files or contacting external clouds.
    """
    if not attachments:
        return ""

    context_blocks = ["=== ATTACHMENTS ==="]

    for att in attachments:
        header = f"[Attachment: {att.name} ({att.formatted_size}) - Path: {att.path}]"
        context_blocks.append(header)

        # 1. Text / Code / Script files
        text_exts = {
            ".txt", ".md", ".py", ".json", ".csv", ".log", ".yaml", ".yml",
            ".html", ".css", ".js", ".ts", ".xml", ".ini", ".cfg", ".toml", ".sql"
        }
        _, ext = os.path.splitext(att.name.lower())

        if ext in text_exts:
            try:
                with open(att.path, "r", encoding="utf-8", errors="replace") as f:
                    content = f.read(50000)  # Max 50KB text
                context_blocks.append(f"Content:\n```\n{content}\n```\n")
            except Exception as exc:
                context_blocks.append(f"(Could not read text content: {exc})\n")

        # 2. Microsoft Word Document
        elif ext == ".docx":
            try:
                from docx import Document
                doc = Document(att.path)
                paragraphs = [p.text for p in doc.paragraphs if p.text.strip()]
                preview = "\n".join(paragraphs)[:50000]
                context_blocks.append(f"Document Text:\n```\n{preview}\n```\n")
            except Exception as exc:
                context_blocks.append(f"(Could not extract docx text: {exc})\n")

        # 3. PDF Document
        elif ext == ".pdf":
            try:
                import fitz
                text_pages = []
                with fitz.open(att.path) as doc:
                    for i in range(min(len(doc), 10)):  # Up to first 10 pages
                        page_text = doc[i].get_text()
                        if page_text.strip():
                            text_pages.append(f"--- Page {i + 1} ---\n{page_text}")
                preview = "\n".join(text_pages)[:50000]
                context_blocks.append(f"PDF Content:\n```\n{preview}\n```\n")
            except Exception as exc:
                context_blocks.append(f"(Could not extract PDF text: {exc})\n")

        # 4. Images & Screenshots
        elif att.kind in ("image", "screenshot"):
            try:
                from PIL import Image
                with Image.open(att.path) as img:
                    w, h = img.size
                    mode = img.mode
                context_blocks.append(
                    f"Image Details: {w}x{h} px, Color mode: {mode}, Stored locally.\n"
                )
            except Exception:
                context_blocks.append("Image Details: Stored locally on device.\n")

    return "\n".join(context_blocks)


class AttachmentChip(QFrame):
    """Compact removable chip representing an attached file, image, or screenshot."""

    removed = Signal(object)

    def __init__(self, attachment: Attachment, parent: Optional[QWidget] = None):
        super().__init__(parent)
        self.attachment = attachment

        self.setObjectName("attachmentChip")
        self.setStyleSheet("""
            QFrame#attachmentChip {
                background-color: rgba(255, 255, 255, 0.08);
                border: 1px solid rgba(255, 255, 255, 0.12);
                border-radius: 8px;
            }
            QFrame#attachmentChip:hover {
                background-color: rgba(255, 255, 255, 0.12);
                border: 1px solid rgba(123, 92, 255, 0.4);
            }
        """)

        layout = QHBoxLayout(self)
        layout.setContentsMargins(8, 3, 6, 3)
        layout.setSpacing(6)

        # Icon based on kind
        icons = {
            "screenshot": "📸",
            "image": "🖼️",
            "file": "📄"
        }
        icon_str = icons.get(attachment.kind, "📎")
        icon_label = QLabel(icon_str)
        icon_label.setStyleSheet("font-size: 11px; background: transparent;")

        # Display name (truncated)
        display_name = attachment.name
        if len(display_name) > 18:
            display_name = display_name[:15] + "..."
        name_label = QLabel(display_name)
        name_label.setStyleSheet("color: #f4f4f5; font-size: 11px; font-weight: 500; background: transparent;")
        self.setToolTip(f"{attachment.name} ({attachment.formatted_size})\n{attachment.path}")

        # Size badge
        size_label = QLabel(attachment.formatted_size)
        size_label.setStyleSheet("color: #a1a1aa; font-size: 10px; background: transparent;")

        # Close / Remove button
        remove_btn = QPushButton("✕")
        remove_btn.setFixedSize(16, 16)
        remove_btn.setCursor(Qt.PointingHandCursor)
        remove_btn.setStyleSheet("""
            QPushButton {
                background: transparent;
                border: none;
                color: #a1a1aa;
                font-size: 11px;
                font-weight: bold;
                padding: 0;
            }
            QPushButton:hover {
                color: #ef4444;
            }
        """)
        remove_btn.clicked.connect(lambda: self.removed.emit(self.attachment))

        layout.addWidget(icon_label)
        layout.addWidget(name_label)
        layout.addWidget(size_label)
        layout.addWidget(remove_btn)


class AttachmentTray(QWidget):
    """Horizontal tray holding active attachment chips inside the composer."""

    attachments_changed = Signal()

    def __init__(self, parent: Optional[QWidget] = None):
        super().__init__(parent)
        self._attachments: List[Attachment] = []

        self.layout = QHBoxLayout(self)
        self.layout.setContentsMargins(4, 4, 4, 4)
        self.layout.setSpacing(6)
        self.layout.setAlignment(Qt.AlignLeft)
        self.hide()

    @property
    def attachments(self) -> List[Attachment]:
        return list(self._attachments)

    def add(self, attachment: Attachment):
        # Prevent duplicates
        if any(a.path == attachment.path for a in self._attachments):
            return

        self._attachments.append(attachment)
        chip = AttachmentChip(attachment, self)
        chip.removed.connect(self.remove)
        self.layout.addWidget(chip)
        self.show()
        self.attachments_changed.emit()

    def remove(self, attachment: Attachment):
        self._attachments = [a for a in self._attachments if a.path != attachment.path]
        for i in range(self.layout.count() - 1, -1, -1):
            item = self.layout.itemAt(i)
            widget = item.widget() if item else None
            if isinstance(widget, AttachmentChip) and widget.attachment.path == attachment.path:
                self.layout.takeAt(i)
                widget.deleteLater()
                break

        if not self._attachments:
            self.hide()
        self.attachments_changed.emit()

    def clear(self):
        self._attachments.clear()
        for i in range(self.layout.count() - 1, -1, -1):
            item = self.layout.takeAt(i)
            if item.widget():
                item.widget().deleteLater()
        self.hide()
        self.attachments_changed.emit()

    def has_attachments(self) -> bool:
        return bool(self._attachments)


class _HistoryLineEdit(QLineEdit):
    """QLineEdit supporting Up-arrow empty-input recall and Down-arrow reset."""

    def __init__(self, on_up, on_down, parent: Optional[QWidget] = None):
        super().__init__(parent)
        self._on_up = on_up
        self._on_down = on_down

    def keyPressEvent(self, event):
        if event.key() == Qt.Key_Up and callable(self._on_up) and self._on_up():
            event.accept()
            return
        if event.key() == Qt.Key_Down and callable(self._on_down) and self._on_down():
            event.accept()
            return
        super().keyPressEvent(event)


class ChatComposer(QFrame):
    """
    Modern floating chat input composer for Echo.
    Encapsulates:
    - Compact WhatsApp-style Reply quote strip (hidden unless replying to a bubble)
    - Plus (+) button with expandable interactions menu
    - Attachment tray with chips
    - Input text line with Up-arrow quick recall
    - Dynamic send button
    """

    message_submitted = Signal(str, list)  # Emits (user_text, attachments_list)
    user_typing = Signal(bool)
    composer_resized = Signal()

    def __init__(self, parent: Optional[QWidget] = None):
        super().__init__(parent)
        self._history: List[str] = []
        self._history_idx: int = -1
        self._quote_sender: str = ""
        self._quote_text: str = ""
        self._pending_submitted_quote: Optional[tuple] = None
        self._init_ui()

    def _init_ui(self):
        self.setObjectName("chatComposer")
        self._apply_normal_style()

        main_layout = QVBoxLayout(self)
        main_layout.setContentsMargins(8, 6, 8, 6)
        main_layout.setSpacing(4)

        # 0. Compact Quote-Reply Preview Strip (hidden at rest)
        self.quote_bar = QFrame(self)
        self.quote_bar.setObjectName("quotePreviewBar")
        self.quote_bar.setStyleSheet("""
            QFrame#quotePreviewBar {
                background-color: rgba(123, 92, 255, 0.14);
                border-left: 2px solid #7b5cff;
                border-radius: 8px;
            }
        """)
        q_layout = QHBoxLayout(self.quote_bar)
        q_layout.setContentsMargins(8, 3, 6, 3)
        q_layout.setSpacing(6)
        self.quote_label = QLabel("")
        self.quote_label.setStyleSheet("color: #d4d4d8; font-size: 11px; background: transparent;")
        self.quote_label.setWordWrap(False)
        q_layout.addWidget(self.quote_label, 1)
        self.quote_close_btn = QPushButton("✕")
        self.quote_close_btn.setFixedSize(18, 18)
        self.quote_close_btn.setCursor(Qt.PointingHandCursor)
        self.quote_close_btn.setToolTip("Clear reply quote")
        self.quote_close_btn.setStyleSheet("""
            QPushButton {
                background: transparent;
                color: #a1a1aa;
                border: none;
                border-radius: 9px;
                font-size: 10px;
            }
            QPushButton:hover {
                background-color: rgba(255, 255, 255, 0.12);
                color: #ffffff;
            }
        """)
        self.quote_close_btn.clicked.connect(self.clear_reply_quote)
        q_layout.addWidget(self.quote_close_btn)
        self.quote_bar.hide()
        main_layout.addWidget(self.quote_bar)

        # 1. Attachment Tray (top row, hidden when empty)
        self.tray = AttachmentTray(self)
        self.tray.attachments_changed.connect(self._on_attachments_updated)
        main_layout.addWidget(self.tray)

        # 2. Bottom Row: Plus Button, Text Input, Send Button
        input_row = QHBoxLayout()
        input_row.setContentsMargins(0, 0, 0, 0)
        input_row.setSpacing(6)

        # Plus (+) Button
        self.plus_btn = QPushButton("+")
        self.plus_btn.setFixedSize(30, 30)
        self.plus_btn.setCursor(Qt.PointingHandCursor)
        self.plus_btn.setToolTip("Additional interactions")
        self.plus_btn.setStyleSheet("""
            QPushButton {
                background: transparent;
                color: #a1a1aa;
                border: none;
                border-radius: 15px;
                font-size: 19px;
                font-weight: 300;
                line-height: 1;
            }
            QPushButton:hover {
                background-color: rgba(255, 255, 255, 0.09);
                color: #ffffff;
            }
            QPushButton:pressed {
                background-color: rgba(123, 92, 255, 0.25);
                color: #c4b5fd;
            }
        """)
        self.plus_btn.clicked.connect(self._open_plus_menu)
        input_row.addWidget(self.plus_btn)

        # Text Input Field with Up/Down quick recall
        self.input_field = _HistoryLineEdit(self._recall_previous, self._recall_next, self)
        self.input_field.setPlaceholderText("Talk to Echo...")
        self.input_field.setStyleSheet("""
            QLineEdit {
                background: transparent;
                border: none;
                color: #f4f4f5;
                font-family: 'Segoe UI', system-ui, -apple-system;
                font-size: 13.5px;
                padding: 4px 6px;
                selection-background-color: #7b5cff;
            }
        """)
        self.input_field.textEdited.connect(self._on_manual_text_edited)
        self.input_field.textChanged.connect(self._on_text_changed)
        self.input_field.returnPressed.connect(self.submit)
        input_row.addWidget(self.input_field)

        # Send Button
        self.send_btn = QPushButton("↑")
        self.send_btn.setFixedSize(30, 30)
        self.send_btn.setCursor(Qt.PointingHandCursor)
        self.send_btn.setToolTip("Send message (Enter)")
        self._set_send_button_state(active=False)
        self.send_btn.clicked.connect(self.submit)
        input_row.addWidget(self.send_btn)

        main_layout.addLayout(input_row)

    def _apply_normal_style(self):
        self.setStyleSheet("""
            QFrame#chatComposer {
                background-color: rgba(22, 20, 30, 245);
                border: 1px solid rgba(255, 255, 255, 0.12);
                border-radius: 20px;
            }
            QFrame#chatComposer:hover {
                border: 1px solid rgba(255, 255, 255, 0.20);
            }
        """)

    def _apply_focus_style(self):
        self.setStyleSheet("""
            QFrame#chatComposer {
                background-color: rgba(24, 22, 34, 250);
                border: 1px solid rgba(123, 92, 255, 0.65);
                border-radius: 20px;
            }
        """)

    def _set_send_button_state(self, active: bool):
        if active:
            self.send_btn.setStyleSheet("""
                QPushButton {
                    background-color: #7b5cff;
                    color: #ffffff;
                    border: none;
                    border-radius: 15px;
                    font-size: 15px;
                    font-weight: bold;
                }
                QPushButton:hover {
                    background-color: #8c71ff;
                }
                QPushButton:pressed {
                    background-color: #6d48ff;
                }
            """)
        else:
            self.send_btn.setStyleSheet("""
                QPushButton {
                    background-color: rgba(255, 255, 255, 0.05);
                    color: #71717a;
                    border: none;
                    border-radius: 15px;
                    font-size: 15px;
                    font-weight: bold;
                }
                QPushButton:hover {
                    background-color: rgba(255, 255, 255, 0.08);
                    color: #a1a1aa;
                }
            """)

    def _on_text_changed(self, text: str):
        has_content = bool(text.strip()) or self.tray.has_attachments()
        self._set_send_button_state(has_content)
        if text:
            self._apply_focus_style()
        else:
            self._apply_normal_style()
        self.user_typing.emit(bool(text.strip()))

    def _on_attachments_updated(self):
        has_content = bool(self.input_field.text().strip()) or self.tray.has_attachments()
        self._set_send_button_state(has_content)
        self.composer_resized.emit()

    def _open_plus_menu(self):
        """Displays minimal dark dropdown menu for additional interaction modes."""
        menu = QMenu(self)
        menu.setWindowFlags(menu.windowFlags() | Qt.FramelessWindowHint | Qt.NoDropShadowWindowHint)
        menu.setAttribute(Qt.WA_TranslucentBackground)
        menu.setStyleSheet("""
            QMenu {
                background-color: #1a1824;
                border: 1px solid rgba(255, 255, 255, 0.12);
                border-radius: 10px;
                padding: 4px;
            }
            QMenu::item {
                color: #e4e4e7;
                padding: 6px 14px;
                border-radius: 6px;
                font-size: 12px;
                font-family: 'Segoe UI', system-ui;
            }
            QMenu::item:selected {
                background-color: rgba(123, 92, 255, 0.25);
                color: #ffffff;
            }
        """)

        file_action = menu.addAction("📄  Upload File...")
        image_action = menu.addAction("🖼️  Add Image...")
        screen_action = menu.addAction("📸  Capture Screenshot")

        # Position menu directly above the plus button
        point = self.plus_btn.mapToGlobal(self.plus_btn.rect().topLeft())
        point.setY(point.y() - menu.sizeHint().height() - 6)

        selected = menu.exec(point)
        if selected == file_action:
            self._select_files()
        elif selected == image_action:
            self._select_images()
        elif selected == screen_action:
            self._capture_screenshot()

    def _select_files(self):
        paths, _ = QFileDialog.getOpenFileNames(
            self,
            "Attach Files to Echo",
            "",
            "All Supported Documents (*.txt *.md *.py *.json *.csv *.docx *.pdf *.log *.yaml *.yml *.js *.html);;All Files (*.*)"
        )
        for path in paths:
            try:
                att = validate_attachment(path)
                self.tray.add(att)
            except Exception as e:
                # If invalid or blocked, temporarily update placeholder or status
                self._notify_error(str(e))

    def _select_images(self):
        paths, _ = QFileDialog.getOpenFileNames(
            self,
            "Attach Images to Echo",
            "",
            "Image Files (*.png *.jpg *.jpeg *.webp *.bmp *.gif)"
        )
        for path in paths:
            try:
                att = validate_attachment(path)
                self.tray.add(att)
            except Exception as e:
                self._notify_error(str(e))

    def _capture_screenshot(self):
        """Captures desktop screenshot locally via PIL and attaches it."""
        try:
            from PIL import ImageGrab
            # Temporarily hide or grab screen
            screen = ImageGrab.grab()

            workspace_root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
            shots_dir = os.path.join(workspace_root, "data", "screenshots")
            os.makedirs(shots_dir, exist_ok=True)

            timestamp = datetime.now().strftime("%Y%m%d_%H%M%S")
            file_name = f"screenshot_{timestamp}.png"
            file_path = os.path.join(shots_dir, file_name)

            screen.save(file_path, "PNG")

            att = Attachment(
                path=file_path,
                name=file_name,
                kind="screenshot",
                size_bytes=os.path.getsize(file_path)
            )
            self.tray.add(att)
        except Exception as exc:
            self._notify_error(f"Screenshot capture failed: {exc}")

    def _notify_error(self, message: str):
        original_placeholder = self.input_field.placeholderText()
        self.input_field.setPlaceholderText(f"Notice: {message}")
        QTimer.singleShot(4000, lambda: self.input_field.setPlaceholderText(original_placeholder))

    def _recall_previous(self) -> bool:
        """Load previous sent message when input is empty or already stepping through history."""
        if not self._history:
            return False
        if self._history_idx == -1 and self.input_field.text().strip():
            # Never overwrite an active non-empty draft the user is typing
            return False
        if self._history_idx == -1:
            self._history_idx = len(self._history) - 1
        elif self._history_idx > 0:
            self._history_idx -= 1
        self.input_field.setText(self._history[self._history_idx])
        self.input_field.end(False)
        return True

    def _recall_next(self) -> bool:
        """Step forward through history or clear back to empty when pressing Down."""
        if self._history_idx < 0:
            return False
        if self._history_idx < len(self._history) - 1:
            self._history_idx += 1
            self.input_field.setText(self._history[self._history_idx])
            self.input_field.end(False)
        else:
            self._history_idx = -1
            self.input_field.clear()
        return True

    def _on_manual_text_edited(self, _text: str):
        self._history_idx = -1

    def set_reply_quote(self, sender: str, text: str) -> None:
        """Attach a compact WhatsApp-style quote preview above the composer."""
        clean_sender = str(sender or "Echo").strip()
        clean_text = " ".join(str(text or "").strip().split())
        if not clean_text:
            return
        self._quote_sender = clean_sender
        self._quote_text = clean_text
        preview = clean_text if len(clean_text) <= 58 else clean_text[:55].rstrip() + "..."
        self.quote_label.setText(f"Replying to {clean_sender}: {preview}")
        self.quote_bar.show()
        self.composer_resized.emit()

    def clear_reply_quote(self) -> None:
        self._quote_sender = ""
        self._quote_text = ""
        self.quote_label.clear()
        self.quote_bar.hide()
        self.composer_resized.emit()

    def active_quote(self) -> Optional[tuple]:
        if self._quote_text:
            return (self._quote_sender or "Echo", self._quote_text)
        return None

    def consume_submitted_quote(self) -> Optional[tuple]:
        q = self._pending_submitted_quote
        self._pending_submitted_quote = None
        return q

    def submit(self):
        text = self.input_field.text().strip()
        attachments = self.tray.attachments

        if not text and not attachments:
            return

        if text and (not self._history or self._history[-1] != text):
            self._history.append(text)
            if len(self._history) > 25:
                self._history = self._history[-25:]
        self._history_idx = -1
        self._pending_submitted_quote = self.active_quote()

        # Emit the message
        self.message_submitted.emit(text, attachments)

        # Clear input field, quote strip, and attachments
        self.clear_reply_quote()
        self.input_field.clear()
        self.tray.clear()
        self._set_send_button_state(False)
        self._apply_normal_style()
        self.user_typing.emit(False)
