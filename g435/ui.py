from PySide6.QtCore import QEasingCurve, Signal, QPropertyAnimation, QRectF, Qt, Property, QVariantAnimation
from PySide6.QtGui import QColor, QFont, QFontMetrics, QPainter, QPainterPath, QPen
from PySide6.QtWidgets import (QAbstractButton, QComboBox, QFrame, QHBoxLayout, QLabel, QPushButton,
                               QScrollArea, QSizePolicy, QSlider, QStackedWidget, QVBoxLayout, QWidget)

THEMES = {
    "dark": dict(bg="#14161c", card="#1d2028", text="#f2f4f8", sub="#8b93a7", line="#2a2e39", accent="#4f8cff"),
    "light": dict(bg="#f4f6fa", card="#ffffff", text="#161a22", sub="#6b7385", line="#e3e7ee", accent="#2f6df6"),
}
GREEN, YELLOW, RED, GRAY = "#2ecc71", "#f5b301", "#ef4444", "#7b8394"


def level_color(p):
    return GRAY if p is None else GREEN if p > 30 else YELLOW if p > 15 else RED


class Toggle(QAbstractButton):
    def __init__(self, theme):
        super().__init__()
        self.setCheckable(True); self.setFixedSize(46, 26); self.setCursor(Qt.PointingHandCursor)
        self._t, self.theme = 0.0, theme
        self._a = QPropertyAnimation(self, b"pos_", self); self._a.setDuration(140)
        self.toggled.connect(lambda c: (self._a.setEndValue(1.0 if c else 0.0), self._a.start()))

    def get_pos(self): return self._t
    def set_pos(self, v): self._t = v; self.update()
    pos_ = Property(float, get_pos, set_pos)

    def setChecked(self, c):
        super().setChecked(c); self._t = 1.0 if c else 0.0; self.update()

    def paintEvent(self, _):
        p = QPainter(self); p.setRenderHint(QPainter.Antialiasing)
        off, on = QColor(self.theme["line"]), QColor(self.theme["accent"])
        c = QColor(*(int(off.red() + (on.red() - off.red()) * self._t),
                     int(off.green() + (on.green() - off.green()) * self._t),
                     int(off.blue() + (on.blue() - off.blue()) * self._t)))
        p.setPen(Qt.NoPen); p.setBrush(c); p.drawRoundedRect(self.rect(), 13, 13)
        p.setBrush(QColor("white")); p.drawEllipse(3 + 20 * self._t, 3, 20, 20)


class BatteryBar(QWidget):
    def __init__(self, theme):
        super().__init__()
        self.setFixedHeight(18); self.theme, self.v, self.color = theme, 0.0, GRAY
        self.anim = QVariantAnimation(self, duration=600, easingCurve=QEasingCurve.OutCubic)
        self.anim.valueChanged.connect(lambda x: (setattr(self, "v", x), self.update()))

    def set_value(self, pct):
        self.color = level_color(pct)
        self.anim.stop(); self.anim.setStartValue(self.v); self.anim.setEndValue((pct or 0) / 100); self.anim.start()

    def paintEvent(self, _):
        p = QPainter(self); p.setRenderHint(QPainter.Antialiasing); r = QRectF(self.rect())
        p.setPen(Qt.NoPen); p.setBrush(QColor(self.theme["line"])); p.drawRoundedRect(r, 9, 9)
        if self.v > 0:
            p.setBrush(QColor(self.color)); p.drawRoundedRect(QRectF(0, 0, max(18, r.width() * self.v), r.height()), 9, 9)


def scroll(widget):
    from PySide6.QtWidgets import QScrollArea
    a = QScrollArea(); a.setWidgetResizable(True); a.setFrameShape(QFrame.NoFrame)
    a.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff); a.setWidget(widget); return a


def card(theme):
    f = QFrame(); f.setObjectName("card"); return f


class Segmented(QWidget):
    """Современный переключатель-«пилюля» вместо выпадающего списка: без треугольников, колесо мыши ничего не меняет."""
    changed = Signal(object)

    def __init__(self, theme, items, value, expand=False):
        super().__init__()
        self.theme, self.items, self.expand, self._hover = theme, list(items), expand, -1
        vals = [v for _, v in self.items]
        self._i = vals.index(value) if value in vals else 0
        self.setCursor(Qt.PointingHandCursor); self.setMouseTracking(True); self.setFixedHeight(32)
        self._font = QFont("Segoe UI", 1); self._font.setPixelSize(12)
        fm = QFontMetrics(self._font)
        self._w = [fm.horizontalAdvance(t) + 24 for t, _ in self.items]
        if expand:
            self.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)
        else:
            self.setFixedWidth(sum(self._w) + 8)

    def value(self):
        return self.items[self._i][1]

    def setValue(self, v, emit=False):
        vals = [x for _, x in self.items]
        if v in vals:
            self._i = vals.index(v); self.update()
            if emit: self.changed.emit(v)

    def _rects(self):
        n, W = len(self.items), self.width() - 8
        if self.expand:
            return [QRectF(4 + k * W / n, 3, W / n, 26) for k in range(n)]
        out, x = [], 4.0
        for w in self._w:
            out.append(QRectF(x, 3, w, 26)); x += w
        return out

    def paintEvent(self, _):
        p = QPainter(self); p.setRenderHint(QPainter.Antialiasing)
        p.setPen(QPen(QColor(self.theme["line"]), 1)); p.setBrush(QColor(self.theme["bg"]))
        p.drawRoundedRect(QRectF(self.rect()).adjusted(.5, .5, -.5, -.5), 16, 16)
        p.setFont(self._font)
        for k, r in enumerate(self._rects()):
            if k == self._i:
                p.setPen(Qt.NoPen); p.setBrush(QColor(self.theme["accent"])); p.drawRoundedRect(r, 13, 13); p.setPen(QColor("white"))
            else:
                if k == self._hover:
                    p.setPen(Qt.NoPen); c = QColor(self.theme["line"]); p.setBrush(c); p.drawRoundedRect(r, 13, 13)
                p.setPen(QColor(self.theme["text"] if k == self._hover else self.theme["sub"]))
            p.drawText(r, Qt.AlignCenter, self.items[k][0])

    def _at(self, pos):
        for k, r in enumerate(self._rects()):
            if r.adjusted(-2, -3, 2, 3).contains(pos):
                return k
        return -1

    def mouseMoveEvent(self, e):
        k = self._at(e.position()); 
        if k != self._hover: self._hover = k; self.update()

    def leaveEvent(self, _):
        self._hover = -1; self.update()

    def mousePressEvent(self, e):
        k = self._at(e.position())
        if k >= 0 and k != self._i:
            self._i = k; self.update(); self.changed.emit(self.items[k][1])

    def wheelEvent(self, e):
        e.ignore()                                    # колесо прокручивает страницу, а не переключает значение


class NoWheelSlider(QSlider):
    def __init__(self, *a):
        super().__init__(*a); self.setFocusPolicy(Qt.ClickFocus)

    def wheelEvent(self, e):
        e.ignore()


def row(theme, title, widget, icon_name=None):
    from . import icons
    w = QWidget(); l = QHBoxLayout(w); l.setContentsMargins(0, 4, 0, 4); l.setSpacing(10)
    if icon_name and icons.glyph(icon_name):
        ic = QLabel(); ic.setFixedWidth(20); ic.setAlignment(Qt.AlignCenter)
        ic.setPixmap(icons.pixmap(icon_name, theme["sub"], 15)); l.addWidget(ic)
    t = QLabel(title); t.setObjectName("sub"); t.setWordWrap(True); l.addWidget(t, 1)
    l.addWidget(widget); return w


class NavButton(QAbstractButton):
    """Кнопка нижней панели: значок Font Awesome + подпись, активная подсвечивается акцентным цветом."""
    def __init__(self, theme, icon_name, text):
        super().__init__()
        self.theme, self.icon_name, self.label = theme, icon_name, text
        self.setCheckable(True); self.setCursor(Qt.PointingHandCursor); self.setFixedHeight(52)

    def paintEvent(self, _):
        from . import icons
        p = QPainter(self); p.setRenderHint(QPainter.Antialiasing)
        on = self.isChecked()
        col = self.theme["accent"] if on else self.theme["sub"]
        if on:
            p.setPen(Qt.NoPen); c = QColor(self.theme["accent"]); c.setAlpha(34); p.setBrush(c)
            p.drawRoundedRect(QRectF(self.rect()).adjusted(6, 2, -6, -2), 12, 12)
        elif self.underMouse():
            p.setPen(Qt.NoPen); p.setBrush(QColor(self.theme["line"])); p.drawRoundedRect(QRectF(self.rect()).adjusted(6, 2, -6, -2), 12, 12)
        pm = icons.pixmap(self.icon_name, col, 18)
        p.drawPixmap(int((self.width() - 18) / 2), 8, pm)
        f = QFont("Segoe UI", 1); f.setPixelSize(11); f.setBold(on); p.setFont(f); p.setPen(QColor(col))
        p.drawText(QRectF(0, 28, self.width(), 20), Qt.AlignHCenter | Qt.AlignVCenter, self.label)


class IconButton(QPushButton):
    """Кнопка с значком Font Awesome слева от текста (цвет значка берётся из темы)."""
    def __init__(self, theme, icon_name, text="", accent=False):
        super().__init__(text)
        from . import icons
        if icons.glyph(icon_name):
            self.setIcon(icons.icon(icon_name, "#ffffff" if accent else theme["text"], 16))
            from PySide6.QtCore import QSize
            self.setIconSize(QSize(16, 16))
        if accent:
            self.setObjectName("accent")
        self.setCursor(Qt.PointingHandCursor)


def sty(t):
    return f"""
    QLabel {{ color:{t['text']}; font-family:'Segoe UI Variable','Segoe UI'; font-size:13px; }}
    QLabel#sub {{ color:{t['sub']}; }}
    QLabel#big {{ font-size:64px; font-weight:700; }}
    QLabel#title {{ font-size:17px; font-weight:600; }}
    QLabel#section {{ color:{t['sub']}; font-size:11px; font-weight:700; letter-spacing:1px; }}
    QLabel#hint {{ color:{t['sub']}; font-size:11px; }}
    QFrame#card {{ background:{t['card']}; border-radius:16px; }}
    QPushButton {{ background:{t['card']}; color:{t['text']}; border:1px solid {t['line']}; border-radius:10px; padding:8px 12px;
                  font-family:'Segoe UI'; font-size:13px; }}
    QPushButton:hover {{ background:{t['line']}; }}
    QPushButton#accent {{ background:{t['accent']}; color:white; border:none; }}
    QLineEdit, QPlainTextEdit {{ background:{t['bg']}; color:{t['text']}; border:1px solid {t['line']}; border-radius:12px; padding:6px 10px;
                                 font-family:Consolas,'Segoe UI'; font-size:11px; }}
    QScrollArea, QScrollArea > QWidget > QWidget {{ background:transparent; border:none; }}
    QScrollBar:vertical {{ width:8px; background:transparent; }}
    QScrollBar::handle:vertical {{ background:{t['line']}; border-radius:4px; min-height:24px; }}
    QScrollBar::add-line, QScrollBar::sub-line {{ height:0; }}
    QSlider::groove:horizontal {{ height:4px; background:{t['line']}; border-radius:2px; }}
    QSlider::handle:horizontal {{ width:16px; margin:-6px 0; border-radius:8px; background:{t['accent']}; }}
    """
