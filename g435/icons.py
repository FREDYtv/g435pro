"""Иконки Font Awesome 6 Free (Solid). Шрифт — SIL OFL 1.1, значки — CC BY 4.0 (см. README).
Шрифт встроен в код (g435/icons_font.py), ничего докладывать не нужно. Если загрузка не удалась — значки просто не рисуются."""
import base64
import sys

from PySide6.QtCore import QByteArray, QRectF, Qt
from PySide6.QtGui import QColor, QFont, QFontDatabase, QIcon, QPainter, QPixmap

_family = None
_CODES = {"house": "f015", "headphones": "f025", "flask": "f0c3", "gear": "f013", "rotate": "f2f1", "arrow-left": "f060", "copy": "f0c5", "trash-can": "f2ed", "power-off": "f011", "microphone": "f130", "plug": "f1e6", "circle-info": "f05a", "bolt": "f0e7", "clock": "f017", "folder-open": "f07c", "plug-circle-bolt": "e55b", "circle-check": "f058", "xmark": "f00d", "battery-three-quarters": "f241", "satellite-dish": "f7c0", "wave-square": "f83e", "moon": "f186", "sliders": "f1de", "bell": "f0f3", "circle-half-stroke": "f042"}
_codes = {}


def load():
    """Вызывать после создания QApplication. True — шрифт загружен."""
    global _family, _codes
    if _family:
        return True
    try:
        from .icons_font import DATA
        fid = QFontDatabase.addApplicationFontFromData(QByteArray(base64.b64decode("".join(DATA))))
        fams = QFontDatabase.applicationFontFamilies(fid) if fid >= 0 else []
        _codes = {k: chr(int(v, 16)) for k, v in _CODES.items()}
        _family = fams[0] if fams else None
    except Exception:                                  # noqa: BLE001 — без значков программа остаётся рабочей
        _family = None
    return bool(_family)


def glyph(name):
    return _codes.get(name, "")


def pixmap(name, color, px=18, dpr=2.0):
    pm = QPixmap(int(px * dpr), int(px * dpr)); pm.setDevicePixelRatio(dpr); pm.fill(Qt.transparent)
    if not _family or name not in _codes:
        return pm
    p = QPainter(pm); p.setRenderHint(QPainter.Antialiasing); p.setRenderHint(QPainter.TextAntialiasing)
    f = QFont(_family); f.setPixelSize(int(px * 0.9)); p.setFont(f); p.setPen(QColor(color))
    p.drawText(QRectF(0, 0, px, px), Qt.AlignCenter, _codes[name]); p.end()
    return pm


def icon(name, color, px=18):
    return QIcon(pixmap(name, color, px))
