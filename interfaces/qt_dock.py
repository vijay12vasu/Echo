"""
interfaces/qt_dock.py

PySide6 implementation of the Echo Dock (Island).
Provides true per-pixel alpha transparency and fluid expansion.
"""
from PySide6.QtWidgets import QWidget, QLabel, QHBoxLayout, QVBoxLayout, QPushButton, QProgressBar, QGraphicsDropShadowEffect
from PySide6.QtCore import Qt, QPropertyAnimation, QRect, QPoint, QEasingCurve, QTimer, Signal, QSize, QAbstractAnimation
from PySide6.QtGui import QColor, QPainter, QPainterPath
from enum import Enum

class DockState(Enum):
    HIDDEN = "hidden"
    COMPACT_STATUS = "compact_status"
    EXPANDED_STATUS = "expanded_status"
    NOTIFICATION = "notification"
    ACTION_REQUIRED = "action_required"

DOCK_WIDTH_COMPACT = 200
DOCK_HEIGHT_COMPACT = 52
DOCK_WIDTH_EXPANDED = 280
DOCK_HEIGHT_EXPANDED = 140

class DockWindow(QWidget):
    action_requested = Signal(str)

    def __init__(self, brain=None):
        super().__init__()
        self.brain = brain
        
        # Setup frameless and translucent
        self.setWindowFlags(Qt.FramelessWindowHint | Qt.WindowStaysOnTopHint | Qt.Tool)
        self.setAttribute(Qt.WA_TranslucentBackground)
        
        self.is_expanded = False
        self.current_brain_state = "idle"
        self.current_dock_state = DockState.HIDDEN
        self.anim = None
        self.hide()
        
        self.init_ui()
        self.resize(DOCK_WIDTH_COMPACT, DOCK_HEIGHT_COMPACT)
        
        # Center at top of primary screen
        self.anchor_top_center()

    def init_ui(self):
        # We don't use stylesheets for the main rounded rect because 
        # drawing it manually in paintEvent guarantees anti-aliased alpha transparency.
        
        # Main layout
        self.main_layout = QVBoxLayout(self)
        self.main_layout.setContentsMargins(15, 10, 15, 10)
        self.main_layout.setSpacing(5)
        
        # Top row (Compact content)
        self.top_row = QHBoxLayout()
        self.top_row.setSpacing(10)
        
        # Dot indicator
        self.dot = QWidget()
        self.dot.setFixedSize(10, 10)
        self.dot.setStyleSheet("background-color: #7b5cff; border-radius: 5px;")
        
        self.title_label = QLabel("")
        self.title_label.setStyleSheet("color: white; font-weight: bold; font-size: 13px;")
        
        self.detail_label = QLabel("")
        self.detail_label.setStyleSheet("color: #a0a0a0; font-size: 11px;")
        
        self.top_row.addWidget(self.dot)
        self.top_row.addWidget(self.title_label)
        self.top_row.addStretch()
        self.top_row.addWidget(self.detail_label)
        
        self.main_layout.addLayout(self.top_row)
        
        # Expanded content (hidden by default)
        self.expanded_content = QWidget()
        self.expanded_layout = QVBoxLayout(self.expanded_content)
        self.expanded_layout.setContentsMargins(0, 0, 0, 0)
        
        self.progress_bar = QProgressBar()
        self.progress_bar.setFixedHeight(4)
        self.progress_bar.setTextVisible(False)
        self.progress_bar.setStyleSheet("""
            QProgressBar { background-color: #303030; border-radius: 2px; }
            QProgressBar::chunk { background-color: #7b5cff; border-radius: 2px; }
        """)
        self.progress_bar.setVisible(False)
        
        self.actions_layout = QHBoxLayout()
        self.actions_layout.setSpacing(10)
        
        self.expanded_layout.addWidget(self.progress_bar)
        self.expanded_layout.addLayout(self.actions_layout)
        
        self.expanded_content.setVisible(False)
        self.main_layout.addWidget(self.expanded_content)
        
        # Apply drop shadow
        shadow = QGraphicsDropShadowEffect(self)
        shadow.setBlurRadius(20)
        shadow.setXOffset(0)
        shadow.setYOffset(10)
        shadow.setColor(QColor(0, 0, 0, 150))
        self.setGraphicsEffect(shadow)

    def paintEvent(self, event):
        painter = QPainter(self)
        painter.setRenderHint(QPainter.Antialiasing)
        
        # Background pill
        path = QPainterPath()
        rect = self.rect()
        
        # Corner radius depends on height (fully rounded if compact)
        radius = min(rect.width(), rect.height()) / 2.0 if not self.is_expanded else 20.0
        
        # Determine background color by state
        bg_color = QColor(15, 12, 22, 240) # Dark slightly transparent
        if self.current_dock_state in [DockState.ACTION_REQUIRED, DockState.NOTIFICATION] or self.current_brain_state == "error":
            bg_color = QColor(40, 10, 15, 240) # Reddish
        
        path.addRoundedRect(rect, radius, radius)
        painter.fillPath(path, bg_color)
        
        # Subtle border
        painter.setPen(QColor(255, 255, 255, 30))
        painter.drawPath(path)

    def anchor_top_center(self):
        screen = self.screen().availableGeometry()
        x = screen.x() + (screen.width() - self.width()) // 2
        y = screen.y() + 20
        self.move(x, y)

    def update_presence(self, state, data):
        self.current_brain_state = state
        
        if state == "idle":
            self.set_dock_state(DockState.HIDDEN)
            return
            
        # Determine target state
        if state in ["attention", "error", "waiting", "needs_attention", "waiting_for_user"]:
            self.set_dock_state(DockState.ACTION_REQUIRED)
        else:
            if self.current_dock_state not in [DockState.EXPANDED_STATUS, DockState.ACTION_REQUIRED]:
                self.set_dock_state(DockState.COMPACT_STATUS)
        
        # Update text
        if state == "listening":
            self.title_label.setText("Listening...")
            self.detail_label.setText("")
        elif state == "thinking":
            self.title_label.setText(f"Thinking ({data.get('provider', '')})")
            self.detail_label.setText("")
        elif state == "working":
            self.title_label.setText(data.get("task", "Working..."))
            self.detail_label.setText(data.get("step", ""))
        else:
            self.title_label.setText(state.capitalize())
            self.detail_label.setText(data.get("task", ""))
            
        # Update actions
        self.clear_actions()
        if state == "working":
            if data.get("can_pause"):
                self.add_action_button("Pause", "pause")
            self.add_action_button("Stop", "stop", "#ff4d4d")
            
        if "progress" in data:
            self.progress_bar.setVisible(True)
            self.progress_bar.setValue(int(max(0, min(100, data["progress"]))))
        else:
            self.progress_bar.setVisible(False)
        
        # Force repaint for color changes
        self.update()

    def set_dock_state(self, state: DockState):
        if self.current_dock_state == state:
            return
            
        self.current_dock_state = state
        
        if state == DockState.HIDDEN:
            self.collapse()
            self.hide()
        elif state == DockState.COMPACT_STATUS:
            self.show()
            self.collapse()
        elif state == DockState.EXPANDED_STATUS or state == DockState.ACTION_REQUIRED:
            self.show()
            self.expand()

    def clear_actions(self):
        while self.actions_layout.count():
            child = self.actions_layout.takeAt(0)
            if child.widget():
                child.widget().deleteLater()

    def add_action_button(self, label, action_id, color="#404040"):
        btn = QPushButton(label)
        btn.setStyleSheet(f"""
            QPushButton {{
                background-color: {color};
                color: white;
                border: none;
                border-radius: 5px;
                padding: 5px 10px;
                font-size: 11px;
            }}
            QPushButton:hover {{
                background-color: #505050;
            }}
        """)
        btn.clicked.connect(lambda: self.action_requested.emit(action_id))
        self.actions_layout.addWidget(btn)

    def expand(self):
        if self.is_expanded: return
        if self.anim and self.anim.state() == QAbstractAnimation.Running:
            self.anim.stop()
        self.is_expanded = True
        
        self.anim = QPropertyAnimation(self, b"geometry")
        self.anim.setDuration(300)
        self.anim.setEasingCurve(QEasingCurve.OutExpo)
        
        # Target geometry (keep center anchored)
        screen = self.screen().availableGeometry()
        x = screen.x() + (screen.width() - DOCK_WIDTH_EXPANDED) // 2
        y = screen.y() + 20
        target = QRect(x, y, DOCK_WIDTH_EXPANDED, DOCK_HEIGHT_EXPANDED)
        
        self.anim.setEndValue(target)
        self.anim.valueChanged.connect(self.update) # Repaint during animation for radius change
        self.anim.finished.connect(lambda: self.expanded_content.setVisible(True))
        self.anim.start()

    def collapse(self):
        if not self.is_expanded: return
        if self.anim and self.anim.state() == QAbstractAnimation.Running:
            self.anim.stop()
        self.is_expanded = False
        self.expanded_content.setVisible(False)
        
        self.anim = QPropertyAnimation(self, b"geometry")
        self.anim.setDuration(300)
        self.anim.setEasingCurve(QEasingCurve.OutExpo)
        
        screen = self.screen().availableGeometry()
        x = screen.x() + (screen.width() - DOCK_WIDTH_COMPACT) // 2
        y = screen.y() + 20
        target = QRect(x, y, DOCK_WIDTH_COMPACT, DOCK_HEIGHT_COMPACT)
        
        self.anim.setEndValue(target)
        self.anim.valueChanged.connect(self.update)
        self.anim.start()

    def mousePressEvent(self, event):
        if event.button() == Qt.LeftButton:
            if self.anim and self.anim.state() == QAbstractAnimation.Running:
                return # Ignore clicks while animating
                
            if self.current_dock_state == DockState.ACTION_REQUIRED:
                # Proactive message handoff to Chat
                self.action_requested.emit("open_chat")
                self.set_dock_state(DockState.HIDDEN)
            elif self.is_expanded:
                self.set_dock_state(DockState.COMPACT_STATUS)
            else:
                self.set_dock_state(DockState.EXPANDED_STATUS)
