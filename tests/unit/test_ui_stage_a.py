import pytest
from PySide6.QtWidgets import QApplication
from PySide6.QtCore import Qt
from interfaces.qt_app import EchoUIController
from interfaces.qt_dock import DockWindow
from interfaces.qt_chat import ChatWindow
from brain.presence.ui_spec import UISpec, PresentationMode
from PySide6.QtGui import QMouseEvent
from PySide6.QtCore import QPoint, QPointF

# Fixture to initialize QApplication just once
@pytest.fixture(scope="module")
def qapp():
    app = QApplication.instance()
    if not app:
        app = QApplication([])
    return app

def test_normalize_response_text(qapp):
    controller = EchoUIController()
    
    # Test string
    assert controller._normalize_response_text("Hello") == "Hello"
    
    # Test UISpec dictionary
    ui_spec_dict = {
        "mode": "focused_reply",
        "body": "Here is the answer",
        "protocol": "1.0"
    }
    assert controller._normalize_response_text(ui_spec_dict) == "Here is the answer"
    
    # Test UISpec object
    ui_spec = UISpec.focused_reply(body="Object body")
    assert controller._normalize_response_text(ui_spec) == "Object body"
    
    # Test simple result dict
    res_dict = {"result": "Success!"}
    assert controller._normalize_response_text(res_dict) == "Success!"
    
    err_dict = {"error": "Something went wrong"}
    assert controller._normalize_response_text(err_dict) == "Error: Something went wrong"

def test_on_status_normalization(qapp, monkeypatch):
    controller = EchoUIController()

    class MockChat:
        _conversation_gen = 1

        def set_status(self, text):
            controller.last_status = text

    class MockSM:
        def publish_request_status(self, request_id, message, phase="WORKING"):
            controller.last_sm = {"request_id": request_id, "message": message, "phase": phase}

    mock_chat = MockChat()
    controller.chat = mock_chat
    controller.bridge.chat = mock_chat

    import interfaces.qt_app as qa
    monkeypatch.setattr(qa, "status_manager", MockSM())

    # Send a dictionary that resembles UISpec or Event payload
    payload = {"protocol": "1.0", "message": "Analyzing files", "summary": "Working", "generation": 1}
    controller.bridge._on_status(payload)
    assert controller.last_status == "Analyzing files"
    assert controller.last_sm["message"] == "Analyzing files"

def test_dock_paint_does_not_crash(qapp):
    dock = DockWindow()
    dock.set_dock_state("action_required")
    # Just forcing a repaint shouldn't crash
    dock.repaint()
    assert dock.current_dock_state == "action_required"

def test_chat_dragging_methods_exist(qapp):
    chat = ChatWindow()
    assert hasattr(chat, 'mousePressEvent')
    assert hasattr(chat, 'mouseMoveEvent')
    
    # Create a synthetic mouse event to ensure no crash
    event = QMouseEvent(QMouseEvent.Type.MouseButtonPress, QPointF(10, 10), QPointF(10, 10), Qt.LeftButton, Qt.LeftButton, Qt.NoModifier)
    chat.mousePressEvent(event)
