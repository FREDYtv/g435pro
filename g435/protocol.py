"""Чистая (без ввода-вывода) часть протокола G435 LIGHTSPEED.

Источники: deddroid/logitech-g435-battery (донгл 0ACB, Realtek-мост),
DsGrilo/G435-Battery-app и portyporty/g435-battery-percentage (донгл 0ADF, Holtek-мост),
исследование endes (dev.to). Команды "PA": 50 41 <категория> <seq> <len> <данные>.
Команда ВЫКЛЮЧЕНИЯ найдена в официальной AWToolLIB2.dll (см. ниже). Команды ВКЛЮЧЕНИЯ по радио нет:
в библиотеке POWER_ON есть только у UART-стенда (AW_HID_FTDI), для выключенных наушников — только кнопка.
"""
import struct

VID = 0x046D
PID_ACB, PID_ADF = 0x0ACB, 0x0ADF
USAGE_ACB, USAGE_ADF = 0xFFC0, 0xFF00

CAT_OTA, CAT_MMI, CAT_WIRELESS, CAT_DONGLE_AUDIO = 0x06, 0x07, 0x0E, 0x11
OTA_GET_BATTERY = (0x00, 0x31)
REMOTE_GET_MODE, REMOTE_SET_MODE, REMOTE_GET_CONNECT = 0xE0, 0xE1, 0xE3
REMOTE_GET_CONNECT_EX = 0xE6   # донгл 0ADF (DsGrilo): бит 0x08 = наушники на связи
# CREATE_CONNECT_EX (0xE5), AWToolLIB2 DeviceObj.send_TX_DG_CREATE_CONNECT_EX: e5 <mode> <profile> [MAC x6 если mode==0].
# Официальный подъём связи (DeviceObj.send_REMOTE_SET_MODE): E6 (статус); бит 0x08 = на связи -> сразу remote;
# статус 0 -> «Can NOT change to remote»; иначе CREATE_CONNECT_EX(mode=1, profile=8), до 5 раз по 100 мс опрос E6.
CREATE_CONNECT_EX = 0xE5
CONNECT_MODE_CURRENT, CONNECT_PROFILE_LINK = 0x01, 0x08

# --- Команды питания из официальной AWToolLIB2.dll (Logitech G435Update 3.1.1.14) -------------------
# AW_HID_OTA.AW_POWER_OFF(remote): setRemoteMode(remote) + send_MMI_command(2). Кадр MMI из шаблона библиотеки:
#   50 41 07 <seq> 03 08 00 <mmi_id>
# Update Tool вызывает это в конце прошивки, чтобы выключить наушники. Работает только если наушники включены.
MMI_POWER_ON_PRESS, MMI_POWER_OFF_PRESS = 0x01, 0x02       # APP_MMI_POWER_*_PRESS: «нажатие кнопки» внутри наушников
# Команда донгла AUDIO_CTRL_SET_ACTION (CT_11): 50 41 11 <seq> 02 12 <action>. В самой библиотеке нигде не вызывается,
# назначение USB_ACT_CMD_POWER_OFF (донгл или наушники) неизвестно — только для лаборатории.
USB_ACT_CREATE_SERVICE_CONN, USB_ACT_DISC_ALL, USB_ACT_POWER_OFF = 0x03, 0x04, 0x05
# USB_ACT_ENTER_DFU_MODE (6) и DUT (7) намеренно не определены: они ломают донгл.

# Кривая измерена в minchiki/g435-hub (разряд G435 за ночь, ноль = 3300 мВ). Всё равно оценка.
CURVE = [(4200, 100), (4150, 95), (4100, 90), (4050, 85), (4000, 80), (3950, 75), (3900, 70),
         (3850, 62), (3800, 55), (3750, 41), (3720, 34), (3705, 29), (3700, 27), (3690, 17),
         (3675, 11), (3650, 9), (3600, 7), (3550, 5), (3500, 4), (3450, 2), (3400, 1), (3300, 0)]


def pa_command(category, seq, length, payload):
    return bytes([0x50, 0x41, category, seq, length]) + bytes(payload)


def crc16_xmodem(data):
    crc = 0
    for b in data:
        crc ^= b << 8
        for _ in range(8):
            crc = ((crc << 1) ^ 0x1021) if crc & 0x8000 else crc << 1
            crc &= 0xFFFF
    return crc


def adf_frame(cmd, body):
    """64-байтный кадр донгла 0ADF: cmd, len, crc_lo, crc_hi, данные (CRC при нулевом поле)."""
    f = bytearray(64)
    f[0], f[1] = cmd, len(body)
    f[4:4 + len(body)] = body
    f[2:4] = struct.pack("<H", crc16_xmodem(f))
    return bytes(f)


def parse_battery_raw(buf):
    """Ответ GET_BATTERY: 07 00 06 <seq|0x80> 00 mv_lo mv_hi."""
    b = bytes(buf)
    for i in range(len(b) - 6):
        if b[i] == 7 and b[i+1] == 0 and b[i+2] == CAT_OTA and b[i+3] & 0x80 and b[i+4] == 0:
            return b[i+5] | (b[i+6] << 8)
    return None


def parse_battery_pi(payloads):
    """Ответ GET_BATTERY на донгле 0ADF (DsGrilo): payload PI 06 <seq|80> 00 <mV lo> <mV hi>."""
    for p in payloads:
        p = bytes(p)
        if len(p) >= 5 and p[0] == 0x06 and p[2] == 0:
            mv = p[3] | (p[4] << 8)
            if is_battery_mv(mv):
                return mv
    return None


def is_battery_mv(mv):
    return mv is not None and 2500 <= mv <= 4600


def parse_remote_value(buf, cmd):
    b = bytes(buf)
    for i in range(len(b) - 3):
        if b[i] == 2 and b[i+1] == 0 and b[i+2] == cmd:
            return b[i+3]
    return None


def mv_to_percent(mv):
    if mv >= CURVE[0][0]:
        return 100
    for (vh, ph), (vl, pl) in zip(CURVE, CURVE[1:]):
        if mv >= vl:
            return round(pl + (ph - pl) * (mv - vl) / (vh - vl))
    return 0


def parse_pi_payloads(report):
    """Входной отчёт 0ADF: [размер] + кадры 'PI' <тип> <seq> <ts u32> <len u16> <данные>."""
    if not report:
        return []
    data, i, out = bytes(report[1:1 + report[0]]), 0, []
    while i + 10 <= len(data) and data[i:i + 2] == b"PI":
        n = struct.unpack_from("<H", data, i + 8)[0]
        out.append(data[i + 10:i + 10 + n])
        i += 10 + n
    return out


def mmi_command(seq, mmi_id):
    """MMI-кадр наушников (категория 7), шаблон из AWToolLIB2: 50 41 07 seq 03 08 00 id."""
    return pa_command(CAT_MMI, seq, 3, [0x08, 0x00, mmi_id])


def dongle_action(seq, action):
    """CT_11 DONGLE_AUDIO_CTRL / AUDIO_CTRL_SET_ACTION: 50 41 11 seq 02 12 action."""
    if action not in (USB_ACT_CREATE_SERVICE_CONN, USB_ACT_DISC_ALL, USB_ACT_POWER_OFF):
        raise ValueError("опасное или неизвестное действие донгла")
    return pa_command(CAT_DONGLE_AUDIO, seq, 2, [0x12, action])


def create_connect_command(seq, mode=CONNECT_MODE_CURRENT, profile=CONNECT_PROFILE_LINK):
    """50 41 0e <seq> 03 e5 <mode> <profile> — без MAC (mode != 0), как в официальном потоке подъёма связи."""
    if mode == 0:
        raise ValueError("mode=0 требует MAC и может перепривязать донгл — не поддерживается")
    return pa_command(CAT_WIRELESS, seq, 3, [CREATE_CONNECT_EX, mode, profile])


def parse_link_value(payloads, cmd):
    """Ответ на LQ-запрос: ищем payload вида [cmd, val] (0ADF, DsGrilo) или 02 00 cmd val (0ACB, deddroid)."""
    for p in payloads:
        p = bytes(p)
        if len(p) >= 2 and p[0] == cmd:
            return p[1]
        for i in range(len(p) - 3):
            if p[i] == 2 and p[i + 1] == 0 and p[i + 2] == cmd:
                return p[i + 3]
    return None
