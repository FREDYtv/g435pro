"""Проверка логики power_off на имитации донглов (без железа). Имитация повторяет формат обмена из deddroid/DsGrilo."""
import struct
import time

import pytest

from g435 import power, protocol as P, transport as T


@pytest.fixture(autouse=True)
def _block_real_dongle_polls(monkeypatch, tmp_path):
    """Фоновый Monitor в тестах не должен трогать настоящий донгл/звук, журналы и задачу планировщика.
    После каждого теста все созданные Monitor останавливаются, чтобы их потоки не мешали следующим тестам."""
    from g435 import monitor, shutdowntask
    monkeypatch.setattr(monitor, "other_audio_playing", lambda: True)
    monkeypatch.setattr(monitor, "DIR", str(tmp_path))
    monkeypatch.setattr(shutdowntask, "install", lambda: 0)
    monkeypatch.setattr(shutdowntask, "remove", lambda: 0)
    created = []
    orig_init = monitor.Monitor.__init__

    def track_init(self, *a, **k):
        orig_init(self, *a, **k)
        created.append(self)

    monkeypatch.setattr(monitor.Monitor, "__init__", track_init)
    yield
    for mon in created:
        mon.stop()
    for mon in created:
        t = getattr(mon, "_thread", None)
        if t is not None:
            t.join(timeout=2)


class FakeHeadset:
    def __init__(self, on=True, mode=0, obeys_mmi=True):
        self.on, self.mode, self.obeys_mmi, self.sent = on, mode, obeys_mmi, []

    def handle(self, cat, payload):
        """-> (cmd_id_для_ответа, значение) либо None."""
        self.sent.append((cat, bytes(payload)))
        if cat == P.CAT_WIRELESS:
            c = payload[0]
            if c == P.REMOTE_GET_CONNECT or c == P.REMOTE_GET_CONNECT_EX:
                return c, (1 if self.on else 0) if c == P.REMOTE_GET_CONNECT else (0x08 if self.on else 0)
            if c == P.REMOTE_GET_MODE:
                return c, self.mode
            if c == P.REMOTE_SET_MODE:
                self.mode = payload[1]
        if cat == P.CAT_MMI and payload[:2] == bytes([8, 0]) and payload[2] == P.MMI_POWER_OFF_PRESS:
            if self.mode == 1 and self.obeys_mmi:
                self.on = False
        return None


class FakeAcb:
    def __init__(self, hs):
        self.hs, self.acks, self.feat = hs, [], []

    def write(self, data):
        assert data[0] == 6 and len(data) == 515
        op = (data[1], data[2])
        if op == (4, 3):
            n = data[3] | data[4] << 8
            c = bytes(data[5:5 + n])
            assert c[:2] == b"PA".replace(b"PA", bytes([0x50, 0x41]))
            r = self.hs.handle(c[2], c[5:5 + max(c[4], 1) + (1 if c[2] == P.CAT_OTA else 0)] if c[2] != P.CAT_MMI else c[5:8])
            if r:
                self.feat.append(bytes([6, 2, 0, r[0], r[1]]) + bytes(59))
        self.acks.append([6, 0x5A])
        return len(data)

    def read(self, n, timeout=0):
        return self.acks.pop(0) if self.acks else []

    def get_feature_report(self, rid, n):
        return list(self.feat.pop(0)) if self.feat else [6, 0xFF] + [0] * 62

    def close(self):
        pass


class FakeAdf:
    def __init__(self, hs):
        self.hs, self.inq = hs, []

    def write(self, data):
        f = bytes(data[1:])
        assert len(f) == 64
        if f[0] == 0x80:
            ln = f[1]
            c = f[4:4 + ln]
            assert c[:2] == bytes([0x50, 0x41])
            cat, plen = c[2], c[4]
            payload = c[5:5 + (3 if cat == P.CAT_MMI else max(plen, 1))]
            r = self.hs.handle(cat, payload)
            if r:
                body = bytes([r[0], r[1]])
                fr = b"PI" + bytes([1, 1]) + struct.pack("<IH", 0, len(body)) + body
                self.inq.append(bytes([len(fr)]) + fr + bytes(63 - len(fr)))
        return len(data)

    def read(self, n, timeout=0):
        if self.inq:
            return list(self.inq.pop(0))
        time.sleep(min(timeout, 5) / 1000)
        return []

    def close(self):
        pass


@pytest.fixture
def setup(monkeypatch, tmp_path):
    monkeypatch.setattr(power, "LOG", str(tmp_path / "lab.log"))
    monkeypatch.setattr(power.time, "sleep", lambda s: None)            # ускоряем ожидания в тесте

    def install(kind, hs):
        dev = FakeAcb(hs) if kind == "0ACB" else FakeAdf(hs)

        def fake_open(pid, usage):
            return dev if (pid == P.PID_ACB) == (kind == "0ACB") else None
        monkeypatch.setattr(T, "_open", fake_open)
        return dev
    return install


@pytest.mark.parametrize("kind", ["0ACB", "0ADF"])
def test_power_off_sets_remote_and_sends_mmi(setup, kind):
    hs = FakeHeadset(on=True, mode=0)
    setup(kind, hs)
    k, res = power.power_off(budget=2)
    assert (k, res) == (kind, "powered_off")
    assert (P.CAT_WIRELESS, bytes([P.REMOTE_SET_MODE, 1])) in hs.sent            # remote включён ДО MMI
    assert hs.sent.index((P.CAT_WIRELESS, bytes([P.REMOTE_SET_MODE, 1]))) < \
        hs.sent.index((P.CAT_MMI, bytes([8, 0, P.MMI_POWER_OFF_PRESS])))
    assert not hs.on


@pytest.mark.parametrize("kind", ["0ACB", "0ADF"])
def test_already_off_sends_nothing_dangerous(setup, kind):
    hs = FakeHeadset(on=False)
    setup(kind, hs)
    assert power.power_off(budget=1) == (kind, "already_off")
    assert all(c != P.CAT_MMI for c, _ in hs.sent)


@pytest.mark.parametrize("kind", ["0ACB", "0ADF"])
def test_unconfirmed_when_headset_ignores(setup, kind):
    hs = FakeHeadset(on=True, mode=1, obeys_mmi=False)
    setup(kind, hs)
    assert power.power_off(budget=0.01) == (kind, "sent")


def test_lab_status_and_log(setup, tmp_path):
    setup("0ACB", FakeHeadset(on=True, mode=1))
    assert "да" in power.lab_run("status")
    assert "TX 50 41 0e" in open(power.LOG, encoding="utf-8").read()


def test_no_dongle(monkeypatch):
    monkeypatch.setattr(T, "_open", lambda *a: None)
    with pytest.raises(T.NoDongle):
        power.power_off()
    assert power.lab_run("status") == "донгл не найден"


def test_dongle_action_whitelist():
    for bad in (0, 1, 2, 6, 7, 0xFF):
        with pytest.raises(ValueError):
            P.dongle_action(1, bad)
    assert P.dongle_action(3, P.USB_ACT_POWER_OFF) == bytes.fromhex("50 41 11 03 02 12 05")
    assert P.mmi_command(7, P.MMI_POWER_OFF_PRESS) == bytes.fromhex("50 41 07 07 03 08 00 02")


def test_create_connect_matches_official_layout():
    assert P.create_connect_command(0, 1, 8) == bytes.fromhex("50 41 0e 00 03 e5 01 08")
    with pytest.raises(ValueError):
        P.create_connect_command(0, 0, 8)                     # режим с MAC запрещён


@pytest.mark.parametrize("kind", ["0ACB", "0ADF"])
def test_lab_status_reports_e6(setup, kind):
    setup(kind, FakeHeadset(on=True, mode=1))
    assert "0x08" in power.lab_run("status")


@pytest.mark.parametrize("kind", ["0ACB", "0ADF"])
def test_lab_reconnect_when_headset_off_does_not_send_connect(setup, kind):
    hs = FakeHeadset(on=False)
    setup(kind, hs)
    out = power.lab_run("reconnect")
    assert "статус 0" in out
    assert all(not (c == P.CAT_WIRELESS and p[0] == P.CREATE_CONNECT_EX) for c, p in hs.sent)


def test_cli_off_runs_power_off_and_logs(monkeypatch, tmp_path):
    import sys, types
    sys.modules.setdefault("sounddevice", types.ModuleType("sounddevice"))
    from g435 import app
    monkeypatch.setattr(power, "LOG", str(tmp_path / "lab.log"))
    monkeypatch.setattr(power, "power_off", lambda budget=6.0, fast=False: ("0ACB", "powered_off"))
    assert app.cli_off() == 0
    log = open(power.LOG, encoding="utf-8").read()
    assert "CLI --off: старт" in log and "powered_off" in log


def test_app_constructs_and_filter_swallows_session_messages(monkeypatch, tmp_path):
    """Реально создаём App (офскрин), чтобы ловить ошибки вроде несуществующих методов Qt."""
    import ctypes, os, sys, types
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    sys.modules.setdefault("sounddevice", types.ModuleType("sounddevice"))
    sys.modules.setdefault("winreg", types.ModuleType("winreg"))
    from ctypes import wintypes
    from g435 import app, settings, keepalive
    monkeypatch.setattr(keepalive.KeepAlive, "_loop", lambda self, stop: stop.wait())    # тесты не открывают реальный звук
    monkeypatch.setattr(settings, "DIR", str(tmp_path)); monkeypatch.setattr(settings, "FILE", str(tmp_path / "s.json"))
    a = app.App()
    f = a._session_filter
    m = wintypes.MSG(); m.message = 0x0011
    assert f.nativeEventFilter(b"windows_generic_MSG", ctypes.addressof(m)) == (True, 1)
    m.message = 0x0016
    assert f.nativeEventFilter(b"windows_generic_MSG", ctypes.addressof(m)) == (True, 0)
    m.message = 0x0100
    assert f.nativeEventFilter(b"windows_generic_MSG", ctypes.addressof(m)) == (False, 0)
    a.quit()


@pytest.mark.parametrize("kind", ["0ACB", "0ADF"])
def test_fast_power_off(setup, kind):
    hs = FakeHeadset(on=True, mode=0)
    setup(kind, hs)
    assert power.power_off(budget=2, fast=True) == (kind, "powered_off")
    assert not hs.on


def test_cli_off_skips_when_recent(monkeypatch, tmp_path):
    from g435 import cli
    monkeypatch.setattr(power, "LOG", str(tmp_path / "lab.log")); monkeypatch.setattr(power, "DIR", str(tmp_path))
    calls = []
    monkeypatch.setattr(power, "power_off", lambda budget=6.0, fast=False: calls.append(1) or ("0ACB", "powered_off"))
    assert cli.off() == 0 and cli.off() == 0
    assert len(calls) == 1


@pytest.mark.parametrize("kind", ["0ACB", "0ADF"])
def test_fast_shutdown_starts_with_link_check_and_powers_off(setup, kind):
    hs = FakeHeadset(on=True, mode=1)
    setup(kind, hs)
    kind_, res = power.power_off(budget=4.0, fast=True)
    assert res == "powered_off" and not hs.on
    wireless = [p for c, p in hs.sent if c == P.CAT_WIRELESS]
    assert wireless[0][0] in (P.REMOTE_GET_CONNECT, P.REMOTE_GET_CONNECT_EX)      # проверка связи — первой (сеанс 0ADF начинает INIT)
    assert [c for c, _ in hs.sent].index(P.CAT_MMI) > 0


def test_fast_shutdown_when_already_off_sends_nothing_harmful(setup):
    hs = FakeHeadset(on=False)
    setup("0ACB", hs)
    assert power.power_off(budget=4.0, fast=True)[1] == "already_off"
    assert all(c != P.CAT_MMI for c, _ in hs.sent)


def test_startup_notification_is_debounced():
    from g435.monitor import Monitor, State
    from g435.settings import Settings
    mon = Monitor(Settings())
    fired = []
    mon.startup_off.connect(lambda: fired.append(1))
    mon._run_off_cmd = lambda: None
    mon._startup_check = True; mon._off_since = None
    mon.state = State(ok=False, connection="LIGHTSPEED", status="Наушники выключены или вне зоны")
    mon._startup_step(True, 100.0); mon._startup_step(True, 110.0)
    assert fired == [] and mon._startup_check
    mon.state = State(ok=True, connection="LIGHTSPEED", status="Подключены")      # связь поднялась — тревоги нет
    mon._startup_step(False, 120.0)
    assert fired == [] and not mon._startup_check
    mon._startup_check = True; mon._off_since = None
    mon.state = State(ok=False, connection="LIGHTSPEED", status="Наушники выключены или вне зоны")
    mon._startup_step(True, 200.0); mon._startup_step(True, 226.0)
    assert fired == [1]


def test_session_end_powers_off_in_process_without_subprocess(monkeypatch, tmp_path):
    """Регресс: при завершении Windows новый процесс не стартует (0xC000026B) — выключаем у себя, без subprocess."""
    import os, subprocess, sys, types
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    sys.modules.setdefault("sounddevice", types.ModuleType("sounddevice"))
    sys.modules.setdefault("winreg", types.ModuleType("winreg"))
    from g435 import app, cli, settings, keepalive
    monkeypatch.setattr(keepalive.KeepAlive, "_loop", lambda self, stop: stop.wait())
    monkeypatch.setattr(settings, "DIR", str(tmp_path)); monkeypatch.setattr(settings, "FILE", str(tmp_path / "s.json"))
    monkeypatch.setattr(subprocess, "Popen", lambda *a, **k: (_ for _ in ()).throw(AssertionError("subprocess запрещён")))
    calls = []
    monkeypatch.setattr(cli, "off_locked", lambda budget=4.0, who="--off": calls.append(who) or "powered_off")
    a = app.App()
    a.s["power_off_on_shutdown"] = True
    a.on_session_end()
    assert calls == ["shutdown"]
    a.s["power_off_on_shutdown"] = False
    a.on_session_end()
    assert calls == ["shutdown"]
    a.quit()


def test_off_locked_runs_once_within_25_seconds(setup, monkeypatch, tmp_path):
    from g435 import cli
    hs = FakeHeadset(on=True, mode=1)
    setup("0ACB", hs)
    monkeypatch.setattr(power, "DIR", str(tmp_path))
    assert cli.off_locked(4.0, "t1") == "powered_off"
    hs.on = True
    assert cli.off_locked(4.0, "t2") == "skipped" and hs.on        # дубль из другого пути не выключает повторно


# ---------- перезагрузка не должна выключать наушники ----------
def _xml(param5, age_s=2.0):
    from datetime import datetime, timedelta, timezone
    ts = (datetime.now(timezone.utc) - timedelta(seconds=age_s)).strftime("%Y-%m-%dT%H:%M:%S.123456700Z")
    return ('<Event xmlns="http://schemas.microsoft.com/win/2004/08/events/event"><System><Provider Name="User32"/>'
            f'<EventID Qualifiers="32768">1074</EventID><TimeCreated SystemTime="{ts}"/></System><EventData>'
            f'<Data Name="param1">C:\\Windows\\explorer.exe</Data><Data Name="param5">{param5}</Data></EventData></Event>')


@pytest.mark.parametrize("p5,kind", [("power off", "poweroff"), ("restart", "restart"), ("перезагрузка", "restart"),
                                     ("выключение питания", "poweroff"), ("Neustart", "restart")])
def test_classify_shutdown_type(p5, kind):
    from g435 import shutdowntype
    assert shutdowntype.classify(_xml(p5))[0] == kind


def test_classify_ignores_old_or_broken_events():
    from g435 import shutdowntype
    assert shutdowntype.classify(_xml("restart", age_s=300))[0] == "unknown"
    assert shutdowntype.classify("<не xml")[0] == "unknown"


def test_shutdown_kind_waits_for_fresh_event():
    from g435 import shutdowntype
    answers = iter([None, None, _xml("restart")])
    kind, _ = shutdowntype.shutdown_kind(wait=3.0, reader=lambda: next(answers), sleep=lambda s: None)
    assert kind == "restart"


def test_restart_does_not_power_off(setup, monkeypatch, tmp_path):
    from g435 import cli, shutdowntype
    hs = FakeHeadset(on=True, mode=1)
    setup("0ACB", hs)
    monkeypatch.setattr(power, "DIR", str(tmp_path))
    monkeypatch.setattr(shutdowntype, "shutdown_kind", lambda wait=1.5: ("restart", "restart"))
    assert cli.off_locked(4.0, "shutdown") == "skipped_restart"
    assert hs.on and all(c != P.CAT_MMI for c, _ in hs.sent)
    monkeypatch.setattr(shutdowntype, "shutdown_kind", lambda wait=1.5: ("poweroff", "power off"))
    assert cli.off_locked(4.0, "shutdown") == "powered_off" and not hs.on


# ---------- автораспознавание наушников при старте ----------
def test_retry_delay_is_dense_at_start_then_backs_off():
    from g435.monitor import Monitor
    assert [Monitor.retry_delay(n) for n in (0, 1, 39)] == [3, 3, 3]
    assert Monitor.retry_delay(40) == 6 and Monitor.retry_delay(500) == 60


def test_sleep_watch_wakes_when_dongle_appears(monkeypatch):
    import time
    from g435 import transport as T
    from g435.monitor import Monitor
    from g435.settings import Settings
    mon = Monitor(Settings()); mon.SLICE = 0.01
    seq = iter([False, False, False, True] + [True] * 50)
    monkeypatch.setattr(T, "dongle_present", lambda: next(seq))
    t0 = time.time(); mon._sleep_watch(10); assert time.time() - t0 < 2


def test_sleep_watch_wakes_on_manual_refresh():
    import time
    from g435.monitor import Monitor
    from g435.settings import Settings
    mon = Monitor(Settings()); mon.SLICE = 0.01
    mon.refresh(); t0 = time.time(); mon._sleep_watch(10); assert time.time() - t0 < 1


def test_devices_changed_refreshes_only_when_headset_not_connected():
    from g435.monitor import Monitor, State
    from g435.settings import Settings
    mon = Monitor(Settings()); calls = []
    mon._nudge = lambda: calls.append(1)
    mon.state = State(ok=True); mon.devices_changed(); assert calls == []
    mon.state = State(ok=False); mon.devices_changed(); assert calls == [1]


def test_embedded_icon_font_loads_and_draws():
    import os
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    from PySide6.QtWidgets import QApplication
    app = QApplication.instance() or QApplication([])
    from g435 import icons
    assert icons.load() and icons.glyph("gear") and icons.glyph("flask")
    pm = icons.pixmap("gear", "#ffffff", 18)
    img = pm.toImage()
    assert any(img.pixelColor(x, y).alpha() > 0 for x in range(img.width()) for y in range(img.height()))


def test_boot_scenario_headset_links_up_later_without_manual_refresh(monkeypatch):
    """Windows загрузилась, программа стартовала раньше радиосвязи: сначала «выключены», потом связь появляется сама."""
    import time
    from g435 import transport as T
    from g435 import monitor as M
    from g435.monitor import Monitor
    from g435.settings import Settings
    n = {"i": 0}
    def fake_read():
        n["i"] += 1
        if n["i"] <= 3:
            raise T.HeadsetOff()
        return T.Reading(3900, 70, "0ACB")
    monkeypatch.setattr(M, "other_audio_playing", lambda: False)
    monkeypatch.setattr(T, "read_battery", fake_read)
    monkeypatch.setattr(T, "dongle_present", lambda: True)
    monkeypatch.setattr(Monitor, "retry_delay", staticmethod(lambda k: 0.05))
    monkeypatch.setattr(Monitor, "SLICE", 0.02)
    mon = Monitor(Settings())
    fired = []
    mon.startup_off.connect(lambda: fired.append(1))
    end = time.time() + 8
    while time.time() < end and not mon.state.ok:
        time.sleep(0.05)
    assert mon.state.ok and mon.state.percent == 70 and n["i"] >= 4      # >=: потоки Monitor из других тестов тоже зовут подменённую функцию
    assert fired == []                                     # ложного «включите наушники» не было


# ---------- современный интерфейс ----------
def _app_window(monkeypatch, tmp_path):
    import os, sys, types
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    sys.modules.setdefault("sounddevice", types.ModuleType("sounddevice"))
    sys.modules.setdefault("winreg", types.ModuleType("winreg"))
    from g435 import app, settings, keepalive
    monkeypatch.setattr(keepalive.KeepAlive, "_loop", lambda self, stop: stop.wait())    # не трогаем реальный звук в тестах
    monkeypatch.setattr(settings, "DIR", str(tmp_path)); monkeypatch.setattr(settings, "FILE", str(tmp_path / "s.json"))
    return app, app.App()


def test_no_dropdowns_anywhere_and_wheel_does_not_change_pills(monkeypatch, tmp_path):
    from PySide6.QtCore import QPoint, QPointF, Qt
    from PySide6.QtGui import QWheelEvent
    from PySide6.QtWidgets import QComboBox
    from g435.ui import Segmented
    app, a = _app_window(monkeypatch, tmp_path)
    a.win.show()
    assert a.win.findChildren(QComboBox) == []                          # старых списков с треугольниками нет
    pills = a.win.findChildren(Segmented)
    assert len(pills) >= 8
    sg = pills[0]; before = sg.value()
    ev = QWheelEvent(QPointF(5, 5), QPointF(5, 5), QPoint(0, 0), QPoint(0, -120), Qt.NoButton, Qt.NoModifier, Qt.NoScrollPhase, False)
    sg.wheelEvent(ev)
    assert sg.value() == before and not ev.isAccepted()                  # событие уходит странице
    a.quit()


def test_segmented_click_saves_setting_and_updates_tray(monkeypatch, tmp_path):
    from PySide6.QtCore import QPointF, Qt
    from PySide6.QtGui import QMouseEvent
    from g435.ui import Segmented
    app, a = _app_window(monkeypatch, tmp_path)
    style = next(p for p in a.win.findChildren(Segmented) if [v for _, v in p.items] == ["badge", "outline", "ring", "text"])
    r = style._rects()[2]
    pos = QPointF(r.center().x(), r.center().y())
    style.mousePressEvent(QMouseEvent(QMouseEvent.Type.MouseButtonPress, pos, pos, Qt.LeftButton, Qt.LeftButton, Qt.NoModifier))
    assert a.s["tray_style"] == "ring"
    a.quit()


@pytest.mark.parametrize("style", ["badge", "outline", "ring", "text"])
@pytest.mark.parametrize("size", ["small", "medium", "large"])
@pytest.mark.parametrize("colors", ["level", "mono"])
def test_all_tray_icon_variants_draw(style, size, colors):
    import os
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    from PySide6.QtWidgets import QApplication
    QApplication.instance() or QApplication([])
    from g435 import app
    for pct in (None, 0, 9, 72, 100):
        img = app.make_icon(pct, style, size, colors).pixmap(64, 64).toImage()
        assert any(img.pixelColor(x, 32).alpha() > 0 for x in range(64))


# ---------- оценка заряда и разбор 0ADF ----------
def test_adf_read_parses_pi_battery_reply_and_restores_local_mode(monkeypatch):
    from g435 import transport as T, protocol as P

    class Dev:
        def __init__(self):
            self.mode, self.reports, self.sent = 0, [], []

        def write(self, data):
            f = bytes(data[1:])
            self.sent.append(f)
            if f[0] == 0x80:
                c = f[4:4 + f[1]]
                cat, seq, payload = c[2], c[3], c[4:]
                if cat == P.CAT_WIRELESS and payload[0] == P.REMOTE_GET_MODE:
                    body = bytes([P.REMOTE_GET_MODE, self.mode])
                elif cat == P.CAT_WIRELESS and payload[0] == P.REMOTE_SET_MODE:
                    self.mode = payload[1]
                    body = bytes([P.REMOTE_SET_MODE, self.mode])
                elif cat == P.CAT_OTA:
                    body = bytes([0x06, seq | 0x80, 0, 0x2C, 0x10])       # 0x102C = 4140 мВ
                else:
                    body = b""
                fr = b"PI" + bytes([1, seq]) + struct.pack("<IH", 0, len(body)) + body
                self.reports.append(bytes([len(fr)]) + fr + bytes(63 - len(fr)))
            return len(data)

        def read(self, n, timeout=0):
            return list(self.reports.pop(0)) if self.reports else []

        def close(self):
            pass

    dev = Dev()
    monkeypatch.setattr(T, "_open", lambda pid, usage: dev if pid == P.PID_ADF else None)
    r = T._read_battery()
    assert (r.mv, r.dongle) == (4140, "0ADF")
    assert dev.mode == 0                                             # режим local восстановлен
    assert any(f[0] == 0x85 and f[4] == 2 for f in dev.sent)         # энергосбережение вернули


def test_battery_estimator_smoothing_and_charging():
    from g435.battery import BatteryEstimator
    from g435.protocol import mv_to_percent
    est = BatteryEstimator(mv_to_percent)
    assert est.update(3768, 0) == (46, False)
    assert est.update(3789, 15 * 60) == (46, False)                  # шум не поднимает процент при разрядке
    est.reset()
    assert est.update(3700, 0) == (27, False)
    pct, ch = est.update(3760, 15 * 60)
    assert ch and pct > mv_to_percent(3700)
    assert est.update(3758, 30 * 60)[1] is True                      # зарядка продолжается на плато
    assert est.update(3730, 45 * 60)[1] is False                     # заметно пошло вниз — разрядка
    est.reset()
    assert est.update(3700, 0)[0] > 0
    assert est.update(4150, 600 * 60)[0] == 95                       # долгий перерыв снимает запрет роста


def test_battery_estimator_night_discharge_never_rises_and_hits_zero():
    from g435.battery import BatteryEstimator
    from g435.protocol import mv_to_percent
    night = [(0, 3750), (34, 3735), (85, 3720), (140, 3705), (201, 3702), (261, 3699), (292, 3690),
             (322, 3672), (352, 3624), (382, 3555), (413, 3450), (438, 3318)]
    est = BatteryEstimator(mv_to_percent)
    last = 101
    for m, mv in night:
        pct, ch = est.update(mv, m * 60)
        assert pct <= last and not ch
        last = pct
    assert last == 0


# ---------- главная без тумблера, сигнал всегда, уведомления ----------
def test_home_has_no_keepalive_toggle_and_signal_runs_always(monkeypatch, tmp_path):
    app, a = _app_window(monkeypatch, tmp_path)
    assert not hasattr(a.win, "ka_state")
    a.win.show()
    labels = [w.text() for w in a.win.findChildren(type(a.win.sub))]
    assert not any("Не давать наушникам засыпать" in t for t in labels)
    assert a.ka._t is not None and a.ka._t.is_alive()                # сигнал против засыпания запущен всегда
    a.quit()


def test_toast_shows_and_sets_text(monkeypatch, tmp_path):
    app, a = _app_window(monkeypatch, tmp_path)
    a.toast.show_message("G435: низкий заряд", "Осталось 15%", "battery-three-quarters", "#f5b301", a.win.t, 5000)
    assert a.toast.isVisible() and a.toast.title_lbl.text() == "G435: низкий заряд"
    a.toast.hide()
    a.quit()


# ---------- защита звука: не опрашивать донгл во время воспроизведения ----------
def test_busy_uses_active_session_state_and_is_conservative(monkeypatch):
    import os
    import pycaw.pycaw as pw
    from g435 import busy

    class Proc:
        def __init__(self, pid):
            self.pid = pid

    class Sess:
        def __init__(self, pid, state):
            self.Process = Proc(pid) if pid is not None else None
            self.State = state

    monkeypatch.setattr(pw.AudioUtilities, "GetAllSessions", classmethod(lambda cls: [Sess(os.getpid(), 1)]))
    assert busy.other_audio_playing() is False                   # своя же сессия (Fluctuate) не считается
    monkeypatch.setattr(pw.AudioUtilities, "GetAllSessions", classmethod(lambda cls: [Sess(999999, 1)]))
    assert busy.other_audio_playing() is True                    # активная сессия, даже если пик почти нулевой
    monkeypatch.setattr(pw.AudioUtilities, "GetAllSessions", classmethod(lambda cls: [Sess(999999, 2)]))
    assert busy.other_audio_playing() is False                   # сессия неактивна
    monkeypatch.setattr(pw.AudioUtilities, "GetAllSessions", classmethod(lambda cls: (_ for _ in ()).throw(OSError("com"))))
    assert busy.other_audio_playing() is True                    # ошибка проверки: звуком не рискуем


def test_monitor_waits_for_silence_instead_of_polling_during_audio(monkeypatch):
    import time
    from PySide6.QtCore import Qt
    from g435 import monitor as M
    from g435.monitor import Monitor
    from g435.settings import Settings
    audio, calls = {"on": True}, []

    def fake_read():
        calls.append(1)
        return T.Reading(3900, 70, "0ACB")

    monkeypatch.setattr(T, "read_battery", fake_read)
    monkeypatch.setattr(T, "dongle_present", lambda: True)
    monkeypatch.setattr(M, "other_audio_playing", lambda: audio["on"])
    monkeypatch.setattr(Monitor, "QUIET_DELAY", 0.05)
    monkeypatch.setattr(Monitor, "POLL_DEFER_WAIT", 0.02)
    monkeypatch.setattr(Monitor, "POLL_QUIET_STEP", 0.01)
    monkeypatch.setattr(Monitor, "SLICE", 0.02)
    mon = Monitor(Settings())
    postponed = []
    mon.postponed.connect(lambda: postponed.append(1), Qt.DirectConnection)
    time.sleep(0.25)
    assert calls == []                                           # пока играет звук — ни первого опроса, ни опроса по таймеру
    mon.refresh()
    time.sleep(0.1)
    assert calls == [] and postponed                             # ручное «Обновить» отложено и показано уведомление
    audio["on"] = False
    end = time.time() + 3
    while time.time() < end and not mon.state.ok:
        time.sleep(0.02)
    assert calls == [1] and mon.state.ok and mon.state.percent == 70


def test_failed_read_is_not_retried_while_audio_plays(monkeypatch):
    import time
    from g435 import monitor as M
    from g435.monitor import Monitor
    from g435.settings import Settings
    audio, calls = {"on": False}, []

    def fake_read():
        calls.append(1)
        audio["on"] = True                                       # звук пошёл сразу после начала опроса
        raise T.NoReply()

    monkeypatch.setattr(T, "read_battery", fake_read)
    monkeypatch.setattr(T, "dongle_present", lambda: True)
    monkeypatch.setattr(M, "other_audio_playing", lambda: audio["on"])
    monkeypatch.setattr(Monitor, "retry_delay", staticmethod(lambda n: 0.02))
    monkeypatch.setattr(Monitor, "SLICE", 0.02)
    monkeypatch.setattr(Monitor, "POLL_DEFER_WAIT", 0.02)
    Monitor(Settings())
    time.sleep(0.35)
    assert len(calls) == 1                                       # старый код после сбоя долбил донгл каждые 3 с (здесь 0.02 с)


# ---------- иконка приложения и скрытая «Лаборатория» ----------
def test_lab_tab_hidden_by_default_and_toggled_by_setting(monkeypatch, tmp_path):
    app, a = _app_window(monkeypatch, tmp_path)
    labels = lambda: {b.label for b in a.win.nav.buttons()}
    assert a.s["show_lab"] is False
    assert labels() == {"Главная", "Настройки"}
    texts = [w.text() for w in a.win.findChildren(type(a.win.sub))]
    assert any("Показывать вкладку «Лаборатория»" in t for t in texts)
    a.s["show_lab"] = True; a.apply()
    assert labels() == {"Главная", "Лаборатория", "Настройки"}
    a.s["show_lab"] = False; a.apply()
    assert labels() == {"Главная", "Настройки"}
    a.quit()


def test_app_icon_assets_and_packaging_config():
    from pathlib import Path
    root = Path(__file__).resolve().parent.parent
    ico = (root / "assets" / "g435pro.ico").read_bytes()
    assert ico[:4] == b"\x00\x00\x01\x00" and int.from_bytes(ico[4:6], "little") >= 6
    assert "icon='assets/g435pro.ico'" in (root / "G435Pro.spec").read_text(encoding="utf-8")
    assert "SetupIconFile=assets\\g435pro.ico" in (root / "installer.iss").read_text(encoding="utf-8")
