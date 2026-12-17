"""HID-транспорт для обеих ревизий LIGHTSPEED-донгла G435 (порт deddroid + DsGrilo)."""
import threading
import time
from dataclasses import dataclass

import hid

from . import protocol as P


# Один владелец донгла за раз: опрос заряда, выключение и лаборатория не должны открывать интерфейс одновременно.
LOCK = threading.RLock()


class NoDongle(Exception): ...
class HeadsetOff(Exception): ...
class NoReply(Exception): ...


@dataclass
class Reading:
    mv: int
    percent: int
    dongle: str          # "0ACB" / "0ADF"


def _open(pid, usage_page):
    cands = [d for d in hid.enumerate(P.VID, pid)]
    if not cands:
        return None
    cands.sort(key=lambda d: d["usage_page"] != usage_page)
    dev = hid.device()
    dev.open_path(cands[0]["path"])
    return dev


def dongle_present():
    return bool(hid.enumerate(P.VID, P.PID_ACB) or hid.enumerate(P.VID, P.PID_ADF))


def read_battery():
    """Читает заряд прямо от наушников. Бросает NoDongle / HeadsetOff / NoReply."""
    with LOCK:
        return _read_battery()


def _read_battery():
    dev = _open(P.PID_ACB, P.USAGE_ACB)
    if dev:
        try:
            return Reading(*_finish(_acb_read(dev)), "0ACB")
        finally:
            dev.close()
    dev = _open(P.PID_ADF, P.USAGE_ADF)
    if dev:
        try:
            return Reading(*_finish(_adf_read(dev)), "0ADF")
        finally:
            dev.close()
    raise NoDongle()


def _finish(mv):
    return mv, P.mv_to_percent(mv)


# ---------------- 0ACB (Realtek-мост, отчёт 6) ----------------
_ID, _OUT_LEN = 6, 515


def _acb_bridge(dev, op, body=b""):
    rep = bytearray(_OUT_LEN)
    rep[0] = _ID
    rep[1:3] = bytes(op)
    rep[3:3 + len(body)] = body
    dev.write(bytes(rep))
    end = time.time() + 0.8
    while time.time() < end:
        r = dev.read(64, 100)
        if len(r) >= 2 and r[0] == _ID:
            return r[1]
    raise NoReply()


def _acb_query(dev, state, cat, length, payload, parse):
    cmd = P.pa_command(cat, state["seq"], length, payload)
    state["seq"] = state["seq"] % 127 + 1
    _acb_bridge(dev, (0x04, 0x03), len(cmd).to_bytes(2, "little") + cmd)
    end = time.time() + 1.5
    while time.time() < end:
        buf = dev.get_feature_report(_ID, 64)
        if len(buf) > 1 and buf[1] != 0xFF:
            v = parse(bytes(buf))
            if v is not None:
                return v
            continue
        time.sleep(0.03)
    return None


def _acb_read(dev):
    _acb_bridge(dev, (0x01, 0x03))                       # вход в "bootloader" моста
    st = {"seq": 1}
    try:
        for _ in range(16):                               # очистка очереди
            b = dev.get_feature_report(_ID, 64)
            if len(b) < 2 or b[1] == 0xFF:
                break
        con = _acb_query(dev, st, P.CAT_WIRELESS, 1, [P.REMOTE_GET_CONNECT],
                         lambda b: P.parse_remote_value(b, P.REMOTE_GET_CONNECT))
        if con == 0:
            raise HeadsetOff()
        get = lambda: _acb_query(dev, st, P.CAT_OTA, 1, P.OTA_GET_BATTERY, P.parse_battery_raw)
        mv = get()
        if P.is_battery_mv(mv):
            return mv
        _acb_query(dev, st, P.CAT_WIRELESS, 2, [P.REMOTE_SET_MODE, 1], lambda b: True)  # remote mode
        mv = get()
        if P.is_battery_mv(mv):
            return mv
        raise NoReply()
    finally:
        try:
            _acb_bridge(dev, (0x08, 0x03))                # обязательно выходим
        except NoReply:
            pass


# ---------------- 0ADF (Holtek-мост, 64-байтные кадры) ----------------
_INIT = bytes([0x50, 0x41, 0x06, 0x01, 0x0D, 0x00, 0x25, 0x34, 0x12, 0x5A, 0x5A, 0x01,
               0, 0, 0, 0xF0, 0, 0, 0])


def _adf_tx(dev, frame, wait):
    dev.write(b"\x00" + frame)
    out, end = [], time.time() + wait
    while time.time() < end:
        r = dev.read(64, max(1, int((end - time.time()) * 1000)))
        if r:
            out.append(bytes(r))
    return out


def _adf_read(dev):
    """Чтение 0ADF по DsGrilo/G435-Battery-app: питание моста -> remote mode -> OTA 0x31 -> вернуть local."""
    seq = [2]

    def pa(cat, ln, payload):
        f = P.adf_frame(0x80, P.pa_command(cat, seq[0], ln, payload))
        seq[0] = seq[0] % 127 + 1
        return f

    def payloads(chunks):
        return [p for c in chunks for p in P.parse_pi_payloads(c)]

    _adf_tx(dev, P.adf_frame(0x85, b"\x01"), 0.15)                  # выключить энергосбережение моста
    mode = P.parse_link_value(payloads(_adf_tx(dev, pa(P.CAT_WIRELESS, 1, [P.REMOTE_GET_MODE]), 0.25)),
                              P.REMOTE_GET_MODE)
    was_remote = mode == 1
    try:
        if not was_remote:
            _adf_tx(dev, pa(P.CAT_WIRELESS, 2, [P.REMOTE_SET_MODE, 1]), 0.15)
        replies = _adf_tx(dev, pa(P.CAT_OTA, 1, P.OTA_GET_BATTERY), 0.35)
        mv = P.parse_battery_pi(payloads(replies))
        if not P.is_battery_mv(mv):
            raise NoReply()
        return mv
    finally:
        if not was_remote:
            _adf_tx(dev, pa(P.CAT_WIRELESS, 2, [P.REMOTE_SET_MODE, 0]), 0.15)
        _adf_tx(dev, P.adf_frame(0x85, b"\x02"), 0.05)


# ---------------- ЭКСПЕРИМЕНТ: попытка переподключения (CREATE_CONNECT_EX, mode=1, без MAC) ----------------
# Только категория Wireless (0x0E), как и уже используемые E0/E1/E3. OTA/flash/NVDS НЕ используются.
def send_reconnect():
    """Один раз отправляет CREATE_CONNECT_EX (mode=1) донглу. Бросает NoDongle, если донгла нет."""
    with LOCK:
        return _send_reconnect()


def _send_reconnect():
    dev = _open(P.PID_ACB, P.USAGE_ACB)
    if dev:
        try:
            _acb_bridge(dev, (0x01, 0x03))
            st = {"seq": 1}
            try:
                for _ in range(16):
                    b = dev.get_feature_report(_ID, 64)
                    if len(b) < 2 or b[1] == 0xFF:
                        break
                # сначала безопасная wireless-команда (GET_BATTERY первой в сессии вешает донгл)
                _acb_query(dev, st, P.CAT_WIRELESS, 1, [P.REMOTE_GET_CONNECT],
                           lambda b: P.parse_remote_value(b, P.REMOTE_GET_CONNECT))
                _acb_query(dev, st, P.CAT_WIRELESS, 3, [P.CREATE_CONNECT_EX, 0x01, 0x00], lambda b: True)
            finally:
                try: _acb_bridge(dev, (0x08, 0x03))
                except NoReply: pass
        finally:
            dev.close()
        return "0ACB"
    dev = _open(P.PID_ADF, P.USAGE_ADF)
    if dev:
        try:
            _adf_tx(dev, P.adf_frame(0x84, b"\x01"), 0.05)
            _adf_tx(dev, P.adf_frame(0x85, b"\x01"), 0.05)
            _adf_tx(dev, P.adf_frame(0x80, _INIT), 0.45)
            f = P.adf_frame(0x80, P.pa_command(P.CAT_WIRELESS, 9, 3, [P.CREATE_CONNECT_EX, 1, 0]))
            _adf_tx(dev, f, 0.3)
            _adf_tx(dev, P.adf_frame(0x85, b"\x02"), 0.05)
        finally:
            dev.close()
        return "0ADF"
    raise NoDongle()
