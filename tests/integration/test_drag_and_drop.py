import pytest
import os
import tempfile
from unittest.mock import MagicMock, patch
from interfaces.qt_chat import ChatWindow, MessageBubble
from PySide6.QtCore import QUrl, QMimeData
from PySide6.QtWidgets import QApplication

@pytest.fixture(scope="module")
def qapp():
    app = QApplication.instance()
    if app is None:
        app = QApplication([])
    return app

@pytest.fixture
def chat_window(qapp):
    window = ChatWindow()
    yield window
    window.close()

def create_mock_drop_event(urls):
    event = MagicMock()
    mime_data = QMimeData()
    qurls = [QUrl.fromLocalFile(url) for url in urls]
    mime_data.setUrls(qurls)
    event.mimeData.return_value = mime_data
    return event

def test_drag_enter_event(chat_window):
    event = create_mock_drop_event(["/fake/path.pdf"])
    chat_window.dragEnterEvent(event)
    event.acceptProposedAction.assert_called_once()

def test_drop_valid_file(chat_window, tmp_path, monkeypatch):
    # Mock user home directory so the path is considered safe
    monkeypatch.setattr(os.path, "expanduser", lambda x: str(tmp_path))
    # Create a valid temporary PDF file
    valid_pdf = tmp_path / "valid.pdf"
    valid_pdf.write_bytes(b"%PDF-1.4\nValid PDF content.")

    event = create_mock_drop_event([str(valid_pdf)])
    chat_window.dropEvent(event)

    # Input field should have the file path appended
    assert os.path.normpath(str(valid_pdf)) in os.path.normpath(chat_window.input_field.text())

def test_drop_invalid_file_type(chat_window, tmp_path, monkeypatch):
    # Mock user home directory so the path is considered safe
    monkeypatch.setattr(os.path, "expanduser", lambda x: str(tmp_path))
    # Create an invalid file type (e.g., .exe)
    invalid_exe = tmp_path / "malicious.exe"
    invalid_exe.write_bytes(b"MZ executable content")

    event = create_mock_drop_event([str(invalid_exe)])
    chat_window.dropEvent(event)

    # Input field should NOT have the file path
    assert os.path.normpath(str(invalid_exe)) not in os.path.normpath(chat_window.input_field.text())

    # An error message should be appended to the chat
    bubbles = [chat_window.messages_layout.itemAt(i).widget() for i in range(chat_window.messages_layout.count())]
    assert len(bubbles) == 1
    assert isinstance(bubbles[0], MessageBubble)
    assert "Unsupported or unrecognized file signature" in bubbles[0].text_label.text()

def test_drop_oversized_file(chat_window, tmp_path, monkeypatch):
    # Mock user home directory so the path is considered safe
    monkeypatch.setattr(os.path, "expanduser", lambda x: str(tmp_path))
    # Mock os.path.getsize to simulate a 51MB file
    large_pdf = tmp_path / "large.pdf"
    large_pdf.write_bytes(b"%PDF-1.4\nContent")

    original_getsize = os.path.getsize
    def mock_getsize(path):
        if os.path.normpath(path) == os.path.normpath(str(large_pdf)):
            return 51 * 1024 * 1024 # 51MB
        return original_getsize(path)

    monkeypatch.setattr(os.path, 'getsize', mock_getsize)

    event = create_mock_drop_event([str(large_pdf)])
    chat_window.dropEvent(event)

    # Input field should NOT have the file path
    assert os.path.normpath(str(large_pdf)) not in os.path.normpath(chat_window.input_field.text())

    # Error bubble should appear
    bubbles = [chat_window.messages_layout.itemAt(i).widget() for i in range(chat_window.messages_layout.count())]
    assert len(bubbles) > 0
    assert "File exceeds maximum allowed size" in bubbles[-1].text_label.text()

def test_drop_restricted_path(chat_window, tmp_path, monkeypatch):
    # Mock user home directory to ensure our temp path is outside of it
    monkeypatch.setattr(os.path, "expanduser", lambda x: "/restricted/home")

    restricted_pdf = tmp_path / "restricted.pdf"
    restricted_pdf.write_bytes(b"%PDF-1.4\nContent")

    event = create_mock_drop_event([str(restricted_pdf)])
    chat_window.dropEvent(event)

    # Input field should NOT have the file path
    assert os.path.normpath(str(restricted_pdf)) not in os.path.normpath(chat_window.input_field.text())

    # Error bubble should appear
    bubbles = [chat_window.messages_layout.itemAt(i).widget() for i in range(chat_window.messages_layout.count())]
    assert len(bubbles) > 0
    assert "Access to restricted system path denied" in bubbles[-1].text_label.text()

def test_drop_multiple_files(chat_window, tmp_path, monkeypatch):
    monkeypatch.setattr(os.path, "expanduser", lambda x: str(tmp_path))
    pdf1 = tmp_path / "1.pdf"
    pdf1.write_bytes(b"%PDF-1.4\n")
    pdf2 = tmp_path / "2.pdf"
    pdf2.write_bytes(b"%PDF-1.4\n")

    event = create_mock_drop_event([str(pdf1), str(pdf2)])
    chat_window.dropEvent(event)

    assert os.path.normpath(str(pdf1)) in os.path.normpath(chat_window.input_field.text())
    assert os.path.normpath(str(pdf2)) in os.path.normpath(chat_window.input_field.text())

def test_drop_directory(chat_window, tmp_path, monkeypatch):
    monkeypatch.setattr(os.path, "expanduser", lambda x: str(tmp_path))
    test_dir = tmp_path / "test_dir"
    test_dir.mkdir()

    event = create_mock_drop_event([str(test_dir)])
    chat_window.dropEvent(event)

    assert os.path.normpath(str(test_dir)) not in os.path.normpath(chat_window.input_field.text())
    bubbles = [chat_window.messages_layout.itemAt(i).widget() for i in range(chat_window.messages_layout.count())]
    assert len(bubbles) > 0
    assert "Permission denied" in bubbles[-1].text_label.text() or "Unsupported" in bubbles[-1].text_label.text()

def test_existing_input_text_preservation(chat_window, tmp_path, monkeypatch):
    monkeypatch.setattr(os.path, "expanduser", lambda x: str(tmp_path))
    pdf = tmp_path / "test.pdf"
    pdf.write_bytes(b"%PDF-1.4\n")

    chat_window.input_field.setText("Please analyze this:")
    event = create_mock_drop_event([str(pdf)])
    chat_window.dropEvent(event)

    text = os.path.normpath(chat_window.input_field.text())
    assert text.startswith("Please analyze this: ")
    assert os.path.normpath(str(pdf)) in text

def test_invalid_url_payload(chat_window):
    event = MagicMock()
    mime_data = QMimeData()
    mime_data.setUrls([QUrl("http://example.com/file.pdf")])
    event.mimeData.return_value = mime_data

    chat_window.dropEvent(event)
    # toLocalFile returns empty string for http URLs
    assert chat_window.input_field.text() == ""
