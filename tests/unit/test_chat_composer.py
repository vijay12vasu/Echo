"""
tests/unit/test_chat_composer.py

Targeted tests for Echo's redesigned chat composer and interaction features:
1. Floating composer appearance, placeholder, buttons
2. Plus button menu actions (Upload File, Add Image, Capture Screenshot)
3. Safe file validation and size enforcement
4. Attachment chip creation, display, and removal
5. Context extraction from attachments
6. Voice dictation manager integration and state transitions
7. Message submission bundling text and attachments
"""

import os
import pytest
from unittest.mock import MagicMock, patch

from PySide6.QtWidgets import QApplication
from interfaces.qt_composer import (
    ChatComposer, Attachment, AttachmentChip, AttachmentTray,
    validate_attachment, extract_attachment_context,
    MAX_ATTACHMENT_SIZE_BYTES, BLOCKED_EXTENSIONS
)
from interfaces.voice_input import VoiceInputManager


@pytest.fixture(scope="module")
def qapp():
    app = QApplication.instance()
    if app is None:
        app = QApplication([])
    return app


@pytest.fixture
def composer(qapp):
    widget = ChatComposer()
    yield widget
    widget.deleteLater()


class TestComposerDesign:
    """Verifies visual elements, placeholder, and buttons in the composer."""

    def test_composer_initial_state(self, composer):
        assert composer.input_field is not None
        assert composer.input_field.placeholderText() == "Talk to Echo..."
        assert composer.plus_btn is not None
        assert composer.plus_btn.text() == "+"
        assert composer.voice_btn is not None
        assert composer.voice_btn.text() == "🎙"
        assert composer.send_btn is not None
        assert composer.send_btn.text() == "↑"

    def test_send_button_state_toggle(self, composer):
        # Empty text -> idle send button
        composer.input_field.setText("")
        # Typing text enables send button state
        composer.input_field.setText("Hello Echo")
        assert composer.send_btn.isEnabled()


class TestAttachmentValidation:
    """Verifies file type validation, size bounds, and safety."""

    def test_valid_text_file(self, tmp_path):
        test_file = tmp_path / "notes.txt"
        test_file.write_text("Meeting notes for project.", encoding="utf-8")

        att = validate_attachment(str(test_file))
        assert att.name == "notes.txt"
        assert att.kind == "file"
        assert att.size_bytes > 0
        assert "B" in att.formatted_size

    def test_valid_image_file(self, tmp_path):
        img_file = tmp_path / "diagram.png"
        img_file.write_bytes(b"\x89PNG\r\n\x1a\nFake PNG content")

        att = validate_attachment(str(img_file))
        assert att.name == "diagram.png"
        assert att.kind == "image"

    def test_blocked_executable_rejected(self, tmp_path):
        for ext in (".exe", ".bat", ".cmd", ".ps1", ".vbs"):
            exe_file = tmp_path / f"danger{ext}"
            exe_file.write_bytes(b"Dangerous code")
            with pytest.raises(PermissionError) as exc_info:
                validate_attachment(str(exe_file))
            assert "Executable" in str(exc_info.value)

    def test_oversized_file_rejected(self, tmp_path, monkeypatch):
        big_file = tmp_path / "huge.dat"
        big_file.write_bytes(b"Sample data")

        # Mock getsize to simulate file > 50MB
        monkeypatch.setattr(os.path, "getsize", lambda p: MAX_ATTACHMENT_SIZE_BYTES + 1024)
        with pytest.raises(ValueError) as exc_info:
            validate_attachment(str(big_file))
        assert "50 MB" in str(exc_info.value)

    def test_nonexistent_file_rejected(self):
        with pytest.raises(FileNotFoundError):
            validate_attachment("C:\\nonexistent_file_xyz_123.txt")


class TestAttachmentChipsAndTray:
    """Verifies adding, rendering, and removing attachment chips."""

    def test_add_and_remove_attachment_chip(self, composer, tmp_path):
        f = tmp_path / "doc.txt"
        f.write_text("Document content", encoding="utf-8")

        att = validate_attachment(str(f))
        composer.tray.add(att)

        assert composer.tray.has_attachments()
        assert len(composer.tray.attachments) == 1
        assert not composer.tray.isHidden()

        # Remove the attachment
        composer.tray.remove(att)
        assert not composer.tray.has_attachments()
        assert len(composer.tray.attachments) == 0
        assert composer.tray.isHidden()

    def test_duplicate_attachment_prevented(self, composer, tmp_path):
        f = tmp_path / "unique.txt"
        f.write_text("Hello", encoding="utf-8")

        att1 = validate_attachment(str(f))
        att2 = validate_attachment(str(f))

        composer.tray.add(att1)
        composer.tray.add(att2)
        assert len(composer.tray.attachments) == 1


class TestContextExtraction:
    """Verifies local context extraction from attachments."""

    def test_extract_text_file_content(self, tmp_path):
        code_file = tmp_path / "solution.py"
        code_file.write_text("def hello(): return 'world'", encoding="utf-8")

        att = validate_attachment(str(code_file))
        context = extract_attachment_context([att])

        assert "=== ATTACHMENTS ===" in context
        assert "solution.py" in context
        assert "def hello(): return 'world'" in context

    def test_extract_empty_attachments(self):
        assert extract_attachment_context([]) == ""


class TestVoiceInputManager:
    """Verifies voice interaction manager states and signal flow."""

    def test_voice_manager_toggle_states(self):
        vm = VoiceInputManager()
        assert not vm.is_listening

        # Test state signal emission on start/stop
        state_changes = []
        vm.state_changed.connect(lambda s: state_changes.append(s))

        with patch.object(vm, "_recognition_worker"):
            vm.start_listening()
            assert vm.is_listening
            assert state_changes[-1] is True

            vm.stop_listening()
            assert not vm.is_listening
            assert state_changes[-1] is False

    def test_voice_text_populates_input_field(self, composer):
        composer.input_field.setText("")
        composer._on_voice_text("write a python script")
        assert composer.input_field.text() == "write a python script"

        # Subsequent phrase appends cleanly
        composer._on_voice_text("to sort numbers")
        assert composer.input_field.text() == "write a python script to sort numbers"


class TestComposerSubmission:
    """Verifies submission bundling user query and attachments."""

    def test_submit_message_with_attachment(self, composer, tmp_path):
        f = tmp_path / "data.csv"
        f.write_text("id,val\n1,100", encoding="utf-8")

        att = validate_attachment(str(f))
        composer.tray.add(att)
        composer.input_field.setText("Summarize this CSV")

        submitted_payloads = []
        composer.message_submitted.connect(lambda t, a: submitted_payloads.append((t, a)))

        composer.submit()

        assert len(submitted_payloads) == 1
        text, atts = submitted_payloads[0]
        assert text == "Summarize this CSV"
        assert len(atts) == 1
        assert atts[0].name == "data.csv"

        # Composer should be cleared after submission
        assert composer.input_field.text() == ""
        assert not composer.tray.has_attachments()
