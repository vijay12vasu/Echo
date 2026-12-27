"""Native, minimal developer Memory Viewer & Editor UI for Echo."""

from PySide6.QtCore import Qt, Signal, Slot
from PySide6.QtGui import QKeySequence, QShortcut
from PySide6.QtWidgets import (
    QButtonGroup,
    QFrame,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QPlainTextEdit,
    QPushButton,
    QScrollArea,
    QSizeGrip,
    QStackedWidget,
    QVBoxLayout,
    QWidget,
)


_CONTAINER_STYLE = """
    QWidget#viewer_container {
        background-color: rgba(17, 17, 22, 250);
        border-radius: 14px;
        border: 1px solid rgba(255, 255, 255, 0.09);
    }
"""

_HEADER_STYLE = """
    QWidget#viewer_header {
        background: transparent;
        border-bottom: 1px solid rgba(255, 255, 255, 0.06);
    }
"""

_TAB_BTN_STYLE = """
    QPushButton {
        color: #8E8E9E;
        background: transparent;
        border: none;
        border-radius: 6px;
        padding: 4px 10px;
        font-size: 12px;
        font-weight: 500;
    }
    QPushButton:hover {
        color: #E4E4EA;
        background-color: rgba(255, 255, 255, 0.05);
    }
    QPushButton:checked {
        color: #F4F4F6;
        background-color: rgba(255, 255, 255, 0.09);
    }
"""

_FLAT_BTN_STYLE = """
    QPushButton {
        color: #D4D4DC;
        background-color: rgba(255, 255, 255, 0.06);
        border: 1px solid rgba(255, 255, 255, 0.08);
        border-radius: 6px;
        padding: 4px 10px;
        font-size: 11px;
        font-weight: 500;
    }
    QPushButton:hover {
        color: #FFFFFF;
        background-color: rgba(255, 255, 255, 0.11);
    }
"""

_DANGER_BTN_STYLE = """
    QPushButton {
        color: #9A9AA8;
        background: transparent;
        border: 1px solid rgba(255, 255, 255, 0.06);
        border-radius: 6px;
        padding: 3px 8px;
        font-size: 11px;
    }
    QPushButton:hover {
        color: #FCA5A5;
        background-color: rgba(239, 68, 68, 0.16);
        border-color: rgba(239, 68, 68, 0.28);
    }
"""

_INPUT_STYLE = """
    QLineEdit, QPlainTextEdit {
        color: #EAEAEF;
        background-color: rgba(255, 255, 255, 0.04);
        border: 1px solid rgba(255, 255, 255, 0.08);
        border-radius: 7px;
        padding: 6px 8px;
        font-size: 12px;
        selection-background-color: rgba(139, 92, 246, 0.35);
    }
    QLineEdit:focus, QPlainTextEdit:focus {
        border-color: rgba(139, 92, 246, 0.45);
    }
"""

_SCROLL_STYLE = """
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
        background: rgba(255, 255, 255, 0.20);
        border-radius: 3px;
        min-height: 24px;
    }
    QScrollBar::add-line:vertical, QScrollBar::sub-line:vertical {
        height: 0px;
        background: none;
    }
    QScrollBar::add-page:vertical, QScrollBar::sub-page:vertical {
        background: none;
    }
"""


def _clear_layout(layout):
    while layout.count():
        item = layout.takeAt(0)
        w = item.widget()
        if w is not None:
            w.hide()
            w.setParent(None)
            w.deleteLater()


class MemoryViewerWindow(QWidget):
    """Restrained native developer viewer and editor for Profile, Topics, and KnowledgeBase History."""

    closed = Signal()

    def __init__(self, brain=None, parent=None):
        super().__init__(parent)
        self.brain = brain
        self._editing_profile_key = None
        self._drag_pos = None

        self.setWindowTitle("Echo — Memory")
        self.setWindowFlags(Qt.FramelessWindowHint | Qt.Tool)
        self.setAttribute(Qt.WA_TranslucentBackground)
        self.setMinimumSize(540, 400)
        self.resize(680, 520)

        self._build_ui()
        QShortcut(QKeySequence("Esc"), self).activated.connect(self.close)
        self.refresh_all()

    def _memory_handles(self):
        mem = getattr(self.brain, "memory", None) if self.brain else None
        profile = getattr(mem, "profile", None) if mem else None
        kb = getattr(mem, "knowledge", None) if mem else None
        projects = getattr(mem, "projects", None) if mem else None
        conv_state = getattr(self.brain, "conversation_state", None) if self.brain else None
        return profile, conv_state, projects, kb

    def _build_ui(self):
        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)

        self.container = QWidget(self)
        self.container.setObjectName("viewer_container")
        self.container.setStyleSheet(_CONTAINER_STYLE)
        container_layout = QVBoxLayout(self.container)
        container_layout.setContentsMargins(0, 0, 0, 8)
        container_layout.setSpacing(0)

        # Minimal 44px top header bar with hairline divider
        self.header = QWidget(self.container)
        self.header.setObjectName("viewer_header")
        self.header.setFixedHeight(44)
        self.header.setStyleSheet(_HEADER_STYLE)
        header_layout = QHBoxLayout(self.header)
        header_layout.setContentsMargins(16, 0, 10, 0)
        header_layout.setSpacing(14)

        self.title_label = QLabel("Memory", self.header)
        self.title_label.setObjectName("viewer_title")
        self.title_label.setStyleSheet(
            "color: #E4E4EA; font-size: 13px; font-weight: 600; background: transparent; border: none;"
        )
        header_layout.addWidget(self.title_label)

        self.tab_group = QButtonGroup(self)
        self.tab_group.setExclusive(True)
        self.tab_buttons = {}
        for idx, label in enumerate(("Profile", "Topics", "History")):
            btn = QPushButton(label, self.header)
            btn.setObjectName(f"tab_{label.lower()}")
            btn.setCheckable(True)
            btn.setStyleSheet(_TAB_BTN_STYLE)
            btn.setCursor(Qt.PointingHandCursor)
            self.tab_group.addButton(btn, idx)
            self.tab_buttons[label] = btn
            header_layout.addWidget(btn)
        self.tab_buttons["Profile"].setChecked(True)
        self.tab_group.idClicked.connect(self._on_tab_selected)

        header_layout.addStretch()

        self.close_btn = QPushButton("✕", self.header)
        self.close_btn.setObjectName("viewer_close_btn")
        self.close_btn.setToolTip("Close Memory Viewer")
        self.close_btn.setFixedSize(28, 28)
        self.close_btn.setCursor(Qt.PointingHandCursor)
        self.close_btn.setStyleSheet("""
            QPushButton#viewer_close_btn {
                color: #8E8E9E;
                background: transparent;
                border: none;
                border-radius: 6px;
                font-size: 12px;
            }
            QPushButton#viewer_close_btn:hover {
                color: #F4F4F6;
                background-color: rgba(255, 255, 255, 0.09);
            }
        """)
        self.close_btn.clicked.connect(self.close)
        header_layout.addWidget(self.close_btn)
        container_layout.addWidget(self.header)

        # Stacked tabs
        self.pages = QStackedWidget(self.container)
        self.pages.setStyleSheet("background: transparent;")
        self.pages.addWidget(self._build_profile_tab())
        self.pages.addWidget(self._build_topics_tab())
        self.pages.addWidget(self._build_history_tab())
        container_layout.addWidget(self.pages, 1)

        # Subtle bottom-right resize handle row
        bottom_row = QHBoxLayout()
        bottom_row.setContentsMargins(14, 0, 8, 0)
        self.status_hint = QLabel("", self.container)
        self.status_hint.setStyleSheet("color: #787886; font-size: 11px; background: transparent;")
        bottom_row.addWidget(self.status_hint)
        bottom_row.addStretch()
        grip = QSizeGrip(self.container)
        grip.setFixedSize(14, 14)
        bottom_row.addWidget(grip)
        container_layout.addLayout(bottom_row)

        outer.addWidget(self.container)

    def _build_profile_tab(self) -> QWidget:
        page = QWidget()
        layout = QVBoxLayout(page)
        layout.setContentsMargins(16, 14, 16, 8)
        layout.setSpacing(10)

        # About Me Summary row
        sum_hdr = QHBoxLayout()
        lbl = QLabel("About Me Summary")
        lbl.setStyleSheet("color: #9A9AA8; font-size: 11px; font-weight: 600;")
        sum_hdr.addWidget(lbl)
        sum_hdr.addStretch()
        self.summary_save_btn = QPushButton("Save")
        self.summary_save_btn.setObjectName("summary_save_btn")
        self.summary_save_btn.setStyleSheet(_FLAT_BTN_STYLE)
        self.summary_save_btn.setCursor(Qt.PointingHandCursor)
        self.summary_save_btn.clicked.connect(self._on_save_summary)
        sum_hdr.addWidget(self.summary_save_btn)
        layout.addLayout(sum_hdr)

        self.summary_input = QPlainTextEdit()
        self.summary_input.setObjectName("summary_input")
        self.summary_input.setPlaceholderText("Compact personal summary Echo keeps in mind...")
        self.summary_input.setMaximumHeight(72)
        self.summary_input.setStyleSheet(_INPUT_STYLE)
        layout.addWidget(self.summary_input)

        facts_lbl = QLabel("Saved Facts & Preferences")
        facts_lbl.setStyleSheet("color: #9A9AA8; font-size: 11px; font-weight: 600; margin-top: 4px;")
        layout.addWidget(facts_lbl)

        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QFrame.NoFrame)
        scroll.setStyleSheet(_SCROLL_STYLE)
        scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        container = QWidget()
        container.setStyleSheet("background: transparent;")
        self.profile_rows_layout = QVBoxLayout(container)
        self.profile_rows_layout.setContentsMargins(0, 0, 4, 0)
        self.profile_rows_layout.setSpacing(6)
        self.profile_rows_layout.setAlignment(Qt.AlignTop)
        scroll.setWidget(container)
        layout.addWidget(scroll, 1)

        # Bottom Add fact row
        add_row = QHBoxLayout()
        add_row.setSpacing(8)
        self.add_key_input = QLineEdit()
        self.add_key_input.setObjectName("add_key_input")
        self.add_key_input.setPlaceholderText("Key (e.g. role, city, language)")
        self.add_key_input.setFixedWidth(180)
        self.add_key_input.setStyleSheet(_INPUT_STYLE)

        self.add_value_input = QLineEdit()
        self.add_value_input.setObjectName("add_value_input")
        self.add_value_input.setPlaceholderText("Value...")
        self.add_value_input.setStyleSheet(_INPUT_STYLE)
        self.add_value_input.returnPressed.connect(self._on_add_fact)

        self.add_fact_btn = QPushButton("Add")
        self.add_fact_btn.setObjectName("add_fact_btn")
        self.add_fact_btn.setStyleSheet(_FLAT_BTN_STYLE)
        self.add_fact_btn.setCursor(Qt.PointingHandCursor)
        self.add_fact_btn.clicked.connect(self._on_add_fact)

        add_row.addWidget(self.add_key_input)
        add_row.addWidget(self.add_value_input, 1)
        add_row.addWidget(self.add_fact_btn)
        layout.addLayout(add_row)
        return page

    def _build_topics_tab(self) -> QWidget:
        page = QWidget()
        layout = QVBoxLayout(page)
        layout.setContentsMargins(16, 14, 16, 8)
        layout.setSpacing(10)

        hdr = QHBoxLayout()
        lbl = QLabel("Active Conversation Topics")
        lbl.setStyleSheet("color: #9A9AA8; font-size: 11px; font-weight: 600;")
        hdr.addWidget(lbl)
        hdr.addStretch()
        self.clear_topics_btn = QPushButton("Clear Topics")
        self.clear_topics_btn.setObjectName("clear_topics_btn")
        self.clear_topics_btn.setStyleSheet(_DANGER_BTN_STYLE)
        self.clear_topics_btn.setCursor(Qt.PointingHandCursor)
        self.clear_topics_btn.clicked.connect(self._on_clear_topics)
        hdr.addWidget(self.clear_topics_btn)
        layout.addLayout(hdr)

        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QFrame.NoFrame)
        scroll.setStyleSheet(_SCROLL_STYLE)
        scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        container = QWidget()
        container.setStyleSheet("background: transparent;")
        self.topic_rows_layout = QVBoxLayout(container)
        self.topic_rows_layout.setContentsMargins(0, 0, 4, 0)
        self.topic_rows_layout.setSpacing(6)
        self.topic_rows_layout.setAlignment(Qt.AlignTop)
        scroll.setWidget(container)
        layout.addWidget(scroll, 1)

        proj_lbl = QLabel("Saved Projects")
        proj_lbl.setStyleSheet("color: #9A9AA8; font-size: 11px; font-weight: 600; margin-top: 4px;")
        layout.addWidget(proj_lbl)

        proj_scroll = QScrollArea()
        proj_scroll.setWidgetResizable(True)
        proj_scroll.setFrameShape(QFrame.NoFrame)
        proj_scroll.setStyleSheet(_SCROLL_STYLE)
        proj_scroll.setMaximumHeight(130)
        proj_scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        proj_container = QWidget()
        proj_container.setStyleSheet("background: transparent;")
        self.project_rows_layout = QVBoxLayout(proj_container)
        self.project_rows_layout.setContentsMargins(0, 0, 4, 0)
        self.project_rows_layout.setSpacing(6)
        self.project_rows_layout.setAlignment(Qt.AlignTop)
        proj_scroll.setWidget(proj_container)
        layout.addWidget(proj_scroll)
        return page

    def _build_history_tab(self) -> QWidget:
        page = QWidget()
        layout = QVBoxLayout(page)
        layout.setContentsMargins(16, 14, 16, 8)
        layout.setSpacing(10)

        self.history_search_input = QLineEdit()
        self.history_search_input.setObjectName("history_search_input")
        self.history_search_input.setPlaceholderText("Search memories...")
        self.history_search_input.setStyleSheet(_INPUT_STYLE)
        self.history_search_input.textChanged.connect(lambda _txt: self.refresh_history())
        layout.addWidget(self.history_search_input)

        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QFrame.NoFrame)
        scroll.setStyleSheet(_SCROLL_STYLE)
        scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        container = QWidget()
        container.setStyleSheet("background: transparent;")
        self.history_rows_layout = QVBoxLayout(container)
        self.history_rows_layout.setContentsMargins(0, 0, 4, 0)
        self.history_rows_layout.setSpacing(6)
        self.history_rows_layout.setAlignment(Qt.AlignTop)
        scroll.setWidget(container)
        layout.addWidget(scroll, 1)
        return page

    def switch_tab(self, name: str):
        mapping = {"Profile": 0, "Topics": 1, "History": 2}
        idx = mapping.get(name, 0)
        self.pages.setCurrentIndex(idx)
        if name in self.tab_buttons:
            self.tab_buttons[name].setChecked(True)

    @Slot(int)
    def _on_tab_selected(self, idx: int):
        self.pages.setCurrentIndex(idx)
        if idx == 0:
            self.refresh_profile()
        elif idx == 1:
            self.refresh_topics()
        elif idx == 2:
            self.refresh_history()

    def refresh_all(self):
        self.refresh_profile()
        self.refresh_topics()
        self.refresh_history()

    def refresh_profile(self):
        profile, _, _, _ = self._memory_handles()
        _clear_layout(self.profile_rows_layout)

        summary_text = ""
        entries = []
        if profile is not None:
            getter = getattr(profile, "get_memory_summary", None)
            if callable(getter):
                summary_text = str(getter() or "")
            lister = getattr(profile, "list_entries", None)
            if callable(lister):
                entries = list(lister() or [])

        if not self.summary_input.hasFocus():
            self.summary_input.setPlainText(summary_text)

        if not entries:
            empty = QLabel("No saved facts yet.")
            empty.setStyleSheet("color: #787886; font-size: 12px; padding: 8px 2px;")
            self.profile_rows_layout.addWidget(empty)
            return

        for entry in entries:
            key = str(entry.get("key") or "")
            val = str(entry.get("value") or "")
            self.profile_rows_layout.addWidget(self._make_profile_row(key, val))

    def _make_profile_row(self, key: str, value: str) -> QFrame:
        row = QFrame()
        row.setStyleSheet(
            "QFrame { background-color: rgba(255, 255, 255, 0.03); "
            "border: 1px solid rgba(255, 255, 255, 0.06); border-radius: 8px; }"
        )
        hl = QHBoxLayout(row)
        hl.setContentsMargins(10, 7, 8, 7)
        hl.setSpacing(8)

        key_lbl = QLabel(key)
        key_lbl.setStyleSheet("color: #C4C4D0; font-size: 12px; font-weight: 600; border: none; background: transparent;")
        key_lbl.setMinimumWidth(110)
        hl.addWidget(key_lbl)

        if self._editing_profile_key == key:
            edit_box = QLineEdit(value)
            edit_box.setStyleSheet(_INPUT_STYLE)
            hl.addWidget(edit_box, 1)

            save_btn = QPushButton("Save")
            save_btn.setStyleSheet(_FLAT_BTN_STYLE)
            save_btn.clicked.connect(lambda: self._on_save_edited_fact(key, edit_box.text()))
            hl.addWidget(save_btn)

            cancel_btn = QPushButton("Cancel")
            cancel_btn.setStyleSheet(_DANGER_BTN_STYLE)
            cancel_btn.clicked.connect(self._on_cancel_edit_fact)
            hl.addWidget(cancel_btn)
        else:
            val_lbl = QLabel(value)
            val_lbl.setWordWrap(True)
            val_lbl.setStyleSheet("color: #EAEAEF; font-size: 12px; border: none; background: transparent;")
            hl.addWidget(val_lbl, 1)

            edit_btn = QPushButton("Edit")
            edit_btn.setStyleSheet(_FLAT_BTN_STYLE)
            edit_btn.clicked.connect(lambda _=False, k=key: self._on_begin_edit_fact(k))
            hl.addWidget(edit_btn)

            del_btn = QPushButton("Delete")
            del_btn.setStyleSheet(_DANGER_BTN_STYLE)
            del_btn.clicked.connect(lambda _=False, k=key: self._on_delete_fact(k))
            hl.addWidget(del_btn)
        return row

    def refresh_topics(self):
        _, conv_state, projects, _ = self._memory_handles()
        _clear_layout(self.topic_rows_layout)
        _clear_layout(self.project_rows_layout)

        topics = []
        if conv_state is not None:
            snap_fn = getattr(conv_state, "get_snapshot", None)
            if callable(snap_fn):
                topics = list((snap_fn() or {}).get("topic_stack") or [])

        if not topics:
            empty = QLabel("No active topics.")
            empty.setStyleSheet("color: #787886; font-size: 12px; padding: 6px 2px;")
            self.topic_rows_layout.addWidget(empty)
        else:
            for item in topics:
                topic_name = str(item.get("topic") or "").strip()
                context_txt = str(item.get("context") or "").strip()
                keywords = ", ".join(str(k) for k in (item.get("keywords") or [])[:5])
                row = QFrame()
                row.setStyleSheet(
                    "QFrame { background-color: rgba(255, 255, 255, 0.03); "
                    "border: 1px solid rgba(255, 255, 255, 0.06); border-radius: 8px; }"
                )
                hl = QHBoxLayout(row)
                hl.setContentsMargins(10, 7, 8, 7)
                hl.setSpacing(8)

                col = QVBoxLayout()
                col.setSpacing(2)
                t_lbl = QLabel(topic_name)
                t_lbl.setStyleSheet("color: #E4E4EA; font-size: 12px; font-weight: 600; border: none; background: transparent;")
                col.addWidget(t_lbl)
                meta = context_txt[:110] if context_txt else keywords
                if meta:
                    sub = QLabel(meta)
                    sub.setWordWrap(True)
                    sub.setStyleSheet("color: #8E8E9E; font-size: 11px; border: none; background: transparent;")
                    col.addWidget(sub)
                hl.addLayout(col, 1)

                rem_btn = QPushButton("Remove")
                rem_btn.setStyleSheet(_DANGER_BTN_STYLE)
                rem_btn.clicked.connect(lambda _=False, tn=topic_name: self._on_remove_topic(tn))
                hl.addWidget(rem_btn)
                self.topic_rows_layout.addWidget(row)

        proj_dict = {}
        if projects is not None and callable(getattr(projects, "load", None)):
            try:
                loaded = projects.load()
                if isinstance(loaded, dict):
                    proj_dict = loaded
            except Exception:
                proj_dict = {}

        if not proj_dict:
            empty_p = QLabel("No saved projects yet.")
            empty_p.setStyleSheet("color: #787886; font-size: 12px; padding: 6px 2px;")
            self.project_rows_layout.addWidget(empty_p)
        else:
            for pname in sorted(proj_dict.keys()):
                row = QFrame()
                row.setStyleSheet(
                    "QFrame { background-color: rgba(255, 255, 255, 0.03); "
                    "border: 1px solid rgba(255, 255, 255, 0.06); border-radius: 8px; }"
                )
                hl = QHBoxLayout(row)
                hl.setContentsMargins(10, 6, 8, 6)
                plbl = QLabel(str(pname))
                plbl.setStyleSheet("color: #E4E4EA; font-size: 12px; border: none; background: transparent;")
                hl.addWidget(plbl, 1)
                rem_btn = QPushButton("Remove")
                rem_btn.setStyleSheet(_DANGER_BTN_STYLE)
                rem_btn.clicked.connect(lambda _=False, p=pname: self._on_remove_project(p))
                hl.addWidget(rem_btn)
                self.project_rows_layout.addWidget(row)

    def refresh_history(self):
        _, _, _, kb = self._memory_handles()
        _clear_layout(self.history_rows_layout)

        query = self.history_search_input.text().strip()
        rows = []
        if kb is not None and callable(getattr(kb, "list_recent_memories", None)):
            rows = list(kb.list_recent_memories(query=query, limit=50) or [])

        if not rows:
            empty = QLabel("No matching memories.")
            empty.setStyleSheet("color: #787886; font-size: 12px; padding: 8px 2px;")
            self.history_rows_layout.addWidget(empty)
            return

        for item in rows:
            self.history_rows_layout.addWidget(self._make_history_row(item))

    def _make_history_row(self, item: dict) -> QFrame:
        source_type = str(item.get("source_type") or "history")
        ref_id = int(item.get("ref_id") or 0)
        pinned = bool(item.get("pinned"))
        ts = str(item.get("timestamp") or "")[:16].replace("T", " ")
        kind_tag = "Summary" if source_type == "summary" else "Chat"
        preview = str(item.get("preview") or item.get("text") or "")

        row = QFrame()
        row.setStyleSheet(
            "QFrame { background-color: rgba(255, 255, 255, 0.03); "
            "border: 1px solid rgba(255, 255, 255, 0.06); border-radius: 8px; }"
        )
        hl = QHBoxLayout(row)
        hl.setContentsMargins(10, 7, 8, 7)
        hl.setSpacing(8)

        col = QVBoxLayout()
        col.setSpacing(2)
        meta = QLabel(f"{ts} · {kind_tag}" if ts else kind_tag)
        meta.setStyleSheet("color: #787886; font-size: 10px; border: none; background: transparent;")
        col.addWidget(meta)

        text_lbl = QLabel(preview)
        text_lbl.setWordWrap(True)
        text_lbl.setStyleSheet("color: #E4E4EA; font-size: 12px; border: none; background: transparent;")
        col.addWidget(text_lbl)
        hl.addLayout(col, 1)

        pin_btn = QPushButton("Pinned" if pinned else "Pin")
        if pinned:
            pin_btn.setStyleSheet(
                "QPushButton { color: #C4B5FD; background-color: rgba(139, 92, 246, 0.16); "
                "border: 1px solid rgba(139, 92, 246, 0.32); border-radius: 6px; padding: 3px 8px; font-size: 11px; }"
            )
        else:
            pin_btn.setStyleSheet(_FLAT_BTN_STYLE)
        pin_btn.clicked.connect(lambda _=False, st=source_type, rid=ref_id, p=pinned: self._on_toggle_pin(st, rid, not p))
        hl.addWidget(pin_btn)

        del_btn = QPushButton("Delete")
        del_btn.setStyleSheet(_DANGER_BTN_STYLE)
        del_btn.clicked.connect(lambda _=False, st=source_type, rid=ref_id: self._on_delete_history(st, rid))
        hl.addWidget(del_btn)
        return row

    def _set_hint(self, text: str):
        self.status_hint.setText(text)

    @Slot()
    def _on_save_summary(self):
        profile, _, _, _ = self._memory_handles()
        if profile is not None and callable(getattr(profile, "set_memory_summary", None)):
            profile.set_memory_summary(self.summary_input.toPlainText())
            self._set_hint("Summary saved.")

    @Slot()
    def _on_add_fact(self):
        key = self.add_key_input.text().strip()
        val = self.add_value_input.text().strip()
        profile, _, _, _ = self._memory_handles()
        if not key or not val or profile is None:
            return
        if profile.upsert_entry(key, val, source="manual_ui"):
            self.add_key_input.clear()
            self.add_value_input.clear()
            self._set_hint(f"Saved '{key}'.")
            self.refresh_profile()

    def _on_begin_edit_fact(self, key: str):
        self._editing_profile_key = key
        self.refresh_profile()

    def _on_cancel_edit_fact(self):
        self._editing_profile_key = None
        self.refresh_profile()

    def _on_save_edited_fact(self, key: str, new_val: str):
        profile, _, _, _ = self._memory_handles()
        if profile is not None and new_val.strip():
            profile.upsert_entry(key, new_val.strip(), source="manual_ui")
            self._set_hint(f"Updated '{key}'.")
        self._editing_profile_key = None
        self.refresh_profile()

    def _on_delete_fact(self, key: str):
        profile, _, _, _ = self._memory_handles()
        if profile is not None and profile.delete_entry(key):
            self._set_hint(f"Deleted '{key}'.")
        if self._editing_profile_key == key:
            self._editing_profile_key = None
        self.refresh_profile()

    def _on_remove_topic(self, topic_name: str):
        _, conv_state, _, _ = self._memory_handles()
        if conv_state is not None and conv_state.remove_topic(topic_name):
            self._set_hint(f"Removed topic '{topic_name}'.")
        self.refresh_topics()

    @Slot()
    def _on_clear_topics(self):
        _, conv_state, _, _ = self._memory_handles()
        if conv_state is not None:
            conv_state.clear_topics()
            self._set_hint("Cleared active topics.")
        self.refresh_topics()

    def _on_remove_project(self, project_name: str):
        _, _, projects, _ = self._memory_handles()
        if projects is not None and callable(getattr(projects, "remove_project", None)):
            projects.remove_project(project_name)
            self._set_hint(f"Removed project '{project_name}'.")
        self.refresh_topics()

    def _on_toggle_pin(self, source_type: str, ref_id: int, new_pinned: bool):
        _, _, _, kb = self._memory_handles()
        if kb is not None and kb.set_memory_pinned(source_type, ref_id, new_pinned):
            self._set_hint("Pinned memory." if new_pinned else "Unpinned memory.")
        self.refresh_history()

    def _on_delete_history(self, source_type: str, ref_id: int):
        _, _, _, kb = self._memory_handles()
        if kb is not None and kb.delete_memory_entry(source_type, ref_id):
            self._set_hint("Deleted memory entry.")
        self.refresh_history()

    def mousePressEvent(self, event):
        if event.button() == Qt.LeftButton:
            child = self.childAt(event.position().toPoint())
            if not child or child.objectName() in {"viewer_container", "viewer_header", "viewer_title"} or child == self:
                self._drag_pos = event.globalPosition().toPoint() - self.frameGeometry().topLeft()
                event.accept()

    def mouseMoveEvent(self, event):
        if event.buttons() == Qt.LeftButton and self._drag_pos is not None:
            self.move(event.globalPosition().toPoint() - self._drag_pos)
            event.accept()

    def mouseReleaseEvent(self, event):
        self._drag_pos = None
        super().mouseReleaseEvent(event)

    def showEvent(self, event):
        self.refresh_all()
        super().showEvent(event)

    def closeEvent(self, event):
        self.closed.emit()
        super().closeEvent(event)
