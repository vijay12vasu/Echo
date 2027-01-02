"""
interfaces/qt_chat.py

PySide6 implementation of the Echo Chat window.
Handles dynamic resizing based on content and fluid animations.
"""
import ctypes
import html
import json
import os
import re
import time
import uuid

import psutil


def get_windows_boot_timestamp() -> int:
    """Return the current Windows boot timestamp in epoch seconds."""
    try:
        return int(psutil.boot_time())
    except Exception:
        try:
            tick_ms = ctypes.windll.kernel32.GetTickCount64()
            return max(0, int(time.time() - (tick_ms / 1000.0)))
        except Exception:
            return 0

from config.constants import DATABASE_DIR, UI_STATE_FILE
from config.settings import CHAT_IDLE_CLEAR_MINUTES

from PySide6.QtWidgets import (QApplication, QWidget, QVBoxLayout, QHBoxLayout, QLabel,
                               QLineEdit, QPushButton, QScrollArea, QFrame)
from PySide6.QtCore import Qt, QPropertyAnimation, QRect, QEasingCurve, Signal, Slot, QTimer, QPoint
from PySide6.QtGui import QColor, QPainter, QPainterPath, QFont, QShortcut, QKeySequence

CHAT_WIDTH = 390
MAX_CHAT_HEIGHT = 600
MIN_CHAT_HEIGHT = 70 # Just enough for input field

_MARKDOWN_INLINE_RE = re.compile(r"\*\*[^*\n]+?\*\*|__[^_\n]+?__|`[^`\n]+`")


def _format_code_span(match) -> str:
    content = match.group(1)
    if len(content) > 22:
        content = re.sub(r"([\\/_.-])", r"\1<wbr>", content)
    return (
        '<code style="background-color: rgba(255, 255, 255, 0.08); padding: 1px 4px; '
        'border-radius: 4px; word-wrap: break-word; overflow-wrap: anywhere;">'
        f"{content}</code>"
    )


def format_bubble_text(text: str):
    """Render inline Markdown (**bold**, __bold__, `code`) cleanly as Qt rich text.

    Plain strings without inline Markdown stay Qt.PlainText so callers/tests
    reading ``text_label.text()`` receive exact unescaped text.
    """
    raw = str(text)
    if not _MARKDOWN_INLINE_RE.search(raw):
        return raw, Qt.PlainText

    escaped = html.escape(raw)
    escaped = re.sub(r"`([^`\n]+)`", _format_code_span, escaped)
    escaped = re.sub(r"\*\*([^*\n]+?)\*\*", r"<b>\1</b>", escaped)
    escaped = re.sub(r"__([^_\n]+?)__", r"<b>\1</b>", escaped)
    escaped = escaped.replace("\n", "<br>")
    return f"<div style='word-wrap: break-word; overflow-wrap: anywhere;'>{escaped}</div>", Qt.RichText

class MessageBubble(QFrame):
    copy_requested = Signal(str)
    reply_requested = Signal(str, str)

    def __init__(self, text, is_user=False, is_system=False, is_proactive=False):
        super().__init__()
        self._text = str(text)
        self._is_user = bool(is_user)
        self._is_system = bool(is_system)
        self._is_proactive = bool(is_proactive)
        
        self._layout = QVBoxLayout(self)
        self._layout.setContentsMargins(12, 8, 12, 8)
        
        # Sender header + subtle hover actions (Copy + Reply)
        sender_text = "SYSTEM EVENT" if is_proactive else ("System" if is_system else ("You" if is_user else "Echo"))
        self._sender_text = sender_text
        sender_color = '#ef4444' if is_system else ('#a78bfa' if is_user else '#7b5cff')

        header_row = QHBoxLayout()
        header_row.setContentsMargins(0, 0, 0, 0)
        header_row.setSpacing(6)

        sender = QLabel(sender_text)
        sender.setStyleSheet(f"""
            color: {sender_color};
            font-size: 11px;
            font-weight: bold;
            background: transparent;
        """)
        header_row.addWidget(sender)
        header_row.addStretch()

        self.actions_widget = QWidget(self)
        self.actions_widget.setStyleSheet("background: transparent;")
        actions_layout = QHBoxLayout(self.actions_widget)
        actions_layout.setContentsMargins(0, 0, 0, 0)
        actions_layout.setSpacing(4)

        action_btn_css = """
            QPushButton {
                background-color: rgba(255, 255, 255, 0.08);
                color: #a1a1aa;
                border: none;
                border-radius: 6px;
                padding: 1px 6px;
                font-size: 10px;
                font-weight: 500;
            }
            QPushButton:hover {
                background-color: rgba(255, 255, 255, 0.16);
                color: #f4f4f5;
            }
        """
        self.copy_btn = QPushButton("Copy", self.actions_widget)
        self.copy_btn.setCursor(Qt.PointingHandCursor)
        self.copy_btn.setStyleSheet(action_btn_css)
        self.copy_btn.clicked.connect(self.copy_bubble_text)
        actions_layout.addWidget(self.copy_btn)

        self.reply_btn = QPushButton("Reply", self.actions_widget)
        self.reply_btn.setCursor(Qt.PointingHandCursor)
        self.reply_btn.setStyleSheet(action_btn_css)
        self.reply_btn.clicked.connect(self._on_reply_clicked)
        actions_layout.addWidget(self.reply_btn)
        self.actions_widget.hide()
        header_row.addWidget(self.actions_widget)

        self._layout.addLayout(header_row)
        
        # Message text — use QLabel with word wrap.
        # QLabel respects stylesheet `color` property directly,
        # unlike QTextEdit.setHtml() which renders in HTML-default black.
        self.text_label = QLabel()
        self.text_label.setWordWrap(True)
        self.text_label.setMaximumWidth(CHAT_WIDTH - 64)
        self.text_label.setTextInteractionFlags(Qt.TextSelectableByMouse | Qt.LinksAccessibleByMouse)
        self.set_text(self._text)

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

    def set_text(self, text):
        self._text = str(text)
        formatted, fmt = format_bubble_text(self._text)
        self.text_label.setTextFormat(fmt)
        self.text_label.setText(formatted)

    def copy_bubble_text(self):
        app = QApplication.instance()
        if app is not None and app.clipboard() is not None:
            app.clipboard().setText(self._text)
        self.copy_requested.emit(self._text)
        self.copy_btn.setText("Copied")
        QTimer.singleShot(1100, lambda: self.copy_btn.setText("Copy") if not self.isHidden() else None)

    def _on_reply_clicked(self):
        self.reply_requested.emit(self._sender_text, self._text)

    def enterEvent(self, event):
        if not self._is_system and not self._is_proactive:
            self.actions_widget.show()
        super().enterEvent(event)

    def leaveEvent(self, event):
        self.actions_widget.hide()
        super().leaveEvent(event)

class ChatWindow(QWidget):
    message_sent = Signal(str)
    close_requested = Signal()  # Emitted when user presses Escape
    user_typing = Signal(bool)

    def __init__(self, brain=None, ui_state_file=None, is_self_restart: bool = False):
        super().__init__()
        self.brain = brain
        self._ui_state_file = ui_state_file
        self._is_self_restart = bool(is_self_restart)
        self._idle_clear_minutes = CHAT_IDLE_CLEAR_MINUTES
        self._restoring_history = False
        self._last_interaction_ts, self._last_boot_time = self._load_interaction_state()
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
        self._stream_max_height = 0
        self._locked_x = None
        self._stream_reflow_timer = QTimer(self)
        self._stream_reflow_timer.setSingleShot(True)
        self._stream_reflow_timer.setInterval(40)
        self._stream_reflow_timer.timeout.connect(self._flush_stream_reflow)
        self._idle_check_timer = QTimer(self)
        self._idle_check_timer.setInterval(60_000)
        self._idle_check_timer.timeout.connect(self.apply_idle_reset_if_expired)
        
        self.setWindowFlags(Qt.FramelessWindowHint | Qt.WindowStaysOnTopHint | Qt.Tool)
        self.setAttribute(Qt.WA_TranslucentBackground)
        self.setAcceptDrops(True)
        
        self.init_ui()
        self.resize(CHAT_WIDTH, MIN_CHAT_HEIGHT)
        self.anchor_center()
        self.apply_reboot_reset_on_startup()
        self.hide()

    def init_ui(self):
        self.main_layout = QVBoxLayout(self)
        self.main_layout.setContentsMargins(0, 0, 0, 0)
        
        # Deeper obsidian signature container for Primary Main Echo window
        self.container = QWidget()
        self.container.setStyleSheet("""
            QWidget#container {
                background-color: rgba(15, 15, 20, 248);
                border-radius: 16px;
                border: 1px solid rgba(139, 92, 246, 0.30);
            }
        """)
        self.container.setObjectName("container")
        self.container_layout = QVBoxLayout(self.container)
        self.container_layout.setContentsMargins(15, 18, 15, 15)
        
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
        self.scroll_area.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        
        self.messages_container = QWidget()
        self.messages_container.setStyleSheet("background: transparent;")
        self.messages_layout = QVBoxLayout(self.messages_container)
        self.messages_layout.setContentsMargins(0, 8, 0, 8)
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
            if not child or child.objectName() in {"container", "temp_header"} or child == self:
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
        self.apply_idle_reset_if_expired()
        self._ensure_latest_exchange_loaded()
        self._is_self_restart = False
        self._prune_to_latest_exchange()
        if not self._idle_check_timer.isActive():
            self._idle_check_timer.start()
        self.input_field.setFocus()
        self.recalculate_geometry()
        QTimer.singleShot(0, self._adjust_scroll_position)
        super().showEvent(event)

    def hideEvent(self, event):
        self._idle_check_timer.stop()
        super().hideEvent(event)

    def closeEvent(self, event):
        self._idle_check_timer.stop()
        super().closeEvent(event)

    def set_self_restart(self, enabled: bool = True):
        """Mark whether this instance launched via an in-session Echo self-restart handoff."""
        self._is_self_restart = bool(enabled)

    @staticmethod
    def _current_boot_time() -> float:
        return float(get_windows_boot_timestamp())

    def _effective_ui_state_path(self) -> str:
        return str(self._ui_state_file or UI_STATE_FILE)

    def _load_interaction_state(self) -> tuple[float | None, float | None]:
        path = self._effective_ui_state_path()
        default_prod_path = os.path.normcase(os.path.abspath(os.path.join(DATABASE_DIR, "ui_state.json")))
        target_norm = os.path.normcase(os.path.abspath(path))
        if "PYTEST_CURRENT_TEST" in os.environ and self._ui_state_file is None and target_norm == default_prod_path:
            return None, None
        try:
            if not os.path.isfile(path):
                return None, None
            with open(path, "r", encoding="utf-8") as f:
                data = json.load(f)
            if not isinstance(data, dict):
                return None, None
            raw_ts = data.get("last_interaction_ts")
            raw_boot = data.get("windows_boot_time")
            if raw_boot is None:
                raw_boot = data.get("last_boot_time")
            ts = float(raw_ts) if raw_ts is not None else None
            boot = float(raw_boot) if raw_boot is not None else None
            return ts, boot
        except Exception:
            return None, None

    def _save_interaction_state(self, *, cleared_visible_bubbles: bool = False):
        path = self._effective_ui_state_path()
        default_prod_path = os.path.normcase(os.path.abspath(os.path.join(DATABASE_DIR, "ui_state.json")))
        target_norm = os.path.normcase(os.path.abspath(path))
        if "PYTEST_CURRENT_TEST" in os.environ and self._ui_state_file is None and target_norm == default_prod_path:
            return
        try:
            os.makedirs(os.path.dirname(path), exist_ok=True)
            data = {}
            if os.path.isfile(path):
                with open(path, "r", encoding="utf-8") as f:
                    loaded = json.load(f)
                if isinstance(loaded, dict):
                    data = loaded
            data["last_interaction_ts"] = self._last_interaction_ts
            data["last_boot_time"] = self._last_boot_time
            data["windows_boot_time"] = (
                int(self._last_boot_time)
                if self._last_boot_time is not None
                else get_windows_boot_timestamp()
            )
            if cleared_visible_bubbles:
                data["visible_bubbles"] = []
            with open(path, "w", encoding="utf-8") as f:
                json.dump(data, f, indent=2)
        except Exception:
            pass

    def record_interaction(self, *, now: float = None, boot_time: float = None):
        """Record timestamp and Windows boot session of the latest live chat interaction."""
        self._last_interaction_ts = float(time.time() if now is None else now)
        self._last_boot_time = float(int(self._current_boot_time() if boot_time is None else boot_time))
        self._save_interaction_state()

    def has_windows_rebooted(self, *, boot_time: float = None) -> bool:
        """Return True when stored Windows boot timestamp differs by >60s from current boot."""
        cur_boot = float(self._current_boot_time() if boot_time is None else boot_time)
        return bool(
            self._last_boot_time is not None
            and cur_boot > 0
            and abs(cur_boot - self._last_boot_time) > 60.0
        )

    def apply_reboot_reset_on_startup(self, *, boot_time: float = None) -> bool:
        """Start visible chat clean on a new Windows boot while leaving all long-term DBs intact."""
        cur_boot = float(self._current_boot_time() if boot_time is None else boot_time)
        if self.has_windows_rebooted(boot_time=cur_boot):
            self.clear_chat()
            self._history_loaded = True
            self._last_interaction_ts = None
            self._last_boot_time = float(int(cur_boot))
            self._save_interaction_state(cleared_visible_bubbles=True)
            return True
        if self._last_boot_time is None and cur_boot > 0:
            path = self._effective_ui_state_path()
            if os.path.isfile(path):
                self._last_boot_time = float(int(cur_boot))
                self._save_interaction_state()
        return False

    def should_clear_for_inactivity(self, *, now: float = None, boot_time: float = None) -> bool:
        """Return True when chat has been idle >= CHAT_IDLE_CLEAR_MINUTES or OS rebooted."""
        now_ts = float(time.time() if now is None else now)
        if self.has_windows_rebooted(boot_time=boot_time):
            return True
        if self._is_self_restart and not self._history_loaded:
            return False
        timeout_seconds = max(0.0, float(getattr(self, "_idle_clear_minutes", CHAT_IDLE_CLEAR_MINUTES)) * 60.0)
        if self._last_interaction_ts is not None and (now_ts - self._last_interaction_ts) >= timeout_seconds:
            return True
        return False

    def apply_idle_reset_if_expired(self, *, now: float = None, boot_time: float = None) -> bool:
        """Clear only visible UI bubbles after idle timeout or reboot, keeping all stored memory."""
        if not self.should_clear_for_inactivity(now=now, boot_time=boot_time):
            return False
        rebooted = self.has_windows_rebooted(boot_time=boot_time)
        self.clear_chat()
        self._history_loaded = True
        if rebooted:
            cur_boot = float(self._current_boot_time() if boot_time is None else boot_time)
            self._last_boot_time = float(int(cur_boot))
            self._last_interaction_ts = None
            self._save_interaction_state(cleared_visible_bubbles=True)
        return True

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
        # Cleanly supersede any stale in-flight streaming generation so rapid typing never interleaves bubbles
        self._cancel_stale_streams()
        self._conversation_gen += 1  # Invalidate any in-flight responses
        self._request_started_at[self._conversation_gen] = time.perf_counter()
        self._restart_notice = None
        self._pinned_to_bottom = True

        quote = self.composer.consume_submitted_quote() if hasattr(self.composer, "consume_submitted_quote") else None
        context = extract_attachment_context(attachments)
        if quote and text:
            q_sender, q_text = quote
            q_snippet = q_text if len(q_text) <= 240 else q_text[:237].rstrip() + "..."
            quoted_text = f'[Replying to {q_sender}: "{q_snippet}"]\n{text}'
        else:
            quoted_text = text

        if context:
            full_message = f"{quoted_text}\n\n{context}".strip() if quoted_text else context
        else:
            full_message = quoted_text

        if attachments:
            att_names = ", ".join(a.name for a in attachments)
            visual_text = f"{text}\n\n📎 {att_names}".strip() if text else f"📎 {att_names}"
        else:
            visual_text = text

        self.append_message(visual_text, is_user=True)
        self.record_interaction()
        self._emit_user_submission(full_message)
        self.user_typing.emit(False)

    def _cancel_stale_streams(self):
        """Drop any abandoned in-flight streaming widgets immediately on user interrupt."""
        self._stream_reflow_timer.stop()
        for old_gen, stale_bubble in list(self._streaming_bubbles.items()):
            self._streaming_texts.pop(old_gen, None)
            self._streaming_first_chunk_at.pop(old_gen, None)
            if isinstance(stale_bubble, MessageBubble):
                self.messages_layout.removeWidget(stale_bubble)
                stale_bubble.hide()
                stale_bubble.setParent(None)
                stale_bubble.deleteLater()
        self._streaming_bubbles.clear()
        self._stream_max_height = 0
        self._locked_x = None

    def _on_bubble_reply_requested(self, sender_label: str, text: str):
        if hasattr(self.composer, "set_reply_quote"):
            self.composer.set_reply_quote(sender_label, text)
        self.input_field.setFocus()

    def _emit_user_submission(self, full_message: str):
        self.message_sent.emit(full_message)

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
        bubble.reply_requested.connect(self._on_bubble_reply_requested)
        self.messages_layout.addWidget(bubble)
        # Force layout to calculate sizes for the new bubble
        self.messages_layout.activate()

        if is_user:
            self._last_user_bubble = bubble
            self._last_assistant_bubble = None
            self._pinned_to_bottom = True
        elif not is_system and not is_proactive:
            self._last_assistant_bubble = bubble

        # Prune older messages/notices immediately on every new bubble (user or reply)
        # so the chatbox holds at most 1 bubble while thinking and 2 with a reply.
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

    def has_working_placeholder(self) -> bool:
        """Return True when the active assistant bubble is an in-progress task placeholder."""
        bubble = getattr(self, "_last_assistant_bubble", None)
        if isinstance(bubble, MessageBubble):
            existing = str(getattr(bubble, "_text", "") or "").lower()
            return "working on your task" in existing or "confirmation received" in existing
        return False

    @Slot(str)
    def replace_latest_working_bubble(self, text: str, *, append_if_missing: bool = False) -> bool:
        """Replace an in-progress task placeholder bubble with its terminal status/error."""
        text = str(text or "").strip()
        if not text:
            return False
        if self.has_working_placeholder():
            bubble = self._last_assistant_bubble
            bubble.set_text(text)
            self.recalculate_geometry()
            QTimer.singleShot(0, self._adjust_scroll_position)
            return True
        if append_if_missing:
            self.append_message(text)
            return True
        return False

    @Slot(str)
    def set_status(self, text):
        if text:
            self.status_label.setText(text)
            self.status_label.show()
        else:
            self.status_label.clear()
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
            # Stop any in-flight resize animation and lock x/monotonic height baseline
            if hasattr(self, "anim") and self.anim and self.anim.state() == QPropertyAnimation.State.Running:
                self.anim.stop()
            self._locked_x = self.x()
            self._stream_max_height = max(MIN_CHAT_HEIGHT, self.height())
            self.status_label.hide()
            bubble = MessageBubble(chunk, is_user=False)
            bubble.reply_requested.connect(self._on_bubble_reply_requested)
            self.messages_layout.addWidget(bubble)
            self.messages_layout.activate()
            self._streaming_bubbles[gen] = bubble
            self._streaming_texts[gen] = str(chunk)
            self._last_assistant_bubble = bubble
            self._pinned_to_bottom = True
            self._prune_to_latest_exchange()
            self._apply_stream_geometry()
        else:
            bubble = self._streaming_bubbles[gen]
            self._streaming_texts[gen] += str(chunk)
            bubble.set_text(self._streaming_texts[gen])
            if not self._stream_reflow_timer.isActive():
                self._stream_reflow_timer.start()

    def _flush_stream_reflow(self):
        if self._streaming_bubbles:
            self._apply_stream_geometry()

    def _compute_target_height(self) -> int:
        if self.messages_layout.count() == 0:
            self.scroll_area.hide()
            return MIN_CHAT_HEIGHT
        self.scroll_area.show()
        width = self.scroll_area.viewport().width()
        if width <= 0:
            width = CHAT_WIDTH - 30
        self.messages_layout.activate()
        content_h = self.messages_layout.heightForWidth(width)
        if content_h <= 0:
            content_h = self.messages_container.sizeHint().height()
        bubbles = [
            self.messages_layout.itemAt(i).widget()
            for i in range(self.messages_layout.count())
            if self.messages_layout.itemAt(i).widget()
        ]
        if bubbles:
            bubble_sum = 0
            for b in bubbles:
                bh = b.heightForWidth(width) if b.hasHeightForWidth() else -1
                bubble_sum += max(bh, b.sizeHint().height())
            bubble_sum += (len(bubbles) - 1) * self.messages_layout.spacing()
            content_h = max(content_h, bubble_sum)
        composer_h = max(60, self.composer.sizeHint().height() if hasattr(self, 'composer') else 60)
        status_h = (self.status_label.sizeHint().height() + 6) if self.status_label.isVisible() else 0
        header_h = 0
        if hasattr(self, "temp_header") and self.temp_header is not None and not self.temp_header.isHidden():
            header_h = max(28, self.temp_header.sizeHint().height()) + 6
        target_h = content_h + composer_h + status_h + header_h + 38
        return max(MIN_CHAT_HEIGHT, min(target_h, MAX_CHAT_HEIGHT))

    def _apply_stream_geometry(self):
        """Apply monotonic, zero-jitter vertical growth during token streaming."""
        if hasattr(self, "anim") and self.anim and self.anim.state() == QPropertyAnimation.State.Running:
            self.anim.stop()
        needed_h = self._compute_target_height()
        self._stream_max_height = max(self._stream_max_height, self.height(), needed_h)
        target_h = self._stream_max_height
        x = self._locked_x if self._locked_x is not None else self.x()
        if target_h != self.height() or self.x() != x:
            screen = self.screen().availableGeometry()
            y = screen.y() + (screen.height() - target_h) // 2
            self.setGeometry(x, y, CHAT_WIDTH, target_h)
        if self._pinned_to_bottom:
            self._adjust_scroll_position()

    @Slot(int)
    def reset_stream(self, gen: int):
        """Reset streaming state for this generation (e.g. fallback triggered after partial stream)."""
        if gen is not None and gen != self._conversation_gen:
            return
        if gen in self._streaming_bubbles:
            self._stream_reflow_timer.stop()
            self._streaming_texts[gen] = ""
            self._stream_max_height = max(MIN_CHAT_HEIGHT, self.height())
            self._streaming_bubbles[gen].set_text("")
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
            self._stream_reflow_timer.stop()
            bubble = self._streaming_bubbles.pop(gen)
            self._streaming_texts.pop(gen, None)
            self._streaming_first_chunk_at.pop(gen, None)
            self._stream_max_height = 0
            self._locked_x = None
            bubble.set_text(str(text))
            self._last_assistant_bubble = bubble
            self.recalculate_geometry()
            if self._pinned_to_bottom:
                self._adjust_scroll_position()
        else:
            self.append_message(text, False)
        self.record_interaction()

        update_ms = (time.perf_counter() - update_started_at) * 1000
        if emitted_at is not None:
            queue_ms = (update_started_at - emitted_at) * 1000
            total_ms = (time.perf_counter() - started_at) * 1000 if started_at is not None else 0
            print(
                f"[Echo UI Profiling] signal_queue_ms={queue_ms:.1f} "
                f"display_update_ms={update_ms:.1f} total_submit_to_display_ms={total_ms:.1f}"
            )


    def recalculate_geometry(self):
        if self._streaming_bubbles:
            self._apply_stream_geometry()
            return
        target_h = self._compute_target_height()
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
        self._stream_reflow_timer.stop()
        self._stream_max_height = 0
        self._locked_x = None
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


def _shorten_temp_title(title: str) -> str:
    clean = " ".join(str(title or "").strip().split())
    if not clean:
        return ""
    return clean if len(clean) <= 28 else clean[:25].rstrip() + "..."


class TempChatWindow(ChatWindow):
    """Minimal, native developer secondary chatbox with zero badge clutter."""

    temp_message_sent = Signal(object, str)
    temp_closed = Signal(object)

    def __init__(
        self,
        brain=None,
        *,
        title: str = "",
        initial_body: str = "",
        tool_result=None,
        window_id: str = "",
        box_number: int = 1,
    ):
        self.is_temp_window = True
        self.window_id = window_id or f"temp-{uuid.uuid4().hex[:8]}"
        self.box_number = max(1, int(box_number or 1))
        self.temp_context_title = _shorten_temp_title(title)
        self.temp_context_body = str(initial_body or "")
        self.temp_context_tool_result = tool_result
        self._temp_turns = []

        super().__init__(brain=brain)
        self._history_loaded = True
        self.setWindowTitle(self.temp_context_title or "Echo")

        # Clean matte dark slate-charcoal surface with subtle 1px neutral hairline border
        self.container.setStyleSheet("""
            QWidget#container {
                background-color: rgba(25, 25, 31, 242);
                border-radius: 16px;
                border: 1px solid rgba(255, 255, 255, 0.08);
            }
        """)
        self.container_layout.setContentsMargins(15, 6, 15, 15)
        self.container_layout.setSpacing(4)

        # Ultra-slim seamless 28px draggable strip with ONLY a quiet flat top-right X button
        self.temp_header = QWidget(self.container)
        self.temp_header.setObjectName("temp_header")
        self.temp_header.setFixedHeight(28)
        self.temp_header.setStyleSheet("""
            QWidget#temp_header {
                background: transparent;
                border: none;
            }
        """)
        header_layout = QHBoxLayout(self.temp_header)
        header_layout.setContentsMargins(0, 0, 0, 0)
        header_layout.setSpacing(0)
        header_layout.addStretch()

        self.temp_close_btn = QPushButton("✕", self.temp_header)
        self.temp_close_btn.setObjectName("temp_close_btn")
        self.temp_close_btn.setToolTip("Close box")
        self.temp_close_btn.setFixedSize(24, 24)
        self.temp_close_btn.setCursor(Qt.PointingHandCursor)
        self.temp_close_btn.setStyleSheet("""
            QPushButton#temp_close_btn {
                color: #787886;
                background: transparent;
                border: none;
                border-radius: 6px;
                font-size: 12px;
                font-weight: normal;
            }
            QPushButton#temp_close_btn:hover {
                color: #F4F4F6;
                background-color: rgba(255, 255, 255, 0.09);
            }
        """)
        self.temp_close_btn.clicked.connect(self.close_temp_window)
        header_layout.addWidget(self.temp_close_btn)

        self.container_layout.insertWidget(0, self.temp_header)
        self.close_requested.connect(self.close_temp_window)

        if self.temp_context_body:
            self.append_message(self.temp_context_body, is_user=False)

    def _ensure_latest_exchange_loaded(self):
        self._history_loaded = True

    def _load_interaction_state(self) -> tuple[float | None, float | None]:
        return None, None

    def _save_interaction_state(self):
        return

    def _emit_user_submission(self, full_message: str):
        self.temp_message_sent.emit(self, full_message)

    def record_temp_turn(self, user_msg: str, reply_text: str):
        self._temp_turns.append((str(user_msg or ""), str(reply_text or "")))
        if len(self._temp_turns) > 4:
            self._temp_turns = self._temp_turns[-4:]

    def is_unused(self) -> bool:
        """Return True when this box has zero rendered messages and no pinned content."""
        if str(getattr(self, "temp_context_body", "") or "").strip():
            return False
        if getattr(self, "_temp_turns", None):
            return False
        if getattr(self, "_streaming_bubbles", None):
            return False
        for i in range(self.messages_layout.count()):
            if isinstance(self.messages_layout.itemAt(i).widget(), MessageBubble):
                return False
        return True

    def animate_to_height(self, h):
        if hasattr(self, 'anim') and self.anim and self.anim.state() == QPropertyAnimation.State.Running:
            self.anim.stop()
        self.anim = QPropertyAnimation(self, b"geometry")
        self.anim.setDuration(180)
        self.anim.setEasingCurve(QEasingCurve.OutCubic)

        screen = self.screen().availableGeometry()
        max_x = max(screen.x(), screen.x() + screen.width() - CHAT_WIDTH)
        max_y = max(screen.y(), screen.y() + screen.height() - h)
        x = max(screen.x(), min(self.x(), max_x))
        y = max(screen.y(), min(self.y(), max_y))
        self.anim.setEndValue(QRect(x, y, CHAT_WIDTH, h))
        self.anim.finished.connect(self._adjust_scroll_position)
        self.anim.start()

    @Slot()
    def close_temp_window(self):
        if getattr(self, "_temp_closing", False):
            return
        self._temp_closing = True
        self._idle_check_timer.stop()
        self.hide()
        self.temp_closed.emit(self)
        self.deleteLater()
