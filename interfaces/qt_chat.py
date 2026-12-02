"""
interfaces/qt_chat.py

PySide6 implementation of the Echo Chat window.
Handles dynamic resizing based on content and fluid animations.
"""
import time

from PySide6.QtWidgets import (QWidget, QVBoxLayout, QHBoxLayout, QLabel,
                               QLineEdit, QPushButton, QScrollArea, QFrame)
from PySide6.QtCore import Qt, QPropertyAnimation, QRect, QEasingCurve, Signal, Slot, QTimer, QPoint
from PySide6.QtGui import QColor, QPainter, QPainterPath, QFont, QShortcut, QKeySequence

CHAT_WIDTH = 390
MAX_CHAT_HEIGHT = 600
MIN_CHAT_HEIGHT = 70 # Just enough for input field

class MessageBubble(QFrame):
    def __init__(self, text, is_user=False, is_system=False, is_proactive=False):
        super().__init__()
        self._text = str(text)
        self._is_user = bool(is_user)
        self._is_system = bool(is_system)
        self._is_proactive = bool(is_proactive)
        
        self._layout = QVBoxLayout(self)
        self._layout.setContentsMargins(12, 8, 12, 8)
        
        # Sender label
        sender_text = "SYSTEM EVENT" if is_proactive else ("System" if is_system else ("You" if is_user else "Echo"))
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
        self.text_label.setTextInteractionFlags(Qt.TextSelectableByMouse | Qt.LinksAccessibleByMouse)

        # Ensure the label can expand vertically for long text
        from PySide6.QtWidgets import QSizePolicy
        self.text_label.setSizePolicy(QSizePolicy.Preferred, QSizePolicy.MinimumExpanding)
        self.setSizePolicy(QSizePolicy.Preferred, QSizePolicy.MinimumExpanding)
        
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
    user_typing = Signal(bool)

    def __init__(self, brain=None):
        super().__init__()
        self.brain = brain
        self._restart_notice = None
        self._conversation_gen = 0  # Incremented on each new user submission
        self._request_started_at = {}
        self._response_emitted_at = {}
        self._pinned_to_bottom = True
        self._adjusting_scroll = False
        self._last_user_bubble = None
        self._last_assistant_bubble = None
        self._history_loaded = False
        self._streaming_bubbles = {}
        self._streaming_texts = {}
        self._streaming_first_chunk_at = {}
        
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
        self.scroll_area.setStyleSheet("""
            QScrollArea {
                background: transparent;
                border: none;
            }
            QScrollBar:vertical {
                background: transparent;
                width: 6px;
                margin: 0px;
            }
            QScrollBar::handle:vertical {
                background: rgba(255, 255, 255, 0.25);
                border-radius: 3px;
                min-height: 24px;
            }
            QScrollBar::handle:vertical:hover {
                background: rgba(255, 255, 255, 0.45);
            }
            QScrollBar::add-line:vertical, QScrollBar::sub-line:vertical {
                height: 0px;
                background: none;
            }
            QScrollBar::add-page:vertical, QScrollBar::sub-page:vertical {
                background: none;
            }
        """)
        self.scroll_area.setVerticalScrollBarPolicy(Qt.ScrollBarAsNeeded)
        
        self.messages_container = QWidget()
        self.messages_container.setStyleSheet("background: transparent;")
        self.messages_layout = QVBoxLayout(self.messages_container)
        self.messages_layout.setAlignment(Qt.AlignTop)
        self.messages_layout.setSpacing(10)
        
        self.scroll_area.setWidget(self.messages_container)

        # Track scrollbar range and user scrolling
        sb = self.scroll_area.verticalScrollBar()
        sb.rangeChanged.connect(self._on_scroll_range_changed)
        sb.valueChanged.connect(self._on_scroll_value_changed)
        
        # Status Label for loading/thinking states
        self.status_label = QLabel("")
        self.status_label.setStyleSheet("color: #a1a1aa; font-style: italic; font-size: 11px;")
        self.status_label.setAlignment(Qt.AlignCenter)
        self.status_label.hide()

        # Modern Floating Chat Composer
        from interfaces.qt_composer import ChatComposer, extract_attachment_context, validate_attachment
        self.composer = ChatComposer(self)
        self.input_field = self.composer.input_field
        self.send_btn = self.composer.send_btn
        self.composer.message_submitted.connect(self._on_composer_submit)
        self.composer.user_typing.connect(self.user_typing.emit)
        self.composer.composer_resized.connect(self.recalculate_geometry)

        self._typing_timer = QTimer(self)
        self._typing_timer.setSingleShot(True)
        self._typing_timer.setInterval(2000)
        self._typing_timer.timeout.connect(self._on_typing_idle)
        self.input_field.textEdited.connect(self._on_user_text_edited)
        
        self.container_layout.addWidget(self.scroll_area)
        self.container_layout.addWidget(self.status_label)
        self.container_layout.addWidget(self.composer)
        
        self.main_layout.addWidget(self.container)

        # Close on Escape — routed through controller, not direct hide
        QShortcut(QKeySequence("Esc"), self).activated.connect(self.close_requested.emit)

    def paintEvent(self, event):
        # Translucent background is handled by QWidget#container stylesheet
        super().paintEvent(event)

    def mousePressEvent(self, event):
        if event.button() == Qt.LeftButton:
            # We only drag if clicking on the window itself, not on active children like QLineEdit
            child = self.childAt(event.position().toPoint())
            if not child or child.objectName() == "container" or child == self:
                self.drag_pos = event.globalPosition().toPoint() - self.frameGeometry().topLeft()
                event.accept()

    def mouseMoveEvent(self, event):
        if event.buttons() == Qt.LeftButton and hasattr(self, 'drag_pos'):
            self.move(event.globalPosition().toPoint() - self.drag_pos)
            event.accept()

    def anchor_center(self):
        screen = self.screen().availableGeometry()
        x = screen.x() + (screen.width() - CHAT_WIDTH) // 2
        y = screen.y() + (screen.height() - self.height()) // 2
        self.move(x, y)

    def showEvent(self, event):
        self._ensure_latest_exchange_loaded()
        self._prune_to_latest_exchange()
        self.input_field.setFocus()
        self.recalculate_geometry()
        QTimer.singleShot(0, self._adjust_scroll_position)
        super().showEvent(event)

    def resizeEvent(self, event):
        super().resizeEvent(event)
        if self._pinned_to_bottom:
            self._adjust_scroll_position()

    def submit_message(self):
        """Submits message through the composer."""
        self.composer.submit()

    def _on_composer_submit(self, text: str, attachments: list):
        if not text and not attachments:
            return

        from interfaces.qt_composer import extract_attachment_context

        self._typing_timer.stop()
        self._conversation_gen += 1  # Invalidate any in-flight responses
        self._request_started_at[self._conversation_gen] = time.perf_counter()
        self._restart_notice = None
        self._pinned_to_bottom = True

        context = extract_attachment_context(attachments)
        if context:
            full_message = f"{text}\n\n{context}".strip() if text else context
        else:
            full_message = text

        if attachments:
            att_names = ", ".join(a.name for a in attachments)
            visual_text = f"{text}\n\n📎 {att_names}".strip() if text else f"📎 {att_names}"
        else:
            visual_text = text

        self.append_message(visual_text, is_user=True)
        self.message_sent.emit(full_message)
        self.user_typing.emit(False)

    def _on_user_text_edited(self, _text):
        self.user_typing.emit(True)
        self._typing_timer.start()

    def _on_typing_idle(self):
        # Keep draft text protected even when the user pauses to think.
        self.user_typing.emit(bool(self.input_field.text().strip()))

    def append_message(self, text, is_user=False, is_system=False, is_proactive=False):
        text = str(text)
        is_user = bool(is_user)
        is_system = bool(is_system)
        is_proactive = bool(is_proactive)

        # Avoid duplicating consecutive identical bubbles
        if self.messages_layout.count() > 0:
            last_item = self.messages_layout.itemAt(self.messages_layout.count() - 1)
            last_widget = last_item.widget() if last_item else None
            if (
                isinstance(last_widget, MessageBubble)
                and getattr(last_widget, "_text", None) == text
                and getattr(last_widget, "_is_user", None) == is_user
                and getattr(last_widget, "_is_system", None) == is_system
                and getattr(last_widget, "_is_proactive", None) == is_proactive
            ):
                return

        bubble = MessageBubble(text, is_user, is_system, is_proactive)
        self.messages_layout.addWidget(bubble)
        # Force layout to calculate sizes for the new bubble
        self.messages_layout.activate()

        if is_user:
            self._last_user_bubble = bubble
            self._last_assistant_bubble = None
            self._pinned_to_bottom = True
        elif not is_system and not is_proactive:
            self._last_assistant_bubble = bubble

        # When a reply, proactive opening, or system notice arrives,
        # prune older messages from visible chat area so only the latest exchange remains.
        if not is_user:
            self._prune_to_latest_exchange()

        from PySide6.QtCore import QTimer
        QTimer.singleShot(0, self.recalculate_geometry)
        QTimer.singleShot(0, self._adjust_scroll_position)

    def _ensure_latest_exchange_loaded(self):
        """If the chat window is empty (e.g. fresh launch), load ONLY the single
        latest exchange from persistent conversation memory.
        Does not restore older history, keeping the visible chat presentation minimal.
        """
        if self._history_loaded or self.messages_layout.count() > 0:
            return
        self._history_loaded = True
        if not self.brain:
            return
        memory = getattr(self.brain, "memory", None)
        conv_mem = getattr(memory, "conversation", None)
        if not conv_mem:
            return
        load_fn = getattr(conv_mem, "load", None)
        if not callable(load_fn):
            return
        try:
            history = load_fn()
            if not history or not isinstance(history, list):
                return
            latest = history[-1]
            if not isinstance(latest, dict):
                return
            user_msg = latest.get("user")
            asst_msg = latest.get("assistant")
            if user_msg:
                self.append_message(user_msg, is_user=True)
            if asst_msg:
                self.append_message(asst_msg, is_user=False)
        except Exception as exc:
            print(f"[EchoUI] Failed to load latest conversation exchange: {exc}")

    def _prune_to_latest_exchange(self):
        """Ensure the visible chatbox displays only the latest message exchange:
        the latest user message and its corresponding assistant reply (or the
        in-flight user question while generating, or a single proactive/notice bubble).
        Older message widgets are cleanly unparented and scheduled for deletion.
        This is purely a visual presentation cleanup and does not delete or alter
        persistent conversation memory, profile memory, or database history.
        """
        bubbles = []
        for i in range(self.messages_layout.count()):
            item = self.messages_layout.itemAt(i)
            w = item.widget() if item else None
            if isinstance(w, MessageBubble):
                bubbles.append(w)

        if not bubbles:
            return

        # Find the latest user bubble index
        last_user_idx = None
        for idx in range(len(bubbles) - 1, -1, -1):
            if getattr(bubbles[idx], "_is_user", False):
                last_user_idx = idx
                break

        if last_user_idx is not None:
            # Keep the latest user bubble and at most the latest reply after it
            bubbles_to_keep = {bubbles[last_user_idx]}
            if len(bubbles) > last_user_idx + 1:
                bubbles_to_keep.add(bubbles[-1])
        else:
            # No user bubble (e.g. proactive greeting or restart notice): keep newest bubble
            bubbles_to_keep = {bubbles[-1]}

        # Safely remove and delete all older bubbles from layout
        for i in range(self.messages_layout.count() - 1, -1, -1):
            item = self.messages_layout.itemAt(i)
            w = item.widget() if item else None
            if w and w not in bubbles_to_keep:
                self.messages_layout.takeAt(i)
                w.hide()
                w.setParent(None)
                w.deleteLater()

        # Update last bubble references
        self._last_user_bubble = None
        self._last_assistant_bubble = None
        for i in range(self.messages_layout.count()):
            item = self.messages_layout.itemAt(i)
            w = item.widget() if item else None
            if isinstance(w, MessageBubble):
                if getattr(w, "_is_user", False):
                    self._last_user_bubble = w
                elif not getattr(w, "_is_system", False) and not getattr(w, "_is_proactive", False):
                    self._last_assistant_bubble = w

    def append_restart_notice(self, text):
        """Keep the replacement's restart result visible when the chat reopens."""
        text = str(text)
        if self._restart_notice == text:
            return
        self._restart_notice = text
        self.append_message(self._restart_notice)

    @Slot(str)
    def set_status(self, text):
        if text:
            self.status_label.setText(text)
            self.status_label.show()
        else:
            self.status_label.hide()
        self.recalculate_geometry()

    @Slot(str, int)
    def receive_chunk(self, chunk: str, gen: int):
        """Display streaming tokens incrementally as they arrive from the remote model."""
        if gen is not None and gen != self._conversation_gen:
            return
        if not chunk:
            return

        if gen not in self._streaming_bubbles:
            # First chunk for this generation: create the streaming bubble
            self._streaming_first_chunk_at[gen] = time.perf_counter()
            started_at = self._request_started_at.get(gen)
            if started_at is not None:
                ttft_ms = (self._streaming_first_chunk_at[gen] - started_at) * 1000
                print(f"[Echo UI Profiling] time_to_first_token_ms={ttft_ms:.1f}")
            self.status_label.hide()
            bubble = MessageBubble(chunk, is_user=False)
            self.messages_layout.addWidget(bubble)
            self.messages_layout.activate()
            self._streaming_bubbles[gen] = bubble
            self._streaming_texts[gen] = str(chunk)
            self._last_assistant_bubble = bubble
            self._pinned_to_bottom = True
            self._prune_to_latest_exchange()
            QTimer.singleShot(0, self.recalculate_geometry)
            QTimer.singleShot(0, self._adjust_scroll_position)
        else:
            bubble = self._streaming_bubbles[gen]
            self._streaming_texts[gen] += str(chunk)
            bubble.text_label.setText(self._streaming_texts[gen])
            self.recalculate_geometry()
            if self._pinned_to_bottom:
                self._adjust_scroll_position()

    @Slot(int)
    def reset_stream(self, gen: int):
        """Reset streaming state for this generation (e.g. fallback triggered after partial stream)."""
        if gen is not None and gen != self._conversation_gen:
            return
        if gen in self._streaming_bubbles:
            self._streaming_texts[gen] = ""
            self._streaming_bubbles[gen].text_label.setText("")
            self.status_label.setText("Thinking...")
            self.status_label.show()
            self.recalculate_geometry()

    @Slot(str, int)
    @Slot(str)
    def receive_response(self, text, gen=None):
        """Display Echo's response. If gen is provided and doesn't match
        the current conversation generation, the response is silently
        dropped (it belongs to a previous, now-cleared conversation)."""
        emitted_at = self._response_emitted_at.pop(gen, None) if gen is not None else None
        started_at = self._request_started_at.pop(gen, None) if gen is not None else None
        if gen is not None and gen != self._conversation_gen:
            return  # Stale response from a previous question
        update_started_at = time.perf_counter()

        if gen is not None and gen in self._streaming_bubbles:
            bubble = self._streaming_bubbles.pop(gen)
            self._streaming_texts.pop(gen, None)
            self._streaming_first_chunk_at.pop(gen, None)
            bubble.text_label.setText(str(text))
            self._last_assistant_bubble = bubble
            self.recalculate_geometry()
            if self._pinned_to_bottom:
                self._adjust_scroll_position()
        else:
            self.append_message(text, False)

        update_ms = (time.perf_counter() - update_started_at) * 1000
        if emitted_at is not None:
            queue_ms = (update_started_at - emitted_at) * 1000
            total_ms = (time.perf_counter() - started_at) * 1000 if started_at is not None else 0
            print(
                f"[Echo UI Profiling] signal_queue_ms={queue_ms:.1f} "
                f"display_update_ms={update_ms:.1f} total_submit_to_display_ms={total_ms:.1f}"
            )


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
            # Ensure content_h covers all active bubbles' sizeHints
            bubbles = [self.messages_layout.itemAt(i).widget() for i in range(self.messages_layout.count()) if self.messages_layout.itemAt(i).widget()]
            if bubbles:
                bubble_sum = sum(b.sizeHint().height() for b in bubbles) + (len(bubbles) - 1) * self.messages_layout.spacing()
                content_h = max(content_h, bubble_sum)
            composer_h = max(60, self.composer.sizeHint().height() if hasattr(self, 'composer') else 60)
            status_h = (self.status_label.sizeHint().height() + 6) if self.status_label.isVisible() else 0
            target_h = content_h + composer_h + status_h + 35 # padding
            target_h = max(MIN_CHAT_HEIGHT, min(target_h, MAX_CHAT_HEIGHT))
        
        if target_h != self.height():
            self.animate_to_height(target_h)

    def animate_to_height(self, h):
        if hasattr(self, 'anim') and self.anim and self.anim.state() == QPropertyAnimation.State.Running:
            self.anim.stop()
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
        self.anim.finished.connect(self._adjust_scroll_position)
        self.anim.start()

    def clear_chat(self):
        while self.messages_layout.count():
            child = self.messages_layout.takeAt(0)
            if child.widget():
                child.widget().hide()
                child.widget().setParent(None)
                child.widget().deleteLater()
        self._last_user_bubble = None
        self._last_assistant_bubble = None
        self._streaming_bubbles.clear()
        self._streaming_texts.clear()
        self._streaming_first_chunk_at.clear()
        self._pinned_to_bottom = True
        self._history_loaded = False
        if self._restart_notice:
            self.append_message(self._restart_notice)
        self.recalculate_geometry()

    def _on_scroll_range_changed(self, min_val, max_val):
        if self._pinned_to_bottom:
            self._adjust_scroll_position()

    def _on_scroll_value_changed(self, value):
        if self._adjusting_scroll:
            return
        sb = self.scroll_area.verticalScrollBar()
        if sb.maximum() > 0:
            if value < sb.maximum() - 15:
                self._pinned_to_bottom = False
            else:
                self._pinned_to_bottom = True

    def _adjust_scroll_position(self):
        sb = self.scroll_area.verticalScrollBar()
        if sb.maximum() <= 0:
            return
        if not self._pinned_to_bottom:
            return

        vp_h = self.scroll_area.viewport().height()
        if vp_h <= 0:
            return

        u_b = self._last_user_bubble
        a_b = self._last_assistant_bubble

        if u_b is not None and a_b is not None:
            try:
                if u_b.isVisible() and a_b.isVisible() and u_b.parent() and a_b.parent():
                    u_pos = u_b.mapTo(self.messages_container, QPoint(0, 0)).y()
                    u_h = u_b.height()
                    a_pos = a_b.mapTo(self.messages_container, QPoint(0, 0)).y()
                    a_h = a_b.height()

                    pair_top = u_pos
                    pair_bottom = a_pos + a_h
                    pair_h = pair_bottom - pair_top

                    if pair_h <= vp_h:
                        # Latest question and answer fit together in the viewport.
                        # Align to show both, ensuring user question top is never scrolled off.
                        ideal_top = max(0, min(u_pos, pair_top - 8))
                        target = max(0, min(sb.maximum(), ideal_top))
                        self._adjusting_scroll = True
                        try:
                            sb.setValue(target)
                        finally:
                            self._adjusting_scroll = False
                        return
                    elif a_h <= vp_h:
                        # Pair doesn't fit, but latest response fits: show the response
                        margin = 8
                        target = max(0, pair_bottom + margin - vp_h)
                        self._adjusting_scroll = True
                        try:
                            sb.setValue(max(0, min(sb.maximum(), target)))
                        finally:
                            self._adjusting_scroll = False
                        return
            except Exception:
                pass

        # Long response or single bubble: pin to bottom
        self._adjusting_scroll = True
        try:
            sb.setValue(sb.maximum())
        finally:
            self._adjusting_scroll = False

    def dragEnterEvent(self, event):
        if event.mimeData().hasUrls():
            event.acceptProposedAction()

    def dropEvent(self, event):
        urls = event.mimeData().urls()
        if not urls:
            return

        from execution.documents import SecureDocumentReader
        from interfaces.qt_composer import validate_attachment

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
                # Also attach chip in composer
                try:
                    att = validate_attachment(path)
                    self.composer.tray.add(att)
                except Exception:
                    pass
            except Exception as e:
                # If invalid, show a system error bubble
                self.append_message(f"Error: {str(e)}", is_system=True)
