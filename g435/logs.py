"""Журналы программы: копирование всех сразу и очистка."""
import os

from . import power
from .settings import DIR, FILE

FILES = ("lab.log", "events.log")


def _read(path, tail=None):
    try:
        with open(path, encoding="utf-8", errors="replace") as f:
            t = f.read()
    except OSError:
        return ""
    return t if tail is None else "\n".join(t.splitlines()[-tail:]) + "\n"


def collect():
    """Один текст со всеми журналами и настройками (для вставки в чат)."""
    parts = []
    for name in FILES:
        body = _read(os.path.join(DIR, name)).strip()
        parts.append(f"===== {name} =====\n{body or '(пусто)'}")
    parts.append(f"===== settings.json =====\n{_read(FILE).strip() or '(нет)'}")
    return "\n\n".join(parts) + "\n"


def view(which, tail=60):
    return _read(os.path.join(DIR, which), tail) or "Журнал пуст."


def clear():
    """Очищает lab.log и events.log (файлы остаются пустыми). -> сколько файлов очищено."""
    n = 0
    for name in FILES:
        try:
            open(os.path.join(DIR, name), "w", encoding="utf-8").close(); n += 1
        except OSError:
            pass
    return n
