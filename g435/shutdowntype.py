"""Различаем «выключение» и «перезагрузку» по последнему событию журнала Windows 1074 (User32): параметр param5.
Читаем журнал прямо из процесса через wevtapi (новые процессы при завершении сеанса не стартуют)."""
import re
import sys
import time
import xml.etree.ElementTree as ET
from datetime import datetime, timezone

RESTART_WORDS = ("restart", "reboot", "перезагр", "перезапуск", "neustart", "redémarr", "redemarr", "reinici", "riavvi", "再起動", "重新启动")


def classify(xml_text, now=None, max_age=20.0):
    """-> (kind, raw): kind = 'restart' | 'poweroff' | 'unknown' (нет свежего события 1074)."""
    try:
        root = ET.fromstring(xml_text)
        ns = {"e": root.tag.split("}")[0].strip("{")} if root.tag.startswith("{") else {}
        q = (lambda p: p.replace("e:", "{%s}" % ns["e"]) if ns else p.replace("e:", ""))
        tc = root.find(q(".//e:TimeCreated"))
        stamp = tc.get("SystemTime") if tc is not None else None
        raw = ""
        for d in root.iter():
            if d.tag.endswith("Data") and d.get("Name") == "param5":
                raw = (d.text or "").strip()
        if stamp:
            t = datetime.fromisoformat(re.sub(r"(\.\d{6})\d*Z$", r"\1+00:00", stamp.replace("Z", "+00:00")) if "." in stamp else stamp.replace("Z", "+00:00"))
            age = ((now or datetime.now(timezone.utc)) - t).total_seconds()
            if age > max_age or age < -5:
                return "unknown", raw
        if not raw:
            return "unknown", raw
        low = raw.lower()
        return ("restart" if any(w in low for w in RESTART_WORDS) else "poweroff"), raw
    except Exception:                                                   # noqa: BLE001
        return "unknown", ""


def latest_1074_xml():
    """XML последнего события 1074 из канала System или None."""
    if sys.platform != "win32":
        return None
    import ctypes
    from ctypes import wintypes
    w = ctypes.windll.wevtapi
    w.EvtQuery.restype = ctypes.c_void_p
    w.EvtQuery.argtypes = [ctypes.c_void_p, wintypes.LPCWSTR, wintypes.LPCWSTR, wintypes.DWORD]
    w.EvtNext.argtypes = [ctypes.c_void_p, wintypes.DWORD, ctypes.POINTER(ctypes.c_void_p), wintypes.DWORD, wintypes.DWORD, ctypes.POINTER(wintypes.DWORD)]
    w.EvtRender.argtypes = [ctypes.c_void_p, ctypes.c_void_p, wintypes.DWORD, wintypes.DWORD, ctypes.c_void_p, ctypes.POINTER(wintypes.DWORD), ctypes.POINTER(wintypes.DWORD)]
    w.EvtClose.argtypes = [ctypes.c_void_p]
    q = w.EvtQuery(None, "System", "*[System[(EventID=1074)]]", 0x1 | 0x200)    # ChannelPath | ReverseDirection
    if not q:
        return None
    try:
        ev, got = ctypes.c_void_p(), wintypes.DWORD()
        if not w.EvtNext(q, 1, ctypes.byref(ev), 500, 0, ctypes.byref(got)) or not got.value:
            return None
        try:
            used, props = wintypes.DWORD(), wintypes.DWORD()
            w.EvtRender(None, ev, 1, 0, None, ctypes.byref(used), ctypes.byref(props))   # EvtRenderEventXml, узнаём размер
            buf = ctypes.create_unicode_buffer(used.value // 2 + 2)
            if not w.EvtRender(None, ev, 1, used.value, buf, ctypes.byref(used), ctypes.byref(props)):
                return None
            return buf.value
        finally:
            w.EvtClose(ev)
    finally:
        w.EvtClose(q)


def shutdown_kind(wait=1.5, reader=latest_1074_xml, sleep=time.sleep):
    """Ждёт появления свежего события 1074 (оно может записаться чуть позже начала завершения сеанса). -> (kind, raw)."""
    end, last = time.time() + wait, ("unknown", "")
    while True:
        try:
            xml = reader()
        except Exception:                                               # noqa: BLE001
            xml = None
        if xml:
            last = classify(xml)
            if last[0] != "unknown":
                return last
        if time.time() >= end:
            return last
        sleep(0.15)
