"""Всплывающее уведомление в стиле приложения вместо стандартного пузыря трея."""
from PySide6.QtCore import QEasingCurve, QPropertyAnimation, QRectF, Qt, QTimer
from PySide6.QtGui import QColor, QPainter, QPen
from PySide6.QtWidgets import QApplication, QGraphicsDropShadowEffect, QHBoxLayout, QLabel, QVBoxLayout, QWidget

from . import icons


class Toast(QWidget):
    MARGIN = 14
    WIDTH, HEIGHT = 390, 104

    def __init__(self):
        super().__init__(None, Qt.Tool | Qt.FramelessWindowHint | Qt.WindowStaysOnTopHint | Qt.WindowDoesNotAcceptFocus)
        self.setAttribute(Qt.WA_TranslucentBackground)
        self.setAttribute(Qt.WA_ShowWithoutActivating)
        self.setFixedSize(self.WIDTH, self.HEIGHT)
        self.setCursor(Qt.PointingHandCursor)
        self._theme, self._accent, self._on_click, self._timeout = None, QColor("#4f8cff"), None, 7000

        m = self.MARGIN
        lay = QHBoxLayout(self)
        lay.setContentsMargins(m + 14, m + 12, m + 14, m + 12)
        lay.setSpacing(12)
        self.icon_lbl = QLabel()
        self.icon_lbl.setFixedSize(42, 42)
        self.icon_lbl.setAlignment(Qt.AlignCenter)
        lay.addWidget(self.icon_lbl, 0, Qt.AlignTop)
        col = QVBoxLayout()
        col.setContentsMargins(0, 0, 0, 0)
        col.setSpacing(3)
        self.title_lbl = QLabel()
        self.text_lbl = QLabel()
        self.text_lbl.setWordWrap(True)
        col.addWidget(self.title_lbl)
        col.addWidget(self.text_lbl, 1)
        lay.addLayout(col, 1)

        sh = QGraphicsDropShadowEffect(self)
        sh.setBlurRadius(26)
        sh.setOffset(0, 6)
        sh.setColor(QColor(0, 0, 0, 130))
        self.setGraphicsEffect(sh)

        self._fade_in = QPropertyAnimation(self, b"windowOpacity", self)
        self._fade_in.setDuration(180)
        self._fade_in.setEasingCurve(QEasingCurve.OutCubic)
        self._fade_out = QPropertyAnimation(self, b"windowOpacity", self)
        self._fade_out.setDuration(220)
        self._fade_out.setEasingCurve(QEasingCurve.InCubic)
        self._fade_out.finished.connect(self.hide)
        self._timer = QTimer(self)
        self._timer.setSingleShot(True)
        self._timer.timeout.connect(self.hide_animated)
        self.hide()

    def paintEvent(self, _):
        if not self._theme:
            return
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        r = QRectF(self.rect()).adjusted(self.MARGIN, self.MARGIN, -self.MARGIN, -self.MARGIN)
        p.setPen(QPen(QColor(self._theme["line"]), 1))
        p.setBrush(QColor(self._theme["card"]))
        p.drawRoundedRect(r.adjusted(.5, .5, -.5, -.5), 16, 16)
        c = QColor(self._accent)
        c.setAlpha(210)
        p.setPen(Qt.NoPen)
        p.setBrush(c)
        p.drawRoundedRect(QRectF(r.left() + 1, r.top() + 18, 4, r.height() - 36), 2, 2)

    def show_message(self, title, text, icon_name="bell", accent="#4f8cff", theme=None, timeout=7000, on_click=None):
        self._theme = theme or {"bg": "#14161c", "card": "#1d2028", "text": "#f2f4f8", "sub": "#8b93a7", "line": "#2a2e39", "accent": "#4f8cff"}
        self._accent = QColor(accent)
        self._on_click, self._timeout = on_click, timeout
        t = self._theme
        c = self._accent
        self.icon_lbl.setStyleSheet(f"background: rgba({c.red()},{c.green()},{c.blue()},42); border-radius: 21px;")
        self.icon_lbl.setPixmap(icons.pixmap(icon_name, accent, 21))
        self.title_lbl.setText(title)
        self.title_lbl.setStyleSheet(f"color:{t['text']}; font-family:'Segoe UI'; font-size:13px; font-weight:600;")
        self.text_lbl.setText(text)
        self.text_lbl.setStyleSheet(f"color:{t['sub']}; font-family:'Segoe UI'; font-size:12px;")
        self.setToolTip("Нажмите, чтобы открыть G435 Pro")
        self._timer.stop()
        self._fade_out.stop()
        self._place()
        self.setWindowOpacity(0.0)
        self.show()
        self.raise_()
        self._fade_in.stop()
        self._fade_in.setStartValue(0.0)
        self._fade_in.setEndValue(1.0)
        self._fade_in.start()
        self._timer.start(timeout)
        self.update()

    def _place(self):
        scr = QApplication.primaryScreen()
        if scr is None:
            return
        g = scr.availableGeometry()
        self.move(g.right() - self.width() - 8, g.bottom() - self.height() - 8)

    def hide_animated(self):
        self._timer.stop()
        if not self.isVisible():
            return
        self._fade_in.stop()
        self._fade_out.stop()
        self._fade_out.setStartValue(self.windowOpacity())
        self._fade_out.setEndValue(0.0)
        self._fade_out.start()

    def enterEvent(self, e):
        self._timer.stop()
        super().enterEvent(e)

    def leaveEvent(self, e):
        if self.isVisible():
            self._timer.start(min(self._timeout, 3000))
        super().leaveEvent(e)

    def mousePressEvent(self, e):
        if e.button() == Qt.LeftButton:
            self._timer.stop()
            self._fade_out.stop()
            self.setWindowOpacity(0.0)
            self.hide()
            if callable(self._on_click):
                self._on_click()
            e.accept()
            return
        super().mousePressEvent(e)
