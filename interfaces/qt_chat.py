"""
interfaces/qt_chat.py

PySide6 implementation of the Echo Chat window.
Handles dynamic resizing based on content and fluid animations.
"""
from PySide6.QtWidgets import (QWidget, QVBoxLayout, QHBoxLayout, QLabel,
                               QLineEdit, QPushButton, QScrollArea, QFrame)
from PySide6.QtCore import Qt, QPropertyAnimation, QRect, QEasingCurve, Signal, Slot
from PySide6.QtGui import QColor, QPainter, QPainterPath, QFont, QShortcut, QKeySequence

CHAT_WIDTH = 390
MAX_CHAT_HEIGHT = 600
MIN_CHAT_HEIGHT = 70 # Just enough for input field

class MessageBubble(QFrame):
    def __init__(self, text, is_user=False, is_system=False):
        super().__init__()
        
        self._layout = QVBoxLayout(self)
        self._layout.setContentsMargins(12, 8, 12, 8)
        
        # Sender label
        sender_text = "System" if is_system else ("You" if is_user else "Echo")
        sender_color = '#ef4444' if is_system else ('#a78bfa' if is_user else '#7b5cff')

        sender = QLabel(sender_text)
        sender.setStyleSheet(f"""
            color: {sender_color};
            font-size: 11px;
            font-weight: bold;
            background: transparent;
        """)
        self._layout.addWidget(sender)
        
        # Message text — use QLabel with word wrap.
        # QLabel respects stylesheet `color` property directly,
        # unlike QTextEdit.setHtml() which renders in HTML-default black.
        self.text_label = QLabel(text)
        self.text_label.setWordWrap(True)
        self.text_label.setTextFormat(Qt.PlainText)
        
        text_color = "#fca5a5" if is_system else ("white" if is_user else "#EAEAEA")
        self.text_label.setStyleSheet(f"""
            color: {text_color};
            font-family: 'Segoe UI';
            font-size: 13px;
            background: transparent;
        """)
        self._layout.addWidget(self.text_label)
        
        # Frame background
        bg_color = "rgba(239, 68, 68, 0.15)" if is_system else ("#352F44" if is_user else "rgba(255, 255, 255, 8)")
        border = "1px solid rgba(239, 68, 68, 0.3)" if is_system else "none"
        self.setStyleSheet(f"""
            MessageBubble {{
                background-color: {bg_color};
                border-radius: 12px;
                border: {border};
            }}
        """)

class ChatWindow(QWidget):
    message_sent = Signal(str)
    close_requested = Signal()  # Emitted when user presses Escape

    def __init__(self, brain=None):
        super().__init__()
        self.brain = brain
        self._conversation_gen = 0  # Incremented on each new user submission
        
        self.setWindowFlags(Qt.FramelessWindowHint | Qt.WindowStaysOnTopHint | Qt.Tool)
        self.setAttribute(Qt.WA_TranslucentBackground)
        self.setAcceptDrops(True)
        
        self.init_ui()
        self.resize(CHAT_WIDTH, MIN_CHAT_HEIGHT)
        self.anchor_center()
        self.hide()

    def init_ui(self):
        self.main_layout = QVBoxLayout(self)
        self.main_layout.setContentsMargins(0, 0, 0, 0)
        
        # The rounded container
        self.container = QWidget()
        self.container.setStyleSheet("""
            QWidget#container {
                background-color: rgba(20, 18, 28, 240);
                border-radius: 20px;
                border: 1px solid rgba(255, 255, 255, 30);
            }
        """)
        self.container.setObjectName("container")
        self.container_layout = QVBoxLayout(self.container)
        self.container_layout.setContentsMargins(15, 20, 15, 15)
        
        # Scroll area for messages
        self.scroll_area = QScrollArea()
        self.scroll_area.setWidgetResizable(True)
        self.scroll_area.setFrameShape(QFrame.NoFrame)
        self.scroll_area.setStyleSheet("background: transparent; border: none;")
        self.scroll_area.setVerticalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        
        self.messages_container = QWidget()
        self.messages_container.setStyleSheet("background: transparent;")
        self.messages_layout = QVBoxLayout(self.messages_container)
        self.messages_layout.setAlignment(Qt.AlignTop)
        self.messages_layout.setSpacing(10)
        
        self.scroll_area.setWidget(self.messages_container)
        
        # Input area
        self.input_layout = QHBoxLayout()
        self.input_field = QLineEdit()
        self.input_field.setPlaceholderText("Ask Echo...")
        self.input_field.setStyleSheet("""
            QLineEdit {
                background-color: rgba(255, 255, 255, 15);
                border-radius: 18px;
                padding: 10px 15px;
                color: white;
                font-family: Segoe UI;
                font-size: 13px;
                border: 1px solid rgba(255, 255, 255, 20);
            }
            QLineEdit:focus {
                border: 1px solid rgba(123, 92, 255, 150);
                background-color: rgba(255, 255, 255, 25);
            }
        """)
        self.input_field.returnPressed.connect(self.submit_message)
        
        self.send_btn = QPushButton("➤")
        self.send_btn.setFixedSize(36, 36)
        self.send_btn.setStyleSheet("""
            QPushButton {
                background-color: #7b5cff;
                color: white;
                border-radius: 18px;
                font-size: 16px;
                font-weight: bold;
            }
            QPushButton:hover {
                background-color: #8c71ff;
            }
        """)
        self.send_btn.clicked.connect(self.submit_message)
        
        self.input_layout.addWidget(self.input_field)
        self.input_layout.addWidget(self.send_btn)
        
        self.container_layout.addWidget(self.scroll_area)
        self.container_layout.addLayout(self.input_layout)
        
        self.main_layout.addWidget(self.container)

        # Close on Escape — routed through controller, not direct hide
        QShortcut(QKeySequence("Esc"), self).activated.connect(self.close_requested.emit)

    def paintEvent(self, event):
        # Translucent background is handled by QWidget#container stylesheet
        super().paintEvent(event)

    def anchor_center(self):
        screen = self.screen().availableGeometry()
        x = screen.x() + (screen.width() - CHAT_WIDTH) // 2
        y = screen.y() + (screen.height() - self.height()) // 2
        self.move(x, y)

    def showEvent(self, event):
        self.input_field.setFocus()
        self.recalculate_geometry()
        super().showEvent(event)

    def submit_message(self):
        text = self.input_field.text().strip()
        if not text: return
        
        self.input_field.clear()
        self._conversation_gen += 1  # Invalidate any in-flight responses
        self.clear_chat()
        self.append_message(text, is_user=True)
        self.message_sent.emit(text)

    def append_message(self, text, is_user=False, is_system=False):
        bubble = MessageBubble(text, is_user, is_system)
        self.messages_layout.addWidget(bubble)
        # Force layout to calculate sizes for the new bubble
        self.messages_layout.activate()
        from PySide6.QtCore import QTimer
        QTimer.singleShot(0, self.recalculate_geometry)
        
        # Scroll to bottom
        scrollbar = self.scroll_area.verticalScrollBar()
        scrollbar.setValue(scrollbar.maximum())

    @Slot(str, int)
    @Slot(str)
    def receive_response(self, text, gen=None):
        """Display Echo's response. If gen is provided and doesn't match
        the current conversation generation, the response is silently
        dropped (it belongs to a previous, now-cleared conversation)."""
        if gen is not None and gen != self._conversation_gen:
            return  # Stale response from a previous question
        self.append_message(text, False)

    def recalculate_geometry(self):
        # Calculate required height based on messages
        if self.messages_layout.count() == 0:
            self.scroll_area.hide()
            target_h = MIN_CHAT_HEIGHT
        else:
            self.scroll_area.show()
            width = self.scroll_area.viewport().width()
            if width <= 0:
                width = CHAT_WIDTH - 30 # fallback for initial layout
            content_h = self.messages_layout.heightForWidth(width)
            if content_h <= 0:
                content_h = self.messages_container.sizeHint().height()
            input_h = 60 # Approx input height + margins
            target_h = content_h + input_h + 35 # padding
            target_h = max(MIN_CHAT_HEIGHT, min(target_h, MAX_CHAT_HEIGHT))
        
        if target_h != self.height():
            self.animate_to_height(target_h)

    def animate_to_height(self, h):
        self.anim = QPropertyAnimation(self, b"geometry")
        self.anim.setDuration(200)
        self.anim.setEasingCurve(QEasingCurve.OutCubic)
        
        # Grow vertically, keeping centered or expanding upwards?
        # Standard chat windows often expand upwards if anchored to bottom, 
        # but since this floats center, we'll keep it centered.
        screen = self.screen().availableGeometry()
        x = self.x()
        y = screen.y() + (screen.height() - h) // 2
        
        self.anim.setEndValue(QRect(x, y, CHAT_WIDTH, h))
        self.anim.start()

    def clear_chat(self):
        while self.messages_layout.count():
            child = self.messages_layout.takeAt(0)
            if child.widget():
                child.widget().deleteLater()
        self.recalculate_geometry()

    def dragEnterEvent(self, event):
        if event.mimeData().hasUrls():
            event.acceptProposedAction()

    def dropEvent(self, event):
        urls = event.mimeData().urls()
        if not urls:
            return

        from execution.documents import SecureDocumentReader

        for url in urls:
            path = url.toLocalFile()
            if not path:
                continue

            try:
                SecureDocumentReader._validate_file(path)
                # If valid, append the path to the input field
                current_text = self.input_field.text()
                if current_text and not current_text.endswith(" "):
                    current_text += " "
                self.input_field.setText(current_text + f'"{path}" ')
            except Exception as e:
                # If invalid, show a system error bubble
                self.append_message(f"Error: {str(e)}", is_system=True)
