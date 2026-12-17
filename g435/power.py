"""Управление питанием G435 через LIGHTSPEED-донгл (обе ревизии) и «лаборатория» с журналом байтов.

ВЫКЛЮЧЕНИЕ. Официальный Update Tool Logitech (AWToolLIB2.dll, AW_HID_OTA.AW_POWER_OFF) после прошивки сам выключает
наушники: setRemoteMode(true) + MMI-команда POWER_OFF -> кадр 50 41 07 <seq> 03 08 00 02. Именно это и делаем.
Работает, если наушники включены и на связи. На железе G435 автором не проверялось — проверьте кнопкой в «Лаборатории».

ВКЛЮЧЕНИЕ по радио невозможно: выключенные наушники не слушают эфир, а Update Tool Logitech сам просит «Please power
on your headset». Здесь есть только эксперименты (лаборатория), результат которых пишется в lab.log.

Всё, что опасно (OTA/flash/NVDS, DFU/DUT-режимы донгла), сюда не включено и не будет отправлено.
"""
import os
import time

from . import protocol as P
from . import transport as T
from .settings import DIR

LOG = os.path.join(DIR, "lab.log")


def log(line):
    try:
        os.makedirs(DIR, exist_ok=True)
        with open(LOG, "a", encoding="utf-8") as f:
            f.write(time.strftime("%Y-%m-%d %H:%M:%S ") + line + "\n")
    except OSError:
        pass


class Session:
    """Открытый сеанс донгла. 0ACB: мост report 6 («bootloader»); 0ADF: 64-байтные кадры Holtek-моста.
    Использовать только как `with Session() as s`. Держит общий замок T.LOCK."""

    def __init__(self, lock_timeout=8.0):
        self.kind, self.dev, self.seq, self.trace = None, None, 1, []
        self._lock_timeout = lock_timeout
        self._locked = False

    # ---- открытие / закрытие -------------------------------------------------------------------
    def __enter__(self):
        self._locked = T.LOCK.acquire(timeout=self._lock_timeout)      # без замка всё равно работаем (выключение ПК)
        try:
            dev = T._open(P.PID_ACB, P.USAGE_ACB)
            if dev:
                self.kind, self.dev = "0ACB", dev
                T._acb_bridge(dev, (0x01, 0x03))
                for _ in range(16):
                    b = dev.get_feature_report(T._ID, 64)
                    if len(b) < 2 or b[1] == 0xFF:
                        break
                return self
            dev = T._open(P.PID_ADF, P.USAGE_ADF)
            if dev:
                self.kind, self.dev, self.seq = "0ADF", dev, 2
                T._adf_tx(dev, P.adf_frame(0x84, b"\x01"), 0.05)
                T._adf_tx(dev, P.adf_frame(0x85, b"\x01"), 0.05)
                T._adf_tx(dev, P.adf_frame(0x80, T._INIT), 0.45)
                return self
            raise T.NoDongle()
        except BaseException:
            self.__exit__(None, None, None)
            raise

    def __exit__(self, *exc):
        try:
            if self.dev is not None:
                try:
                    if self.kind == "0ACB":
                        T._acb_bridge(self.dev, (0x08, 0x03))               # из «bootloader» выходим всегда
                    else:
                        T._adf_tx(self.dev, P.adf_frame(0x85, b"\x02"), 0.05)
                except Exception:
                    pass
                self.dev.close()
        finally:
            if self._locked:
                T.LOCK.release()
                self._locked = False
        return False

    # ---- обмен -----------------------------------------------------------------------------------
    def cmd(self, category, length, payload, wait=0.5):
        """Отправляет PA-команду, ~wait секунд собирает ответы. Возвращает список сырых блоков."""
        seq, self.seq = self.seq, self.seq % 127 + 1
        c = P.pa_command(category, seq, length, payload)
        self.trace.append("TX " + c.hex(" "))
        out = []
        if self.kind == "0ACB":
            T._acb_bridge(self.dev, (0x04, 0x03), len(c).to_bytes(2, "little") + c)
            end = time.time() + wait
            while time.time() < end:
                b = self.dev.get_feature_report(T._ID, 64)
                if len(b) > 1 and b[1] != 0xFF:
                    out.append(bytes(b))
                else:
                    time.sleep(0.03)
        else:
            out = T._adf_tx(self.dev, P.adf_frame(0x80, c), wait)
        self.trace += ["RX " + o.hex(" ") for o in out]
        return out

    def _payloads(self, chunks):
        if self.kind == "0ACB":
            return list(chunks)
        return [p for c in chunks for p in P.parse_pi_payloads(c)]

    # ---- операции --------------------------------------------------------------------------------
    def link(self):
        """True — наушники на связи, False — нет, None — ответ не разобран."""
        if self.kind == "0ACB":
            v = P.parse_link_value(self._payloads(self.cmd(P.CAT_WIRELESS, 1, [P.REMOTE_GET_CONNECT], 0.4)), P.REMOTE_GET_CONNECT)
            return None if v is None else v != 0
        chunks = self.cmd(P.CAT_WIRELESS, 1, [P.REMOTE_GET_CONNECT_EX], 0.35)
        pl = self._payloads(chunks)
        v = P.parse_link_value(pl, P.REMOTE_GET_CONNECT_EX)
        if v is not None:
            return bool(v & 0x08)
        for p in pl:                                                   # пассивное событие статуса: 04 <1=на связи>
            if len(p) >= 2 and p[0] == 0x04:
                return p[1] == 1
        return None

    def connect_status(self):
        """E6 (TX_DG_GET_CONNECT_STATUS_EX): байт статуса донгла, бит 0x08 = наушники на связи. None — не разобран."""
        return P.parse_link_value(self._payloads(self.cmd(P.CAT_WIRELESS, 1, [P.REMOTE_GET_CONNECT_EX], 0.35)),
                                  P.REMOTE_GET_CONNECT_EX)

    def link_up_official(self):
        """Порядок из официального DeviceObj.send_REMOTE_SET_MODE. -> (статус_до, статус_после, действие)."""
        st = self.connect_status()
        if st is None:
            return None, None, "статус E6 не разобран"
        if st & 0x08:
            return st, st, "уже на связи"
        if st == 0:
            return st, st, "статус 0: донгл не видит наушники (официальная утилита здесь сдаётся)"
        self.cmd(P.CAT_WIRELESS, 3, [P.CREATE_CONNECT_EX, P.CONNECT_MODE_CURRENT, P.CONNECT_PROFILE_LINK], 0.4)
        after = st
        for _ in range(5):
            time.sleep(0.1)
            after = self.connect_status()
            if after is not None and after & 0x08:
                break
        return st, after, "отправлен CREATE_CONNECT_EX(1, 8)"

    def ensure_remote(self):
        """Режим remote нужен, чтобы команды шли наушникам, а не самому донглу."""
        m = P.parse_link_value(self._payloads(self.cmd(P.CAT_WIRELESS, 1, [P.REMOTE_GET_MODE], 0.4)), P.REMOTE_GET_MODE)
        if m != 1:
            self.cmd(P.CAT_WIRELESS, 2, [P.REMOTE_SET_MODE, 1], 0.4)
        return m

    def power_off(self, budget=6.0, fast=False):
        """-> 'already_off' | 'powered_off' (связь пропала после команды) | 'sent' (команда ушла, подтверждения нет).
        fast=True — для завершения Windows, где счёт на секунды: без предварительных проверок, remote включаем сразу."""
        t_end = time.time() + budget
        if fast:
            # Тот же порядок, что у кнопки в лаборатории (проверен на 0ACB): E3 -> E0 -> MMI -> E3, только с короткими паузами.
            # E3 идёт первым намеренно: донгл 0ACB не любит, когда первой командой сеанса идёт что-то другое.
            if self.link() is False:
                return "already_off"
            m = P.parse_link_value(self._payloads(self.cmd(P.CAT_WIRELESS, 1, [P.REMOTE_GET_MODE], 0.3)), P.REMOTE_GET_MODE)
            if m != 1:
                self.cmd(P.CAT_WIRELESS, 2, [P.REMOTE_SET_MODE, 1], 0.3)
            for _ in range(2):
                self.cmd(P.CAT_MMI, 3, [0x08, 0x00, P.MMI_POWER_OFF_PRESS], 0.5)
                time.sleep(0.3)
                if self.link() is False:
                    return "powered_off"
                if time.time() > t_end:
                    break
            return "sent"
        if self.link() is False:
            return "already_off"
        self.ensure_remote()
        self.cmd(P.CAT_MMI, 3, [0x08, 0x00, P.MMI_POWER_OFF_PRESS], 0.6)
        while time.time() < t_end:
            time.sleep(0.35)
            if self.link() is False:
                return "powered_off"
        return "sent"


def power_off(budget=6.0, fast=False):
    """Выключить наушники. Возвращает (ревизия_донгла, результат). Бросает NoDongle."""
    with Session() as s:
        try:
            res = s.power_off(budget, fast)
        finally:
            log(f"[{s.kind}] power_off{' fast' if fast else ''}: {' | '.join(s.trace)}")
    log(f"[{s.kind}] power_off -> {res}")
    return s.kind, res


# ------------------------------------------------------------------ лаборатория ------------------------------------------------
LAB = {
    "status": "Статус связи (только чтение)",
    "poweroff": "Выключить (MMI, как Update Tool)",
    "poweroff_usb": "Выключить (команда донгла, тест)",
    "service_conn": "Донгл: service-соединение (тест)",
    "reconnect": "Подъём связи как в Update Tool (тест)",
    "poweron_mmi": "Включить: MMI (ждём, что не сработает)",
}


def lab_run(action):
    """Выполняет эксперимент, пишет подробный журнал в lab.log, возвращает короткий итог для окна."""
    try:
        with Session() as s:
            try:
                before = s.link()
                if action == "status":
                    res = f"связь с наушниками: {_yn(before)}; статус E6: {_hx(s.connect_status())}"
                elif action == "poweroff":
                    r = s.power_off(8.0)
                    res = {"already_off": "наушники уже были выключены", "powered_off": "ГОТОВО: связь пропала — наушники выключены",
                           "sent": "команда отправлена, но связь не пропала (не подтверждено)"}[r]
                elif action in ("poweroff_usb", "service_conn"):
                    act = P.USB_ACT_POWER_OFF if action == "poweroff_usb" else P.USB_ACT_CREATE_SERVICE_CONN
                    P.dongle_action(0, act)                       # только проверка белого списка действий
                    s.cmd(P.CAT_DONGLE_AUDIO, 2, [0x12, act], 0.6)
                    time.sleep(1.5)
                    res = f"связь до: {_yn(before)}, после: {_yn(s.link())}"
                elif action == "reconnect":
                    a, b, what = s.link_up_official()
                    res = f"{what}; E6 до: {_hx(a)}, после: {_hx(b)}; связь: {_yn(s.link())}"
                elif action == "poweron_mmi":
                    s.ensure_remote()
                    s.cmd(P.CAT_MMI, 3, [0x08, 0x00, P.MMI_POWER_ON_PRESS], 0.4)
                    s.cmd(P.CAT_MMI, 3, [0x08, 0x00, 0x04], 0.4)
                    res = f"связь до: {_yn(before)}, после: {_yn(s.link())}"
                else:
                    res = "неизвестное действие"
            finally:
                log(f"[{s.kind}] {action}: {' | '.join(s.trace)}")
        log(f"[{s.kind}] {action} -> {res}")
        return f"[{s.kind}] {res}"
    except T.NoDongle:
        return "донгл не найден"
    except Exception as e:                                              # noqa: BLE001
        log(f"{action}: ошибка {e!r}")
        return f"ошибка: {e!r}"


def _hx(v):
    return "нет данных" if v is None else f"0x{v:02x}"


def _yn(v):
    return "да" if v else "нет" if v is False else "не удалось определить"
