"""Фоновый опрос заряда: одна поточная петля, минимум ресурсов."""
import os
import subprocess
import threading
import time
from dataclasses import dataclass, field

from PySide6.QtCore import QObject, Signal

from . import transport as T
from .battery import BatteryEstimator
from .bluetooth import read_bluetooth_percent
from .busy import other_audio_playing
from .protocol import mv_to_percent
from .settings import DIR


@dataclass
class State:
    percent: int | None = None
    mv: int | None = None
    connection: str = "—"          # LIGHTSPEED / Bluetooth / —
    status: str = "Данные ещё не получены"
    dongle: str = ""
    updated: float | None = None
    ok: bool = False
    error: str = ""
    charging: bool = False


class Monitor(QObject):
    changed = Signal(object)
    woke = Signal()               # старт Windows / выход из сна
    startup_off = Signal()        # наушники так и не появились на связи через 25 с после старта/сна
    postponed = Signal()          # ручное «Обновить» отложено: играет звук, опрос донгла оборвал бы его

    def __init__(self, settings):
        super().__init__()
        self.s, self.state = settings, State()
        self._ev = threading.Event()
        self._manual = False
        self._wake = False
        self._startup_check = True        # проверка «наушники выключены?» при старте и после сна
        self._retry, self._off_since = 0, None
        self._prev_ok = None
        self._stopped = threading.Event()
        self.est = BatteryEstimator(mv_to_percent)
        self._thread = threading.Thread(target=self._loop, daemon=True)
        self._thread.start()

    def stop(self):
        self._stopped.set()
        self._ev.set()

    def refresh(self):
        """Явное «Обновить сейчас» (кнопка/трей): если играет звук, опрос будет отложен с уведомлением."""
        self._manual = True
        self._ev.set()

    def _nudge(self):
        """Автоматическое пробуждение петли (сон/устройства) — без приоритета над защитой звука."""
        self._ev.set()

    def after_resume(self):
        self._startup_check = True
        self._retry, self._off_since = 0, None
        self._nudge()

    def _event(self, line):
        try:
            os.makedirs(DIR, exist_ok=True)
            with open(os.path.join(DIR, "events.log"), "a", encoding="utf-8") as f:
                f.write(time.strftime("%Y-%m-%d %H:%M:%S ") + line + "\n")
        except OSError:
            pass

    def _run_off_cmd(self):
        cmd = (self.s["off_cmd"] or "").strip()
        if cmd:
            try:
                subprocess.Popen(cmd, shell=True, creationflags=0x08000000)
                self._event(f"запущена команда для выключенных наушников: {cmd}")
            except OSError as e:
                self._event(f"команда не запустилась: {e!r}")

    def try_wake(self):
        threading.Thread(target=self._wake_attempt, daemon=True).start()

    def _log(self, line):
        try:
            os.makedirs(DIR, exist_ok=True)
            with open(os.path.join(DIR, "wake.log"), "a", encoding="utf-8") as f:
                f.write(time.strftime("%Y-%m-%d %H:%M:%S ") + line + "\n")
        except OSError:
            pass

    def _wake_attempt(self):
        """Эксперимент: просим донгл заново установить связь и смотрим, ответят ли наушники."""
        try:
            dongle = T.send_reconnect()
        except Exception as e:
            self._log(f"reconnect не отправлен: {e!r}"); return
        for wait in (3, 4, 6):
            time.sleep(wait)
            try:
                r = T.read_battery()
                self._log(f"[{dongle}] наушники ответили после reconnect: {r.mv} мВ — ПРОБУЖДЕНИЕ СРАБОТАЛО (или они уже были включены)")
                self.refresh(); return
            except T.HeadsetOff:
                continue
            except Exception as e:
                self._log(f"[{dongle}] чтение после reconnect: {e!r}"); continue
        self._log(f"[{dongle}] reconnect отправлен, наушники не ответили (выключенные наушники не просыпаются)")

    POLL_DEFER_WAIT = 1.0         # как часто проверять окончание звука, пока он играет
    POLL_QUIET_STEP = 0.25        # шаг ожидания тишины
    QUIET_DELAY = 2.0             # сколько секунд тишина должна держаться (пауза между треками не считается)

    def _audio_playing(self):
        return T.dongle_present() and other_audio_playing()

    def _wait_for_silence(self):
        """Ждёт, пока в других программах перестанет играть звук.

        Опрос 0ACB переводит USB-мост в bootloader и обрывает звук ~0.6–1 с. Поэтому
        автоматический опрос (и ретраи после сбоя) ждёт настоящей паузы, а не «30 минут»."""
        quiet_since = None
        while not self._stopped.is_set():
            if self._audio_playing():
                quiet_since = None
                if self._ev.wait(self.POLL_DEFER_WAIT):
                    self._ev.clear()
                    manual, self._manual = self._manual, False
                    if manual:
                        self.postponed.emit()
            else:
                if quiet_since is None:
                    quiet_since = time.time()
                left = self.QUIET_DELAY - (time.time() - quiet_since)
                if left <= 0:
                    return
                if self._ev.wait(min(self.POLL_QUIET_STEP, left)):
                    self._ev.clear()
                    self._manual = False

    def _loop(self):
        last_wall = time.time()
        first = True
        while not self._stopped.is_set():
            now = time.time()
            if now - last_wall > 120 + self.s["interval_min"] * 60 and not first:
                self.woke.emit()               # часы «прыгнули» — был сон
            last_wall = now
            manual, self._manual = self._manual, False
            # Защита звука: не опрашивать донгл, пока в другой программе идёт воспроизведение.
            # Это касается и первого опроса, и повторов после сбоя, и ручной кнопки (её перенос показываем).
            if self._audio_playing():
                if manual:
                    self.postponed.emit()
                self._wait_for_silence()
            if self._stopped.is_set():
                return
            self._poll()
            off = self.state.connection == "LIGHTSPEED" and self.state.status.startswith("Наушники выключены")
            self._startup_step(off, time.time())
            if self.state.ok != self._prev_ok and self.state.connection == "LIGHTSPEED":
                self._event("наушники на связи" if self.state.ok else "наушники НЕ на связи")
            self._prev_ok = self.state.ok if self.state.connection == "LIGHTSPEED" else self._prev_ok
            if self.s["wake_experiment"] and (first or manual) and self.state.status.startswith("Наушники выключены"):
                self._wake_attempt(); self._poll()
            first = False
            iv = self.s["interval_min"] * 60
            if self.state.ok:
                self._retry, wait = 0, iv
            else:                                  # наушники не на связи: частые лёгкие повторы (звука нет — прерывать нечего)
                wait = self.retry_delay(self._retry); self._retry += 1
            self._sleep_watch(wait)
            self._ev.clear()

    SLICE = 1.0

    @staticmethod
    def retry_delay(n):
        """Пауза до следующей попытки, пока наушники не на связи: первые ~2 минуты — каждые 3 с, затем реже."""
        if n < 40:
            return 3
        return (6, 10, 15, 20, 30, 45, 60)[min(n - 40, 6)]

    def _sleep_watch(self, wait):
        """Ждёт `wait` секунд, но просыпается сразу: по кнопке «Обновить», по сигналу смены устройств или когда появился донгл."""
        end, present, next_check = time.time() + wait, T.dongle_present(), 0.0
        while True:
            left = end - time.time()
            if left <= 0:
                return
            if self._ev.wait(min(self.SLICE, left)):
                return
            if present:
                continue                                    # донгл на месте — незачем перечислять HID каждую секунду
            now = time.time()
            if now >= next_check:
                next_check = now + max(0.05, self.SLICE * 3)
                if T.dongle_present():                      # донгл только что появился (загрузка Windows, переподключение)
                    return

    def devices_changed(self):
        """Из окна-наблюдателя (WM_DEVICECHANGE): если наушников нет на связи — проверить сразу. На связи — не трогаем (опрос 0ACB прерывает звук)."""
        if not self.state.ok:
            self._nudge()

    def _startup_step(self, off, now):
        """Проверка «выключены ли наушники» после старта/сна с задержкой: связь после загрузки поднимается не сразу."""
        if not self._startup_check:
            return
        if self.state.ok:
            self._startup_check, self._off_since = False, None
        elif off or self.state.connection == "LIGHTSPEED":
            self._off_since = self._off_since or now
            if now - self._off_since >= 25:
                self._startup_check = False
                self.startup_off.emit()
                if off:
                    self._run_off_cmd()

    _bt_last = (0.0, None)

    def _bt_throttled(self):
        ts, val = self._bt_last
        if time.time() - ts < 60:
            return val
        val = read_bluetooth_percent()
        self._bt_last = (time.time(), val)
        return val

    def _poll(self):
        st = State(updated=time.time(), percent=self.state.percent, mv=self.state.mv,
                   connection=self.state.connection)
        try:
            r = T.read_battery()
            pct, charging = self.est.update(r.mv)
            st.percent, st.mv, st.charging, st.dongle, st.connection = pct, r.mv, charging, r.dongle, "LIGHTSPEED"
            st.ok, st.status = True, "Подключены"
        except T.HeadsetOff:
            st.ok, st.percent, st.mv = False, None, None
            st.connection, st.status = "LIGHTSPEED", "Наушники выключены или вне зоны"
        except T.NoReply:
            st.ok, st.percent, st.mv = False, None, None
            st.connection, st.status = "LIGHTSPEED", "Нет ответа от наушников"
        except T.NoDongle:
            bt = self._bt_throttled()
            if bt is not None:
                st.percent, st.mv, st.connection, st.ok, st.status = bt, None, "Bluetooth", True, "Подключены"
            else:
                st.ok, st.percent, st.mv, st.connection = False, None, None, "—"
                st.status = "Донгл не найден, Bluetooth не отдаёт заряд"
        except Exception as e:                  # HID недоступен и т.п.
            st.ok, st.percent, st.mv, st.status, st.error = False, None, None, "Ошибка доступа к устройству", str(e)
        self.state = st
        self.changed.emit(st)
