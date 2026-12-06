import time
import pytest
from PySide6.QtWidgets import QApplication
from PySide6.QtCore import Qt, QPoint

from interfaces.qt_chat import ChatWindow, MessageBubble
from brain.memory.conversation_memory import ConversationMemory


@pytest.fixture(scope="module")
def qapp():
    app = QApplication.instance()
    if not app:
        app = QApplication([])
    return app


def _settle_events(app, duration=0.3):
    start = time.perf_counter()
    while time.perf_counter() - start < duration:
        app.processEvents()
        time.sleep(0.01)


def test_chat_preserves_conversation_history(qapp, tmp_path, monkeypatch):
    """Verifies that the chatbox displays only the latest exchange while
    underlying persistent conversation memory preserves all history."""
    conv_file = tmp_path / "conversations.json"
    monkeypatch.setattr("brain.memory.conversation_memory.CONVERSATIONS_FILE", str(conv_file))
    conv_mem = ConversationMemory(file_path=str(conv_file), archive=False)

    class MockBrain:
        def __init__(self):
            class MockMem:
                def __init__(self, cm):
                    self.conversation = cm
            self.memory = MockMem(conv_mem)

    brain = MockBrain()
    chat = ChatWindow(brain=brain)
    chat.show()
    _settle_events(qapp, 0.1)

    # First turn
    chat.input_field.setText("Question 1")
    chat.submit_message()
    conv_mem.save("Question 1", "Answer 1")
    chat.receive_response("Answer 1")
    _settle_events(qapp, 0.3)

    assert chat.messages_layout.count() == 2

    # Second turn
    chat.input_field.setText("Question 2")
    chat.submit_message()
    conv_mem.save("Question 2", "Answer 2")
    chat.receive_response("Answer 2")
    _settle_events(qapp, 0.3)

    # Only the latest exchange is visible in the chatbox layout
    assert chat.messages_layout.count() == 2
    b0 = chat.messages_layout.itemAt(0).widget()
    b1 = chat.messages_layout.itemAt(1).widget()
    assert b0.text_label.text() == "Question 2"
    assert b1.text_label.text() == "Answer 2"

    # But persistent storage retains both exchanges
    stored = conv_mem.load()
    assert len(stored) == 2
    assert stored[0]["user"] == "Question 1"
    assert stored[1]["user"] == "Question 2"
    chat.hide()


def test_chat_question_and_answer_visible_when_fitting(qapp):
    chat = ChatWindow()
    chat.show()
    _settle_events(qapp, 0.1)

    chat.input_field.setText("What is your name?")
    chat.submit_message()
    _settle_events(qapp, 0.1)

    chat.receive_response("I am Echo, your desktop assistant.")
    _settle_events(qapp, 0.35)

    sb = chat.scroll_area.verticalScrollBar()
    vp_h = chat.scroll_area.viewport().height()

    u_b = chat._last_user_bubble
    a_b = chat._last_assistant_bubble
    assert u_b is not None
    assert a_b is not None

    u_pos = u_b.mapTo(chat.messages_container, QPoint(0, 0)).y()
    u_bot = u_pos + u_b.height()
    a_pos = a_b.mapTo(chat.messages_container, QPoint(0, 0)).y()
    a_bot = a_pos + a_b.height()

    scroll_top = sb.value()
    scroll_bot = scroll_top + vp_h

    # Both user question and Echo response must be visible together in the viewport
    assert scroll_top <= u_pos, f"User top {u_pos} should be >= scroll_top {scroll_top}"
    assert u_bot <= scroll_bot, f"User bot {u_bot} should be <= scroll_bot {scroll_bot}"
    assert scroll_top <= a_pos, f"Asst top {a_pos} should be >= scroll_top {scroll_top}"
    assert a_bot <= scroll_bot, f"Asst bot {a_bot} should be <= scroll_bot {scroll_bot}"
    chat.hide()


def test_chat_multi_turn_consecutive_visibility(qapp):
    chat = ChatWindow()
    chat.show()
    _settle_events(qapp, 0.1)

    turns = [
        ("Hi Echo", "Hello! How can I assist you today?"),
        ("What is Python?", "Python is a high-level programming language."),
        ("Tell me about Kyoto", "Kyoto was the imperial capital of Japan for over a millennium."),
        ("When should I visit?", "Spring and autumn are considered the best seasons."),
    ]

    for q, a in turns:
        chat.input_field.setText(q)
        chat.submit_message()
        _settle_events(qapp, 0.15)
        chat.receive_response(a)
        _settle_events(qapp, 0.35)

        # On every turn, only the latest exchange is visible in the chatbox
        assert chat.messages_layout.count() == 2
        b0 = chat.messages_layout.itemAt(0).widget()
        b1 = chat.messages_layout.itemAt(1).widget()
        assert b0.text_label.text() == q
        assert b1.text_label.text() == a

        sb = chat.scroll_area.verticalScrollBar()
        vp_h = chat.scroll_area.viewport().height()

        u_b = chat._last_user_bubble
        a_b = chat._last_assistant_bubble
        u_pos = u_b.mapTo(chat.messages_container, QPoint(0, 0)).y()
        u_bot = u_pos + u_b.height()
        a_pos = a_b.mapTo(chat.messages_container, QPoint(0, 0)).y()
        a_bot = a_pos + a_b.height()

        scroll_top = sb.value()
        scroll_bot = scroll_top + vp_h

        # The latest question and answer should remain visible together
        assert scroll_top <= u_pos
        assert u_bot <= scroll_bot
        assert scroll_top <= a_pos
        assert a_bot <= scroll_bot

    # Older turns must not accumulate in the visible layout
    assert chat.messages_layout.count() == 2
    chat.hide()


def test_chat_long_response_scrolling(qapp):
    chat = ChatWindow()
    chat.show()
    _settle_events(qapp, 0.1)

    chat.input_field.setText("Write a comprehensive guide")
    chat.submit_message()
    _settle_events(qapp, 0.1)

    long_response = "Section 1:\n" + ("This is an extended explanation of system architecture. " * 8 + "\n\n") * 15
    chat.receive_response(long_response)
    _settle_events(qapp, 0.4)

    sb = chat.scroll_area.verticalScrollBar()
    vp_h = chat.scroll_area.viewport().height()
    a_b = chat._last_assistant_bubble

    assert sb.maximum() > 0
    # Must automatically scroll down to the response rather than staying stuck at top (0)
    assert sb.value() > 0
    # The bottom of the latest response should be visible in viewport
    a_pos = a_b.mapTo(chat.messages_container, QPoint(0, 0)).y()
    a_bot = a_pos + a_b.height()
    assert (sb.value() + vp_h) >= a_pos
    chat.hide()


def test_chat_reading_history_not_forced_to_bottom(qapp):
    chat = ChatWindow()
    chat.show()
    _settle_events(qapp, 0.1)

    long_text = ("This is a detailed paragraph explaining technical specifications.\n" * 4 + "\n") * 8
    chat.append_message("Question about architecture", is_user=True)
    chat.append_message(long_text, is_user=False)
    _settle_events(qapp, 0.3)

    sb = chat.scroll_area.verticalScrollBar()
    assert sb.maximum() > 100

    # User manually scrolls up to read earlier parts of the long answer
    sb.setValue(50)
    _settle_events(qapp, 0.05)
    assert not chat._pinned_to_bottom
    assert sb.value() == 50

    # Background update should not force jump to bottom
    chat.set_status("Echo is background indexing...")
    _settle_events(qapp, 0.2)
    assert sb.value() == 50

    chat.set_status("")
    _settle_events(qapp, 0.2)
    assert sb.value() == 50

    # When user sends a new message, prior bubbles clear immediately and view re-pins to bottom
    chat.input_field.setText("Follow-up detailed question about this architecture and all system components. " * 22)
    chat.submit_message()
    _settle_events(qapp, 0.3)
    assert chat.messages_layout.count() == 1
    assert chat._pinned_to_bottom
    assert sb.value() > 50
    chat.hide()


def test_chat_reopen_and_resize(qapp):
    chat = ChatWindow()
    chat.show()
    _settle_events(qapp, 0.1)

    chat.input_field.setText("Hello")
    chat.submit_message()
    chat.receive_response("Hi there!")
    _settle_events(qapp, 0.3)

    # Hide and reopen
    chat.hide()
    _settle_events(qapp, 0.1)
    chat.show()
    _settle_events(qapp, 0.3)

    sb = chat.scroll_area.verticalScrollBar()
    vp_h = chat.scroll_area.viewport().height()
    u_b = chat._last_user_bubble
    a_b = chat._last_assistant_bubble

    u_pos = u_b.mapTo(chat.messages_container, QPoint(0, 0)).y()
    u_bot = u_pos + u_b.height()
    a_pos = a_b.mapTo(chat.messages_container, QPoint(0, 0)).y()
    a_bot = a_pos + a_b.height()

    assert sb.value() <= u_pos
    assert u_bot <= sb.value() + vp_h
    assert sb.value() <= a_pos
    assert a_bot <= sb.value() + vp_h

    # Resize window
    chat.resize(chat.width(), 400)
    _settle_events(qapp, 0.1)

    vp_h = chat.scroll_area.viewport().height()
    assert sb.value() <= u_pos
    assert a_bot <= sb.value() + vp_h
    chat.hide()


# --- Specific Regression Tests for Single-Exchange Requirements ---

def test_only_latest_exchange_visible_after_reply(qapp):
    """Requirement 1: Only the latest user/assistant exchange is visible after a new reply."""
    chat = ChatWindow()
    chat.show()
    _settle_events(qapp, 0.1)

    # Turn 1
    chat.input_field.setText("helllo echo")
    chat.submit_message()
    chat.receive_response("Hey. Welcome back. Ready when you are.")
    _settle_events(qapp, 0.3)
    assert chat.messages_layout.count() == 2

    # Turn 2: User sends "whats my name"
    chat.input_field.setText("whats my name")
    chat.submit_message()
    # While generating, the new question is visible
    _settle_events(qapp, 0.1)
    assert any(
        isinstance(chat.messages_layout.itemAt(i).widget(), MessageBubble)
        and chat.messages_layout.itemAt(i).widget().text_label.text() == "whats my name"
        for i in range(chat.messages_layout.count())
    )

    # Reply arrives
    chat.receive_response("Hey Vijay.")
    _settle_events(qapp, 0.3)

    # EXACTLY 2 bubbles: only latest user question and Echo's reply
    assert chat.messages_layout.count() == 2
    b0 = chat.messages_layout.itemAt(0).widget()
    b1 = chat.messages_layout.itemAt(1).widget()
    assert b0.text_label.text() == "whats my name"
    assert b1.text_label.text() == "Hey Vijay."
    chat.hide()


def test_reopening_chatbox_does_not_restore_older_messages(qapp, tmp_path, monkeypatch):
    """Requirement 2: Reopening the chatbox does not restore older messages into the visible transcript."""
    conv_file = tmp_path / "conversations.json"
    monkeypatch.setattr("brain.memory.conversation_memory.CONVERSATIONS_FILE", str(conv_file))
    conv_mem = ConversationMemory(file_path=str(conv_file), archive=False)

    # Seed 4 historical conversations into persistent memory
    conv_mem.save("Historical Q1", "Historical A1")
    conv_mem.save("Historical Q2", "Historical A2")
    conv_mem.save("Historical Q3", "Historical A3")
    conv_mem.save("Latest User Message", "Latest Echo Reply")

    class MockBrain:
        def __init__(self):
            class MockMem:
                def __init__(self, cm):
                    self.conversation = cm
            self.memory = MockMem(conv_mem)

    # Launch fresh ChatWindow
    chat = ChatWindow(brain=MockBrain())
    chat.show()
    _settle_events(qapp, 0.3)

    # Chat must show ONLY the single latest exchange, NOT all 4 historical turns
    assert chat.messages_layout.count() == 2
    b0 = chat.messages_layout.itemAt(0).widget()
    b1 = chat.messages_layout.itemAt(1).widget()
    assert b0.text_label.text() == "Latest User Message"
    assert b1.text_label.text() == "Latest Echo Reply"

    # Close and reopen
    chat.hide()
    _settle_events(qapp, 0.1)
    chat.show()
    _settle_events(qapp, 0.3)

    # Still strictly only the latest exchange
    assert chat.messages_layout.count() == 2
    assert chat.messages_layout.itemAt(0).widget().text_label.text() == "Latest User Message"
    assert chat.messages_layout.itemAt(1).widget().text_label.text() == "Latest Echo Reply"
    chat.hide()


def test_older_stored_messages_remain_available_in_memory(tmp_path, monkeypatch):
    """Requirement 3: Older stored messages remain available to memory and context retrieval."""
    conv_file = tmp_path / "conversations.json"
    monkeypatch.setattr("brain.memory.conversation_memory.CONVERSATIONS_FILE", str(conv_file))
    conv_mem = ConversationMemory(file_path=str(conv_file), archive=False)

    conv_mem.save("User preference: I like tea", "Noted, you like tea.")
    conv_mem.save("My dog is named Luna", "Noted, Luna is your dog.")
    conv_mem.save("What time is the sunset?", "Sunset is at 6:45 PM.")

    # All 3 exchanges remain fully queryable in memory
    history = conv_mem.load()
    assert len(history) == 3
    assert "tea" in history[0]["user"]
    assert "Luna" in history[1]["user"]
    assert "sunset" in history[2]["user"]


def test_repeated_rendering_does_not_duplicate_latest_exchange(qapp):
    """Requirement 4: Repeated rendering does not duplicate the latest exchange."""
    chat = ChatWindow()
    chat.show()
    _settle_events(qapp, 0.1)

    chat.input_field.setText("Single question")
    chat.submit_message()
    chat.receive_response("Single reply")
    _settle_events(qapp, 0.3)

    assert chat.messages_layout.count() == 2

    # Attempt to append identical reply again
    chat.receive_response("Single reply")
    _settle_events(qapp, 0.2)
    assert chat.messages_layout.count() == 2

    # Multiple show/hide cycles
    for _ in range(4):
        chat.hide()
        _settle_events(qapp, 0.05)
        chat.show()
        _settle_events(qapp, 0.05)

    assert chat.messages_layout.count() == 2
    assert chat.messages_layout.itemAt(0).widget().text_label.text() == "Single question"
    assert chat.messages_layout.itemAt(1).widget().text_label.text() == "Single reply"
    chat.hide()


def test_long_latest_message_scrolling_and_input_usable(qapp):
    """Requirement 5: Long latest messages remain readable and scroll correctly, input usable."""
    chat = ChatWindow()
    chat.show()
    _settle_events(qapp, 0.1)

    chat.input_field.setText("Explain quantum computing")
    chat.submit_message()
    _settle_events(qapp, 0.1)

    paragraphs = [
        f"Paragraph {i}: " + ("Quantum superposition allows qubits to represent 0 and 1 simultaneously. " * 5)
        for i in range(12)
    ]
    long_answer = "\n\n".join(paragraphs)
    chat.receive_response(long_answer)
    _settle_events(qapp, 0.4)

    # Exactly 2 bubbles (question + long answer)
    assert chat.messages_layout.count() == 2

    sb = chat.scroll_area.verticalScrollBar()
    assert sb.maximum() > 0

    # User can scroll up to the top of the long answer
    sb.setValue(0)
    _settle_events(qapp, 0.1)
    assert sb.value() == 0

    # User can scroll down to the bottom
    sb.setValue(sb.maximum())
    _settle_events(qapp, 0.1)
    assert sb.value() == sb.maximum()

    # Input field remains enabled and fully usable
    assert chat.input_field.isEnabled()
    assert chat.input_field.isVisible()
    chat.input_field.setText("Next question")
    assert chat.input_field.text() == "Next question"
    chat.hide()
