"""
interfaces/qt_dock.py

PySide6 implementation of the Echo Desktop Dock.
A modern, intentionally positioned top-center assistant bar.
"""
from PySide6.QtWidgets import (QWidget, QLabel, QHBoxLayout, QVBoxLayout, 
                               QPushButton, QGraphicsDropShadowEffect, QApplication)
from PySide6.QtCore import Qt, Signal, QRect
from PySide6.QtGui import QColor, QPainter, QPainterPath, QCursor

class DockState:
    HIDDEN = "hidden"
    IDLE = "idle"
    WORKING = "working"
    WAITING = "waiting"
    SUCCESS = "success"
    ERROR = "error"
    ATTENTION = "attention"
    ACTION_REQUIRED = "action_required"

class DockWindow(QWidget):
    action_requested = Signal(str)

    def __init__(self, brain=None):
        super().__init__()
        self.brain = brain
        
        self.setWindowFlags(Qt.FramelessWindowHint | Qt.WindowStaysOnTopHint | Qt.Tool)
        self.setAttribute(Qt.WA_TranslucentBackground)
        
        self.current_brain_state = "idle"
        self.current_dock_state = DockState.HIDDEN
        
        # Calculate dynamic size based on DPI/Screen
        screen = QApplication.primaryScreen().availableGeometry()
        self.dock_width = min(320, max(220, int(screen.width() * 0.15)))
        self.dock_height = 46
        
        self.init_ui()
        self.resize(self.dock_width, self.dock_height)
        self.anchor_top_center()
        self.hide()

    def init_ui(self):
        self.main_layout = QHBoxLayout(self)
        self.main_layout.setContentsMargins(0, 0, 0, 0)
        
        self.container = QWidget()
        self.container.setObjectName("container")
        self.container_layout = QHBoxLayout(self.container)
        self.container_layout.setContentsMargins(15, 0, 15, 0)
        self.container_layout.setSpacing(10)
        
        # Indicator Dot
        self.dot = QWidget()
        self.dot.setFixedSize(10, 10)
        self.dot.setStyleSheet("background-color: #7b5cff; border-radius: 5px;")
        
        # Identity Name (Clickable via event filter later, or just simple layout)
        self.title_label = QLabel("Echo")
        self.title_label.setStyleSheet("color: white; font-weight: bold; font-size: 13px; background: transparent;")
        
        # Separator
        self.sep_label = QLabel("│")
        self.sep_label.setStyleSheet("color: rgba(255, 255, 255, 50); font-size: 12px; background: transparent;")
        
        # Status Message
        self.status_label = QLabel("Ready")
        self.status_label.setStyleSheet("color: #d1d5db; font-size: 13px; background: transparent;")
        
        # Spacer
        self.container_layout.addWidget(self.dot)
        self.container_layout.addWidget(self.title_label)
        self.container_layout.addWidget(self.sep_label)
        self.container_layout.addWidget(self.status_label)
        self.container_layout.addStretch()
        
        # Action Button (Open Status)
        self.status_btn = QPushButton("≡")
        self.status_btn.setFixedSize(24, 24)
        self.status_btn.setStyleSheet("""
            QPushButton {
                background-color: transparent;
                color: rgba(255,255,255,150);
                font-size: 15px;
                border-radius: 4px;
            }
            QPushButton:hover {
                background-color: rgba(255, 255, 255, 20);
                color: white;
            }
        """)
        
        # Since we don't have direct access to SelfStateWindow here, we'll emit a signal or use global routing.
        # But we can also just emit an action_requested signal that the UIController handles.
        self.status_btn.clicked.connect(lambda: self.action_requested.emit("open_status"))
        self.container_layout.addWidget(self.status_btn)
        
        # Close Button
        self.close_btn = QPushButton("×")
        self.close_btn.setFixedSize(28, 28)
        self.close_btn.setStyleSheet("""
            QPushButton {
                background-color: transparent;
                color: rgba(255,255,255,150);
                font-size: 20px;
                border-radius: 6px;
            }
            QPushButton:hover {
                background-color: rgba(255, 255, 255, 20);
                color: white;
            }
        """)
        self.close_btn.clicked.connect(self.hide)
        self.container_layout.addWidget(self.close_btn)
        
        self.main_layout.addWidget(self.container)
        
        # Drop Shadow
        shadow = QGraphicsDropShadowEffect(self)
        shadow.setBlurRadius(20)
        shadow.setXOffset(0)
        shadow.setYOffset(10)
        shadow.setColor(QColor(0, 0, 0, 150))
        self.container.setGraphicsEffect(shadow)

    def paintEvent(self, event):
        painter = QPainter(self)
        painter.setRenderHint(QPainter.Antialiasing)
        
        path = QPainterPath()
        rect = self.rect()
        
        # Determine background color based on state
        bg_color = QColor(24, 22, 34, 245)
        if self.current_dock_state in [DockState.ACTION_REQUIRED, DockState.ERROR, DockState.ATTENTION]:
            bg_color = QColor(40, 10, 15, 245)  # Error/Attention Reddish
        elif self.current_dock_state == DockState.SUCCESS:
            bg_color = QColor(10, 40, 20, 245)  # Success Greenish
            
        path.addRoundedRect(rect, 16, 16)
        painter.fillPath(path, bg_color)
        
        painter.setPen(QColor(255, 255, 255, 40))
        painter.drawPath(path)

    def anchor_top_center(self):
        screen = QApplication.primaryScreen().availableGeometry()
        x = screen.x() + (screen.width() - self.width()) // 2
        y = screen.y() + 20
        self.move(x, y)

    def mousePressEvent(self, event):
        # Allow dragging the dock
        if event.button() == Qt.LeftButton:
            self.drag_pos = event.globalPosition().toPoint() - self.frameGeometry().topLeft()
            event.accept()

    def mouseMoveEvent(self, event):
        if event.buttons() == Qt.LeftButton and hasattr(self, 'drag_pos'):
            self.move(event.globalPosition().toPoint() - self.drag_pos)
            event.accept()

    def update_presence(self, state, data):
        self.current_brain_state = state
        
        if state == "idle":
            self.set_dock_state(DockState.HIDDEN)
            return
            
        if state in ["attention", "needs_attention", "waiting_for_user"]:
            self.set_dock_state(DockState.ATTENTION)
        elif state == "error":
            self.set_dock_state(DockState.ERROR)
        elif state == "success":
            self.set_dock_state(DockState.SUCCESS)
        elif state == "working":
            self.set_dock_state(DockState.WORKING)
        elif state == "waiting":
            self.set_dock_state(DockState.WAITING)
        else:
            self.set_dock_state(DockState.WORKING)
            
        msg = data.get("message", state.capitalize()) if data else state.capitalize()
        self.status_label.setText(msg)

    def set_dock_state(self, state):
        self.current_dock_state = state
        
        if state == DockState.HIDDEN:
            self.hide()
            return
            
        if state == DockState.WORKING:
            self.dot.setStyleSheet("background-color: #3b82f6; border-radius: 6px;") # Blue
        elif state == DockState.ATTENTION or state == DockState.WAITING:
            self.dot.setStyleSheet("background-color: #f59e0b; border-radius: 6px;") # Orange
        elif state == DockState.SUCCESS:
            self.dot.setStyleSheet("background-color: #10b981; border-radius: 6px;") # Green
        elif state == DockState.ERROR:
            self.dot.setStyleSheet("background-color: #ef4444; border-radius: 6px;") # Red
        else:
            self.dot.setStyleSheet("background-color: #7b5cff; border-radius: 6px;") # Purple
            
        # Ensure it's correctly anchored if it was hidden
        if self.isHidden():
            self.anchor_top_center()
            self.show()
            
        self.update() # Force repaint for background color
