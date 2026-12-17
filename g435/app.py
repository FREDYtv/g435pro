import os
import sys
import time

from PySide6.QtCore import QAbstractNativeEventFilter, QObject, QPoint, QRectF, Qt, QTimer, QVariantAnimation, Signal
from PySide6.QtGui import (QAction, QColor, QFont, QFontMetricsF, QGuiApplication, QIcon, QPainter, QPainterPath,
                           QPen, QPixmap)
from PySide6.QtNetwork import QLocalServer, QLocalSocket
from PySide6.QtWidgets import (QApplication, QComboBox, QGridLayout, QHBoxLayout, QLabel, QLineEdit, QMenu, QPlainTextEdit, QPushButton,
                               QButtonGroup, QSlider, QStackedWidget, QSystemTrayIcon, QVBoxLayout, QWidget)

from .keepalive import KeepAlive
from . import power
from .monitor import Monitor, State
from .settings import DIR, Settings, set_autostart
from .toast import Toast
from .winsession import SessionWatcher
from . import icons, logs
from .ui import (GRAY, THEMES, YELLOW, BatteryBar, IconButton, NavButton, Segmented, Toggle, card, level_color, row, scroll, sty)

POWER_NOTE = ("Выключение — команда из официального Update Tool Logitech, на вашем железе её нужно проверить. "
              "Включить по радио нельзя: выключенные наушники не слушают эфир.")


def _shade(c, k):
    return QColor(int(c.red() * k), int(c.green() * k), int(c.blue() * k))


def _outlined_text(p, rect, text, px, fill, outline, width):
    f = QFont("Segoe UI", 1); f.setBold(True); f.setPixelSize(px)
    fm = QFontMetricsF(f)
    path = QPainterPath()
    path.addText(rect.center().x() - fm.horizontalAdvance(text) / 2,
                 rect.center().y() + (fm.ascent() - fm.descent()) / 2, f, text)
    p.setBrush(Qt.NoBrush); p.setPen(QPen(outline, width, Qt.SolidLine, Qt.RoundCap, Qt.RoundJoin)); p.drawPath(path)
    p.setPen(Qt.NoPen); p.setBrush(fill); p.drawPath(path)


class SessionFilter(QAbstractNativeEventFilter):
    """Не даёт Qt самому реагировать на завершение сеанса Windows (иначе Qt закрывает процесс раньше выключения наушников).
    Сообщения обрабатывает наш SessionWatcher; здесь Qt-окнам просто отвечаем «согласны»."""
    WM_QUERYENDSESSION, WM_ENDSESSION = 0x0011, 0x0016

    def nativeEventFilter(self, eventType, message):
        try:
            if bytes(eventType) == b"windows_generic_MSG":
                import ctypes
                from ctypes import wintypes
                msg = wintypes.MSG.from_address(int(message))
                if msg.message == self.WM_QUERYENDSESSION:
                    return True, 1
                if msg.message == self.WM_ENDSESSION:
                    return True, 0
        except Exception:
            pass
        return False, 0


TRAY_STYLES = [("Плашка", "badge"), ("Контур", "outline"), ("Кольцо", "ring"), ("Цифры", "text")]
TRAY_SIZES = [("Мелкий", "small"), ("Средний", "medium"), ("Крупный", "large")]
TRAY_COLORS = [("По уровню", "level"), ("Моно", "mono")]
_SIZE_K = {"small": 0.74, "medium": 0.92, "large": 1.0}


def make_icon(pct, style="badge", size="medium", colors="level"):
    """Значок для трея (рисуется 64×64, Windows сам уменьшает). style: плашка / контур / кольцо / цифры."""
    pm = QPixmap(64, 64); pm.fill(Qt.transparent)
    p = QPainter(pm); p.setRenderHint(QPainter.Antialiasing)
    col = QColor(GRAY) if pct is None else (QColor("#e9ecf2") if colors == "mono" else QColor(level_color(pct)))
    text = "?" if pct is None else str(pct)
    k = _SIZE_K.get(size, 0.92); box = 64 * k; x0 = (64 - box) / 2
    rect = QRectF(x0, x0, box, box)
    px = int((46 if len(text) < 3 else 36) * k)
    dark = QColor(18, 19, 24, 215)
    if style == "outline":
        w = max(4.0, 6 * k)
        p.setPen(QPen(col, w)); p.setBrush(dark)
        p.drawRoundedRect(rect.adjusted(w / 2, w / 2, -w / 2, -w / 2), box * 0.24, box * 0.24)
        _outlined_text(p, rect, text, px, col if colors == "level" else QColor("white"), QColor(0, 0, 0, 230), 4)
    elif style == "ring":
        w = max(6.0, 8 * k)
        p.setPen(Qt.NoPen); p.setBrush(QColor(18, 19, 24, 200)); p.drawEllipse(rect)
        ring = rect.adjusted(w / 2, w / 2, -w / 2, -w / 2)
        p.setBrush(Qt.NoBrush); p.setPen(QPen(QColor(255, 255, 255, 55), w)); p.drawEllipse(ring)
        if pct:
            p.setPen(QPen(col, w, Qt.SolidLine, Qt.RoundCap)); p.drawArc(ring, 90 * 16, -int(360 * 16 * max(0, min(100, pct)) / 100))
        _outlined_text(p, rect, text, int(px * 0.78), QColor("white"), QColor(0, 0, 0, 230), 4)
    elif style == "text":
        _outlined_text(p, rect, text, int(px * 1.05), col, QColor(0, 0, 0, 230), 7)
    else:                                                       # badge
        fill = _shade(col, 0.55) if colors == "level" else QColor(58, 61, 72)
        p.setPen(Qt.NoPen); p.setBrush(fill); p.drawRoundedRect(rect, box * 0.22, box * 0.22)
        _outlined_text(p, rect, text, px, QColor("white"), _shade(fill, 0.5), 3)
    p.end()
    return QIcon(pm)


def preview_pixmap(style, size, colors):
    """Полоска предпросмотра на тёмном фоне: как значок выглядит при разном заряде."""
    pm = QPixmap(320, 76); pm.fill(Qt.transparent)
    p = QPainter(pm); p.setRenderHint(QPainter.Antialiasing)
    p.setPen(Qt.NoPen); p.setBrush(QColor("#1b1c21")); p.drawRoundedRect(QRectF(0, 0, 320, 76), 14, 14)
    for n, v in enumerate((100, 72, 25, 9, None)):
        p.drawPixmap(10 + n * 61, 6, make_icon(v, style, size, colors).pixmap(56, 56))
    p.end(); return pm


class Window(QWidget):
    HOME, LAB, SETTINGS = 0, 1, 2

    def __init__(self, app):
        super().__init__(None, Qt.Tool | Qt.FramelessWindowHint | Qt.WindowStaysOnTopHint)
        self.app, self.s = app, app.s
        self.setAttribute(Qt.WA_TranslucentBackground); self.setFixedSize(380, 700)
        self.root = QVBoxLayout(self); self.root.setContentsMargins(16, 14, 16, 10); self.root.setSpacing(8)
        self.stack = None
        self.pages_key = None
        self.build()

    def paintEvent(self, _):
        p = QPainter(self); p.setRenderHint(QPainter.Antialiasing)
        p.setPen(QColor(self.t["line"])); p.setBrush(QColor(self.t["bg"]))
        p.drawRoundedRect(QRectF(self.rect()).adjusted(.5, .5, -.5, -.5), 22, 22)

    # ---- каркас: заголовок, страницы, нижняя навигация -----------------------------------------------
    def build(self, tab=0):
        self.t = THEMES[self.s["theme"]]; self.setStyleSheet(sty(self.t))
        show_lab = bool(self.s.get("show_lab"))
        self.pages_key = (self.s["theme"], show_lab)
        while self.root.count():                                   # полностью пересобираем (смена темы)
            it = self.root.takeAt(0)
            if it.widget(): it.widget().deleteLater()
            elif it.layout(): self._drop(it.layout())
        h = QHBoxLayout(); h.setSpacing(10)
        ic = QLabel(); ic.setPixmap(icons.pixmap("headphones", self.t["accent"], 22)); h.addWidget(ic)
        tl = QLabel("Logitech G435"); tl.setObjectName("title"); h.addWidget(tl, 1)
        self.root.addLayout(h)
        self.stack = QStackedWidget()
        self.stack.addWidget(self.home()); self.stack.addWidget(self.lab_page()); self.stack.addWidget(self.settings_page())
        self.root.addWidget(self.stack, 1)
        nav = QHBoxLayout(); nav.setSpacing(4); self.nav = QButtonGroup(self); self.nav.setExclusive(True)
        items = [(self.HOME, "house", "Главная")]
        if show_lab:
            items.append((self.LAB, "flask", "Лаборатория"))
        items.append((self.SETTINGS, "gear", "Настройки"))
        for page, ico, txt in items:
            b = NavButton(self.t, ico, txt); self.nav.addButton(b, page); nav.addWidget(b, 1)
        self.nav.idClicked.connect(self.go)
        self.root.addLayout(nav)
        if tab == self.LAB and not show_lab:
            tab = self.SETTINGS
        self.go(tab)

    def _drop(self, lay):
        while lay.count():
            it = lay.takeAt(0)
            if it.widget(): it.widget().deleteLater()
            elif it.layout(): self._drop(it.layout())

    def go(self, k):
        self.stack.setCurrentIndex(k)
        b = self.nav.button(k)
        if b: b.setChecked(True)
        if k == self.LAB: self.refresh_lab_log()

    @property
    def current(self):
        return self.stack.currentIndex()

    # ---- Главная -------------------------------------------------------------------------------------
    def home(self):
        w = QWidget(); v = QVBoxLayout(w); v.setContentsMargins(0, 0, 0, 0); v.setSpacing(12)
        c = card(self.t); cv = QVBoxLayout(c); cv.setContentsMargins(20, 16, 20, 18)
        self.big = QLabel("—"); self.big.setObjectName("big"); self.big.setAlignment(Qt.AlignCenter)
        self.bar = BatteryBar(self.t); self.sub = QLabel(""); self.sub.setObjectName("hint"); self.sub.setAlignment(Qt.AlignCenter)
        cv.addWidget(self.big); cv.addWidget(self.bar); cv.addWidget(self.sub); v.addWidget(c)
        c2 = card(self.t); c2v = QVBoxLayout(c2); c2v.setContentsMargins(20, 12, 20, 12)
        self.l_conn, self.l_stat, self.l_mv, self.l_upd = (QLabel("—") for _ in range(4))
        for n, lb, ico in (("Подключение", self.l_conn, "plug"), ("Статус", self.l_stat, "circle-info"),
                           ("Напряжение", self.l_mv, "bolt"), ("Обновлено", self.l_upd, "clock")):
            lb.setAlignment(Qt.AlignRight | Qt.AlignVCenter); lb.setWordWrap(n == "Статус"); lb.setMaximumWidth(210 if n == "Статус" else 400); c2v.addWidget(row(self.t, n, lb, ico))
        v.addWidget(c2)
        c3 = card(self.t); c3v = QVBoxLayout(c3); c3v.setContentsMargins(20, 14, 20, 14)
        pn = QLabel(POWER_NOTE); pn.setObjectName("hint"); pn.setWordWrap(True); c3v.addWidget(pn)
        self.off_btn = IconButton(self.t, "power-off", "Выключить наушники"); self.off_btn.clicked.connect(lambda: self.app.run_lab("poweroff"))
        c3v.addWidget(self.off_btn)
        self.off_res = QLabel(""); self.off_res.setObjectName("hint"); self.off_res.setWordWrap(True); c3v.addWidget(self.off_res)
        v.addWidget(c3, 1)
        b = IconButton(self.t, "rotate", "Обновить сейчас", accent=True); b.clicked.connect(self.app.mon.refresh); v.addWidget(b)
        self.update_state(self.app.mon.state); return w

    # ---- Настройки -----------------------------------------------------------------------------------
    def settings_page(self):
        s = self.s
        col = QWidget(); v = QVBoxLayout(col); v.setContentsMargins(0, 0, 6, 0); v.setSpacing(6)

        def section(title):
            l = QLabel(title.upper()); l.setObjectName("section"); v.addSpacing(4); v.addWidget(l)
            c = card(self.t); cv = QVBoxLayout(c); cv.setContentsMargins(16, 8, 16, 10); cv.setSpacing(2); v.addWidget(c); return cv

        def toggle(key, cb=None):
            t = Toggle(self.t); t.setChecked(s[key])
            def f(x): s[key] = x; s.save(); cb and cb(x)
            t.toggled.connect(f); return t

        def pills(key, items, expand=False, cast=None):
            sg = Segmented(self.t, items, s[key], expand=expand)
            def f(val): s[key] = val; s.save(); self.app.apply()
            sg.changed.connect(f); return sg

        def block(cv, title, ctl, ico):                       # заголовок сверху, переключатель на всю ширину
            h = QHBoxLayout(); h.setSpacing(10)
            if icons.glyph(ico):
                ic = QLabel(); ic.setFixedWidth(20); ic.setAlignment(Qt.AlignCenter); ic.setPixmap(icons.pixmap(ico, self.t["sub"], 15)); h.addWidget(ic)
            t = QLabel(title); t.setObjectName("sub"); h.addWidget(t, 1)
            cv.addSpacing(4); cv.addLayout(h); cv.addWidget(ctl); cv.addSpacing(4)

        c = section("Заряд")
        c.addWidget(row(self.t, "Каждые, мин", pills("interval_min", [(str(m), m) for m in (5, 10, 15, 30, 60)]), "clock"))
        c.addWidget(row(self.t, "Уведомление о низком заряде", toggle("notify_low"), "bell"))
        c.addWidget(row(self.t, "Порог, %", pills("low_threshold", [(str(m), m) for m in (10, 15, 20, 30)]), "battery-three-quarters"))
        c.addWidget(row(self.t, "Предупреждать, если выключены", toggle("notify_off_on_start"), "circle-info"))

        c = section("Значок в трее")
        self.preview = QLabel(); self.preview.setAlignment(Qt.AlignCenter); c.addWidget(self.preview); self.update_preview()
        block(c, "Стиль", pills("tray_style", TRAY_STYLES, expand=True), "sliders")
        block(c, "Размер", pills("tray_size", TRAY_SIZES, expand=True), "headphones")
        block(c, "Цвета", pills("tray_colors", TRAY_COLORS, expand=True), "circle-half-stroke")

        c = section("Оформление")
        c.addWidget(row(self.t, "Тема", pills("theme", [("Тёмная", "dark"), ("Светлая", "light")]), "moon"))

        c = section("Автоматизация")
        c.addWidget(row(self.t, "Автозапуск с Windows", toggle("autostart", set_autostart), "power-off"))
        def set_mode(val):
            s["keepalive_mode"] = val; s.save(); self.app.ka.mode = val; self.app.ka.restart()
        sg = Segmented(self.t, [("Fluctuate", "fluctuate"), ("Sine", "sine")], s["keepalive_mode"]); sg.changed.connect(set_mode)
        c.addWidget(row(self.t, "Сигнал «не засыпать»", sg, "wave-square"))
        c.addWidget(row(self.t, "Выключать при завершении Windows", toggle("power_off_on_shutdown", lambda _x: self.app.sync_shutdown_task()), "power-off"))
        c.addWidget(row(self.t, "Выключать при уходе ПК в сон", toggle("power_off_on_sleep"), "moon"))
        self.cmd_edit = QLineEdit(s["off_cmd"]); self.cmd_edit.setPlaceholderText("команда, если наушники выключены при старте")
        def save_cmd(): s["off_cmd"] = self.cmd_edit.text(); s.save()
        self.cmd_edit.editingFinished.connect(save_cmd); c.addSpacing(4); c.addWidget(self.cmd_edit)
        h = QLabel("Если наушники всё равно засыпают — выберите сигнал Sine. Команда выполняется один раз при старте и после сна, если наушники выключены (например, скрипт внешнего «нажимателя» кнопки).")
        h.setObjectName("hint"); h.setWordWrap(True); c.addSpacing(4); c.addWidget(h)

        c = section("Диагностика")
        c.addWidget(row(self.t, "Показывать вкладку «Лаборатория»", toggle("show_lab", lambda _x: self.app.apply()), "flask"))
        h = QLabel("Эксперименты с донглом, журналы lab.log и events.log, копирование диагностики. Вкладка нужна не всегда — по умолчанию скрыта.")
        h.setObjectName("hint"); h.setWordWrap(True); c.addSpacing(4); c.addWidget(h)
        v.addStretch(1)
        return scroll(col)

    def update_preview(self):
        if hasattr(self, "preview"):
            s = self.s; self.preview.setPixmap(preview_pixmap(s["tray_style"], s["tray_size"], s["tray_colors"]))

    # ---- Лаборатория (отдельная вкладка) -------------------------------------------------------------
    LAB_ICONS = {"status": "circle-info", "poweroff": "power-off", "poweroff_usb": "plug-circle-bolt",
                 "service_conn": "satellite-dish", "reconnect": "rotate", "poweron_mmi": "bolt"}

    LAB_SHORT = {"status": "Статус связи", "poweroff": "Выключить (MMI)", "poweroff_usb": "Выкл. (донгл)",
                 "service_conn": "Service-связь", "reconnect": "Подъём связи", "poweron_mmi": "Включить (MMI)"}

    def lab_page(self):
        w = QWidget(); v = QVBoxLayout(w); v.setContentsMargins(0, 0, 0, 0); v.setSpacing(8)
        c = card(self.t); cv = QVBoxLayout(c); cv.setContentsMargins(14, 12, 14, 12); cv.setSpacing(8)
        n = QLabel("Только команды из официальной библиотеки Logitech (OTA/flash/DFU не используются). Каждый шаг пишется в журнал вместе с байтами."); n.setObjectName("hint"); n.setWordWrap(True); cv.addWidget(n)
        grid = QGridLayout(); grid.setSpacing(6)
        for k, (key, title) in enumerate(power.LAB.items()):
            b = IconButton(self.t, self.LAB_ICONS.get(key, "flask"), self.LAB_SHORT.get(key, title)); b.setToolTip(title)
            b.clicked.connect(lambda _=False, kk=key: self.app.run_lab(kk)); grid.addWidget(b, k // 2, k % 2)
        cv.addLayout(grid)
        t = Toggle(self.t); t.setChecked(self.s["wake_experiment"])
        def f(x): self.s["wake_experiment"] = x; self.s.save()
        t.toggled.connect(f); cv.addWidget(row(self.t, "Будить через донгл при старте (тест)", t, "bolt"))
        self.lab_res = QLabel("—"); self.lab_res.setObjectName("hint"); self.lab_res.setWordWrap(True); cv.addWidget(self.lab_res)
        self.log_pick = Segmented(self.t, [("lab.log · команды", "lab.log"), ("events.log · события", "events.log")], "lab.log", expand=True)
        self.log_pick.changed.connect(lambda _v: self.refresh_lab_log()); cv.addWidget(self.log_pick)
        self.lab_log = QPlainTextEdit(); self.lab_log.setReadOnly(True); self.lab_log.setMaximumBlockCount(300); self.lab_log.setMinimumHeight(120); cv.addWidget(self.lab_log, 1)
        bt = QHBoxLayout(); bt.setSpacing(6)
        for ico, txt, cb in (("copy", "Копировать", self.copy_logs), ("trash-can", "Очистить", self.clear_logs), ("folder-open", "Папка", self.open_dir)):
            b = IconButton(self.t, ico, txt); b.clicked.connect(cb); bt.addWidget(b, 1)
            if ico == "copy": b.setToolTip("Копирует lab.log + events.log + settings.json сразу, одним текстом")
        cv.addLayout(bt)
        v.addWidget(c, 1); self.refresh_lab_log(); return w

    def refresh_lab_log(self):
        if hasattr(self, "lab_log"):
            self.lab_log.setPlainText(logs.view(self.log_pick.value()))
            sb = self.lab_log.verticalScrollBar(); sb.setValue(sb.maximum())

    def copy_logs(self):
        text = logs.collect(); QApplication.clipboard().setText(text)
        self.lab_res.setText(f"Скопировано в буфер: lab.log + events.log + settings.json ({len(text)} символов). Вставьте в чат.")

    def clear_logs(self):
        n = logs.clear(); self.refresh_lab_log(); self.lab_res.setText(f"Журналы очищены ({n} файла).")

    def open_dir(self):
        try: os.startfile(DIR)
        except Exception as e:                       # noqa: BLE001
            self.lab_res.setText(f"Не удалось открыть папку: {e}")

    def show_lab_result(self, text):
        for lab in ("lab_res", "off_res"):
            if hasattr(self, lab): getattr(self, lab).setText(text)
        self.refresh_lab_log()

    def update_state(self, st: State):
        if not hasattr(self, "big"): return
        self.big.setText("—" if st.percent is None else f"{st.percent}%")
        self.big.setStyleSheet(f"color:{level_color(st.percent)};")
        self.bar.set_value(st.percent)
        if st.connection == "LIGHTSPEED" and st.ok:
            self.sub.setText("Заряжается · оценка по напряжению" if getattr(st, "charging", False)
                             else "Оценка по напряжению аккумулятора")
        else:
            self.sub.setText("Данные недоступны" if not st.ok else "Заряд сообщает Windows")
        self.l_conn.setText(st.connection); self.l_stat.setText(st.status)
        self.l_mv.setText(f"{st.mv} мВ" if st.mv else "недоступно")
        self.l_upd.setText(time.strftime("%H:%M:%S", time.localtime(st.updated)) if st.updated else "—")

    def toggle_at_tray(self):
        if self.isVisible(): self.hide(); return
        g = QApplication.primaryScreen().availableGeometry()
        self.move(g.right() - self.width() - 12, g.bottom() - self.height() - 12)
        self.show(); self.activateWindow()

    def event(self, e):
        if e.type() == e.Type.WindowDeactivate and self.isVisible() and QApplication.activePopupWidget() is None:
            self.hide()
        return super().event(e)


class Bridge(QObject):
    done = Signal(str)


class App:
    def __init__(self):
        self.qa = QApplication.instance() or QApplication(sys.argv)
        self._session_filter = SessionFilter()
        self.qa.installNativeEventFilter(self._session_filter)
        icons.load(); self.qa.setQuitOnLastWindowClosed(False)
        self.s = Settings(); self.ka = KeepAlive(self.s["keepalive_mode"])
        self.mon = Monitor(self.s); self.warned = False
        self.win = Window(self); self.toast = Toast()
        self.tray = QSystemTrayIcon(self.tray_icon(None)); self.tray.setToolTip("Logitech G435")
        m = QMenu(); a = QAction("Обновить сейчас", m); a.triggered.connect(self.mon.refresh); m.addAction(a)
        q = QAction("Выход", m); q.triggered.connect(self.quit); m.addAction(q); self.tray.setContextMenu(m)
        self.tray.activated.connect(lambda r: r in (QSystemTrayIcon.Trigger, QSystemTrayIcon.DoubleClick) and self.win.toggle_at_tray())
        self.mon.changed.connect(self.on_state); self.mon.woke.connect(self.mon.after_resume)
        self.mon.postponed.connect(self.on_refresh_postponed)
        self.bridge = Bridge(); self.bridge.done.connect(self.win.show_lab_result)
        self.watch = SessionWatcher(on_end=self.on_session_end, on_suspend=self.on_suspend, on_resume=self.mon.after_resume, log=self.mon._event, on_devchange=self.mon.devices_changed)
        self.watch.start()
        self.mon.startup_off.connect(self.on_startup_off)
        self.sync_shutdown_task()
        self.first = True
        self.ka.start()
        self.t = QTimer(); self.t.timeout.connect(lambda: self.win.update_state(self.mon.state)); self.t.start(3000)
        self.tray.show()

    def tray_icon(self, pct):
        return make_icon(pct, self.s["tray_style"], self.s["tray_size"], self.s["tray_colors"])

    def notify(self, title, text, icon_name, accent, timeout=7000):
        if hasattr(self, "toast"):
            self.toast.show_message(title, text, icon_name, accent, self.win.t, timeout, on_click=self.win.toggle_at_tray)

    def apply(self):
        if hasattr(self, "win") and hasattr(self.win, "update_preview"):
            self.win.update_preview()
        self.tray.setIcon(self.tray_icon(self.mon.state.percent))
        key = (self.s["theme"], bool(self.s.get("show_lab")))
        if self.win.pages_key != key:
            self.win.build(Window.SETTINGS)
        self.mon._ev.set()

    def on_state(self, st):
        self.tray.setIcon(self.tray_icon(st.percent))
        tip = f"{st.percent}%" + (f" ({st.mv} мВ)" if st.mv else "") if st.percent is not None else st.status
        if st.charging:
            tip += " · заряжается"
        self.tray.setToolTip("G435: " + tip)
        self.win.update_state(st)
        if st.ok and st.percent is not None and self.s["notify_low"]:
            if st.percent <= self.s["low_threshold"] and not self.warned:
                self.warned = True
                self.notify("G435: низкий заряд",
                            f"Осталось примерно {st.percent}% ({st.mv} мВ). Пора поставить на зарядку.",
                            "battery-three-quarters", level_color(st.percent), 8000)
            elif st.percent > self.s["low_threshold"] + 5:
                self.warned = False

    def on_refresh_postponed(self):
        self.notify("Обновление заряда отложено",
                    "Играет звук — чтобы не прервать его, заряд обновится после паузы.",
                    "clock", self.win.t["accent"], 5000)

    def on_startup_off(self):
        if self.s["notify_off_on_start"]:
            self.notify("G435 не на связи", "Наушники выключены. Включите их кнопкой питания.",
                        "power-off", YELLOW, 6000)

    def sync_shutdown_task(self, *_):
        """Запасной путь: задача планировщика на событие «начато завершение работы» (запускает `--off`). Ставится сама."""
        import threading
        from . import shutdowntask
        def work():
            try:
                code = shutdowntask.install() if self.s["power_off_on_shutdown"] else shutdowntask.remove()
                self.mon._event(f"задача завершения работы: {'установлена' if self.s['power_off_on_shutdown'] else 'удалена'}, код {code}")
            except Exception as e:                      # noqa: BLE001
                self.mon._event(f"задача завершения работы: ошибка {e!r}")
        threading.Thread(target=work, daemon=True).start()

    def run_lab(self, action):
        import threading
        self.bridge.done.emit("Выполняю…")
        threading.Thread(target=lambda: self.bridge.done.emit(power.lab_run(action)), daemon=True).start()

    def on_session_end(self):
        """Завершение Windows. Выключаем наушники ПРЯМО В ЭТОМ ПРОЦЕССЕ: новый процесс при завершении сеанса не стартует
        (журнал: код 3221226091 = 0xC000026B). Тот же путь страхует задача планировщика (--off, стартует до завершения сеанса)."""
        if not self.s["power_off_on_shutdown"]:
            self.mon._event("завершение Windows: выключение наушников отключено в настройках"); return
        self.ka.stop()
        self.mon._event("завершение Windows: выключаю наушники (в этом процессе)")
        from .cli import off_locked
        res = off_locked(4.0, "shutdown")
        self.mon._event(f"завершение Windows: результат {res}")

    def on_suspend(self):
        if self.s["power_off_on_sleep"]:
            try: power.power_off(budget=3.0)
            except Exception as e: power.log(f"suspend: {e!r}")

    def quit(self):
        self.mon.stop(); self.watch.stop(); self.ka.stop(); self.tray.hide(); self.qa.quit()

    def run(self): return self.qa.exec()


def cli_off():
    from .cli import off
    return off()


def main():
    if "--off" in sys.argv:
        return cli_off()
    if "--install-shutdown-task" in sys.argv or "--remove-shutdown-task" in sys.argv:
        from . import shutdowntask
        return shutdowntask.install() if "--install-shutdown-task" in sys.argv else shutdowntask.remove()
    sock = QLocalSocket(); sock.connectToServer("G435ProSingle")
    if sock.waitForConnected(200): return 0
    app = App(); srv = QLocalServer(); QLocalServer.removeServer("G435ProSingle"); srv.listen("G435ProSingle")
    srv.newConnection.connect(app.win.toggle_at_tray)
    return app.run()
