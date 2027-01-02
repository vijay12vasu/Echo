"""
interfaces/qt_pilot_overlay.py

Native PySide6 lightweight Pilot overlay widgets matching Echo's dark obsidian aesthetic:
- PilotStatusPill: top-center floating indicator with clickable red STOP (Escx2) button.
- PilotCursorMarker: click-through translucent ring marker showing where Pilot is clicking.

Adapted cleanly from OpenUltron's floating Pilot pill & reticle UX (Apache License 2.0)
without global OS cursor hooks. Shown ONLY while a Pilot task is actively running.
"""

from __future__ import annotations

from typing import Callable, Optional

from PySide6.QtCore import Qt, Signal
from PySide6.QtGui import QColor, QPainter, QPen
from PySide6.QtWidgets import (
    QApplication,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QWidget,
)


class PilotCursorMarker(QWidget):
    """Click-through red targeting reticle positioned around Pilot's active target coordinate."""

    def __init__(self, parent: Optional[QWidget] = None):
        super().__init__(parent)
        self.setWindowFlags(
            Qt.FramelessWindowHint
            | Qt.Tool
            | Qt.WindowStaysOnTopHint
            | Qt.WindowTransparentForInput
        )
        self.setAttribute(Qt.WA_TranslucentBackground, True)
        self.setAttribute(Qt.WA_TransparentForMouseEvents, True)
        self.setAttribute(Qt.WA_ShowWithoutActivating, True)
        self.setFixedSize(44, 44)

    def show_at(self, x: int, y: int) -> None:
        self.move(int(x) - 22, int(y) - 22)
        if not self.isVisible():
            self.show()
        self.raise_()
        self.update()

    def paintEvent(self, _event) -> None:
        painter = QPainter(self)
        painter.setRenderHint(QPainter.Antialiasing, True)
        pen = QPen(QColor(239, 68, 68, 225), 2.5)
        painter.setPen(pen)
        painter.drawEllipse(6, 6, 32, 32)
        painter.setBrush(QColor(239, 68, 68, 190))
        painter.drawEllipse(19, 19, 6, 6)


class PilotStatusPill(QWidget):
    """Tiny top-center obsidian capsule showing Pilot status with Pause/Resume and End buttons."""

    pause_requested = Signal()
    stop_requested = Signal()

    def __init__(
        self,
        stop_callback: Optional[Callable[[], None]] = None,
        pause_callback: Optional[Callable[[], None]] = None,
        parent: Optional[QWidget] = None,
    ):
        super().__init__(parent)
        self._stop_callback = stop_callback
        self._pause_callback = pause_callback
        self._is_paused = False
        self.setWindowFlags(
            Qt.FramelessWindowHint
            | Qt.Tool
            | Qt.WindowStaysOnTopHint
        )
        self.setAttribute(Qt.WA_TranslucentBackground, True)
        self.setAttribute(Qt.WA_ShowWithoutActivating, True)

        layout = QHBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(0)

        self.pill = QWidget(self)
        self.pill.setObjectName("pilotPill")
        self.pill.setStyleSheet("""
            QWidget#pilotPill {
                background-color: rgba(15, 15, 20, 244);
                border: 1px solid rgba(239, 68, 68, 0.45);
                border-radius: 18px;
            }
        """)
        pill_layout = QHBoxLayout(self.pill)
        pill_layout.setContentsMargins(14, 7, 10, 7)
        pill_layout.setSpacing(8)

        self.dot = QLabel("●", self.pill)
        self.dot.setStyleSheet("color: #ef4444; font-size: 11px; background: transparent;")
        pill_layout.addWidget(self.dot)

        self.status_label = QLabel("Pilot • Active", self.pill)
        self.status_label.setStyleSheet(
            "color: #f4f4f6; font-size: 12px; font-weight: 500; background: transparent;"
        )
        pill_layout.addWidget(self.status_label)

        self.pause_btn = QPushButton("Pause", self.pill)
        self.pause_btn.setObjectName("pilotPauseBtn")
        self.pause_btn.setCursor(Qt.PointingHandCursor)
        self.pause_btn.setToolTip("Pause / Resume Pilot")
        self.pause_btn.clicked.connect(self.trigger_pause_toggle)
        pill_layout.addWidget(self.pause_btn)

        self.stop_btn = QPushButton("End", self.pill)
        self.stop_btn.setObjectName("pilotStopBtn")
        self.stop_btn.setCursor(Qt.PointingHandCursor)
        self.stop_btn.setToolTip("End (Esc)")
        self.stop_btn.setStyleSheet("""
            QPushButton#pilotStopBtn {
                background-color: rgba(239, 68, 68, 0.90);
                color: #ffffff;
                border: none;
                border-radius: 11px;
                padding: 4px 10px;
                font-size: 11px;
                font-weight: 600;
            }
            QPushButton#pilotStopBtn:hover {
                background-color: rgba(220, 38, 38, 1.0);
            }
        """)
        self.stop_btn.clicked.connect(self.trigger_stop)
        pill_layout.addWidget(self.stop_btn)

        self._apply_pause_visuals(False)
        layout.addWidget(self.pill)
        self.adjustSize()

    def set_stop_callback(self, cb: Optional[Callable[[], None]]) -> None:
        self._stop_callback = cb

    def set_pause_callback(self, cb: Optional[Callable[[], None]]) -> None:
        self._pause_callback = cb

    def _apply_pause_visuals(self, paused: bool) -> None:
        self._is_paused = bool(paused)
        if self._is_paused:
            self.dot.setStyleSheet("color: #f59e0b; font-size: 11px; background: transparent;")
            self.pause_btn.setText("Resume")
            self.pause_btn.setStyleSheet("""
                QPushButton#pilotPauseBtn {
                    background-color: rgba(139, 92, 246, 0.90);
                    color: #ffffff;
                    border: none;
                    border-radius: 11px;
                    padding: 4px 10px;
                    font-size: 11px;
                    font-weight: 600;
                }
                QPushButton#pilotPauseBtn:hover {
                    background-color: rgba(124, 58, 237, 1.0);
                }
            """)
        else:
            self.dot.setStyleSheet("color: #ef4444; font-size: 11px; background: transparent;")
            self.pause_btn.setText("Pause")
            self.pause_btn.setStyleSheet("""
                QPushButton#pilotPauseBtn {
                    background-color: rgba(255, 255, 255, 0.12);
                    color: #f4f4f6;
                    border: none;
                    border-radius: 11px;
                    padding: 4px 10px;
                    font-size: 11px;
                    font-weight: 600;
                }
                QPushButton#pilotPauseBtn:hover {
                    background-color: rgba(255, 255, 255, 0.22);
                }
            """)

    def trigger_pause_toggle(self) -> None:
        self.pause_requested.emit()
        if callable(self._pause_callback):
            try:
                res = self._pause_callback()
                if isinstance(res, bool):
                    self._apply_pause_visuals(res)
                else:
                    self._apply_pause_visuals(not self._is_paused)
            except Exception:
                pass
        else:
            try:
                from execution.pilot_mode import toggle_pause_active_pilot
                paused_now = toggle_pause_active_pilot()
                self._apply_pause_visuals(bool(paused_now))
            except Exception:
                pass
        self._reposition_within_screen()

    def _reposition_within_screen(self) -> None:
        self.adjustSize()
        app = QApplication.instance()
        screen = app.primaryScreen() if app else None
        if screen is not None:
            geom = screen.availableGeometry()
            margin = 16
            max_x = max(geom.x() + margin, geom.x() + geom.width() - self.width() - margin)
            desired_x = geom.x() + (geom.width() - self.width()) // 2
            clamped_x = max(geom.x() + margin, min(desired_x, max_x))
            y = geom.y() + 14
            self.move(clamped_x, y)

    def trigger_stop(self) -> None:
        self.hide()
        self.stop_requested.emit()
        if callable(self._stop_callback):
            try:
                self._stop_callback()
            except Exception:
                pass
        else:
            try:
                from execution.pilot_mode import stop_active_pilot
                stop_active_pilot("Stopped via Pilot End button.")
            except Exception:
                pass

    def show_status(self, text: str, *, paused: Optional[bool] = None) -> None:
        clean = str(text or "Pilot • Active").strip()
        if len(clean) > 64:
            clean = clean[:61].rstrip() + "..."
        self.status_label.setText(clean)
        inferred_paused = clean.lower().startswith(("paused", "checkpoint")) if paused is None else bool(paused)
        self._apply_pause_visuals(inferred_paused)
        self._reposition_within_screen()
        if not self.isVisible():
            self.show()
        self.raise_()
