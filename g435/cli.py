"""Быстрая команда `G435Pro --off` без Qt (импортируется до GUI)."""
import os
import sys
import time

from . import power

def _acquire_mutex():
    """Именованный мьютекс: --off из задачи планировщика и выключение внутри приложения не открывают донгл одновременно."""
    if sys.platform != "win32":
        return None
    import ctypes
    k = ctypes.windll.kernel32
    k.CreateMutexW.restype = ctypes.c_void_p
    k.WaitForSingleObject.argtypes = [ctypes.c_void_p, ctypes.c_uint32]
    k.ReleaseMutex.argtypes = [ctypes.c_void_p]
    k.CloseHandle.argtypes = [ctypes.c_void_p]
    h = k.CreateMutexW(None, False, "Global\\G435ProOff")
    if h:
        k.WaitForSingleObject(h, 7000)
    return h


def _release_mutex(h):
    if h and sys.platform == "win32":
        import ctypes
        k = ctypes.windll.kernel32
        k.ReleaseMutex(ctypes.c_void_p(h)); k.CloseHandle(ctypes.c_void_p(h))


def off_locked(budget=4.0, who="--off", check_restart=True):
    """Выключить наушники один раз (общая защита от дублей). Работает и в отдельном процессе, и внутри приложения.
    ВАЖНО: при завершении Windows новый процесс уже не может запуститься (код 0xC000026B), поэтому приложение зовёт это у себя."""
    power.log(f"{who}: старт")
    if check_restart:
        from . import shutdowntype
        kind, raw = shutdowntype.shutdown_kind(wait=1.5)
        power.log(f"{who}: тип завершения: {kind} ({raw!r})")
        if kind == "restart":
            power.log(f"{who}: это перезагрузка — наушники не выключаю")
            return "skipped_restart"
    h = _acquire_mutex()
    stamp = os.path.join(power.DIR, ".last_off")
    try:
        try:
            if time.time() - os.path.getmtime(stamp) < 25:
                power.log(f"{who}: уже выполнено другим путём, пропуск")
                return "skipped"
        except OSError:
            pass
        kind, res = power.power_off(budget=budget, fast=True)
        power.log(f"{who}: {kind} -> {res}")
        try:
            os.makedirs(power.DIR, exist_ok=True)
            open(stamp, "w").close()
        except OSError:
            pass
        return res
    except Exception as e:                            # noqa: BLE001
        power.log(f"{who}: ошибка {e!r}")
        return "error"
    finally:
        _release_mutex(h)


def off():
    """G435Pro.exe --off : выключить наушники и выйти (задача планировщика / ручной запуск)."""
    off_locked(4.0, "CLI --off", check_restart="--now" not in sys.argv)   # --now: выключить сразу, без проверки типа завершения
    return 0
