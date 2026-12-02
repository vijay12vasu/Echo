from PySide6.QtWidgets import (QWidget, QVBoxLayout, QHBoxLayout, QLabel,
                               QScrollArea, QFrame, QGridLayout, QPushButton, QGraphicsDropShadowEffect)
from PySide6.QtCore import Qt, Signal, Slot
from PySide6.QtGui import QShortcut, QKeySequence, QColor

class StateItem(QFrame):
    def __init__(self, title, value):
        super().__init__()
        layout = QVBoxLayout(self)
        layout.setContentsMargins(10, 10, 10, 10)
        
        self.title_label = QLabel(title)
        self.title_label.setStyleSheet("color: #a78bfa; font-size: 11px; font-weight: bold; background: transparent;")
        
        self.value_label = QLabel(str(value))
        self.value_label.setWordWrap(True)
        self.value_label.setStyleSheet("color: white; font-size: 13px; font-weight: bold; background: transparent;")
        
        layout.addWidget(self.title_label)
        layout.addWidget(self.value_label)
        
        self.setStyleSheet("""
            StateItem {
                background-color: rgba(255, 255, 255, 10);
                border-radius: 8px;
            }
        """)

    def update_value(self, new_value):
        self.value_label.setText(str(new_value))

class SelfStateWindow(QWidget):
    close_requested = Signal()

    def __init__(self):
        super().__init__()
        self.setWindowFlags(Qt.Window | Qt.FramelessWindowHint | Qt.WindowStaysOnTopHint)
        self.setAttribute(Qt.WA_TranslucentBackground)
        self.resize(400, 600)
        
        self.init_ui()
        self.anchor_center()

    def init_ui(self):
        self.main_layout = QVBoxLayout(self)
        self.main_layout.setContentsMargins(0, 0, 0, 0)
        
        self.container = QWidget()
        self.container.setStyleSheet("""
            QWidget#container {
                background-color: rgba(24, 22, 34, 250);
                border-radius: 20px;
                border: 1px solid rgba(255, 255, 255, 40);
            }
        """)
        self.container.setObjectName("container")
        self.container_layout = QVBoxLayout(self.container)
        self.container_layout.setContentsMargins(20, 20, 20, 20)
        
        # Header
        header_layout = QHBoxLayout()
        header = QLabel("Echo Self State")
        header.setStyleSheet("color: #7b5cff; font-size: 18px; font-weight: bold; background: transparent;")
        header_layout.addWidget(header)
        header_layout.addStretch()
        
        close_btn = QPushButton("×")
        close_btn.setFixedSize(24, 24)
        close_btn.setStyleSheet("""
            QPushButton {
                background-color: transparent;
                color: rgba(255,255,255,150);
                font-size: 18px;
                font-weight: bold;
                border-radius: 12px;
            }
            QPushButton:hover {
                background-color: rgba(255, 255, 255, 20);
                color: white;
            }
        """)
        close_btn.clicked.connect(self.close)
        header_layout.addWidget(close_btn)
        
        self.container_layout.addLayout(header_layout)
        
        # Scroll area
        self.scroll_area = QScrollArea()
        self.scroll_area.setWidgetResizable(True)
        self.scroll_area.setFrameShape(QFrame.NoFrame)
        self.scroll_area.setStyleSheet("background: transparent; border: none;")
        
        self.content_widget = QWidget()
        self.content_layout = QVBoxLayout(self.content_widget)
        self.content_layout.setAlignment(Qt.AlignTop)
        
        # Dynamic State Widgets
        self.identity_item = StateItem("Identity", "Echo")
        self.task_item = StateItem("Current Task", "Waiting for a task")
        self.priority_item = StateItem("Current Priority", "Ready to assist")
        self.outcome_item = StateItem("Recent Outcome", "No significant outcome yet")
        
        grid_layout = QGridLayout()
        self.conf_item = StateItem("Confidence", "80%")
        self.uncert_item = StateItem("Uncertainty", "20%")
        self.curio_item = StateItem("Curiosity", "60%")
        self.caut_item = StateItem("Caution", "40%")
        self.satis_item = StateItem("Satisfaction", "0%")
        self.frust_item = StateItem("Frustration", "0%")
        
        grid_layout.addWidget(self.conf_item, 0, 0)
        grid_layout.addWidget(self.uncert_item, 0, 1)
        grid_layout.addWidget(self.curio_item, 1, 0)
        grid_layout.addWidget(self.caut_item, 1, 1)
        grid_layout.addWidget(self.satis_item, 2, 0)
        grid_layout.addWidget(self.frust_item, 2, 1)
        
        self.capab_item = StateItem("Capabilities", "Loading...")
        self.limit_item = StateItem("Limitations", "Loading...")
        
        self.content_layout.addWidget(self.identity_item)
        self.content_layout.addWidget(self.task_item)
        self.content_layout.addWidget(self.priority_item)
        self.content_layout.addLayout(grid_layout)
        self.content_layout.addWidget(self.outcome_item)
        self.content_layout.addWidget(self.capab_item)
        self.content_layout.addWidget(self.limit_item)
        
        self.scroll_area.setWidget(self.content_widget)
        self.container_layout.addWidget(self.scroll_area)
        
        self.main_layout.addWidget(self.container)
        
        # Add drop shadow
        shadow = QGraphicsDropShadowEffect(self)
        shadow.setBlurRadius(30)
        shadow.setXOffset(0)
        shadow.setYOffset(15)
        shadow.setColor(QColor(0, 0, 0, 180))
        self.container.setGraphicsEffect(shadow)
        
        QShortcut(QKeySequence("Esc"), self).activated.connect(self.close)

    def anchor_center(self):
        screen = self.screen().availableGeometry()
        x = screen.x() + (screen.width() - self.width()) // 2
        y = screen.y() + (screen.height() - self.height()) // 2
        self.move(x, y)

    @Slot(dict)
    def update_state(self, state: dict):
        self.identity_item.update_value(state.get("identity_name", "Echo"))
        self.task_item.update_value(state.get("current_active_task", "Waiting for a task"))
        self.priority_item.update_value(", ".join(state.get("current_priorities", ["Ready to assist"])))
        self.outcome_item.update_value(state.get("last_significant_outcome", "No significant outcome yet"))
        
        self.conf_item.update_value(f"{int(state.get('confidence', 0.8) * 100)}%")
        self.uncert_item.update_value(f"{int(state.get('uncertainty', 0.2) * 100)}%")
        self.curio_item.update_value(f"{int(state.get('curiosity', 0.5) * 100)}%")
        self.caut_item.update_value(f"{int(state.get('caution', 0.5) * 100)}%")
        self.satis_item.update_value(f"{int(state.get('satisfaction', 0.0) * 100)}%")
        self.frust_item.update_value(f"{int(state.get('frustration', 0.0) * 100)}%")
        
        self.capab_item.update_value("\n".join(f"• {c}" for c in state.get("capabilities", [])))
        self.limit_item.update_value("\n".join(f"• {c}" for c in state.get("limitations", [])))
