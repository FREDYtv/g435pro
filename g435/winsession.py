"""Скрытое окно Win32 в отдельном потоке: ловит завершение сеанса Windows и сон/пробуждение ПК.

WM_QUERYENDSESSION  -> просим Windows подождать (ShutdownBlockReasonCreate) и запускаем on_end в потоке.
WM_ENDSESSION       -> дожидаемся окончания on_end (не дольше join_timeout), иначе Windows убьёт процесс раньше.
WM_POWERBROADCAST   -> on_suspend / on_resume.
При «быстром запуске» Windows завершает сеанс пользователя тем же WM_ENDSESSION, поэтому выключение ПК
и выход из учётной записи неотличимы — наушники выключаются в обоих случаях.
"""
import sys
import threading

IS_WIN = sys.platform == "win32"

WM_QUERYENDSESSION, WM_ENDSESSION, WM_POWERBROADCAST, WM_CLOSE, WM_DESTROY = 0x0011, 0x0016, 0x0218, 0x0010, 0x0002
PBT_APMSUSPEND, PBT_APMRESUMEAUTOMATIC, PBT_APMRESUMESUSPEND = 0x0004, 0x0012, 0x0007
WM_DEVICECHANGE, DBT_DEVNODES_CHANGED, DBT_DEVICEARRIVAL = 0x0219, 0x0007, 0x8000


class SessionWatcher:
    def __init__(self, on_end=None, on_suspend=None, on_resume=None, reason="Выключаю наушники G435…", join_timeout=7.0, log=None, on_devchange=None):
        self.on_end, self.on_suspend, self.on_resume = on_end, on_suspend, on_resume
        self.on_devchange = on_devchange
        self.reason, self.join_timeout = reason, join_timeout
        self._log = log or (lambda m: None)
        self._hwnd = None
        self._job = None
        self._ready = threading.Event()
        self._thread = None

    def start(self):
        if not IS_WIN:
            return False
        self._thread = threading.Thread(target=self._run, name="session-watcher", daemon=True)
        self._thread.start()
        return self._ready.wait(3)

    def stop(self):
        if IS_WIN and self._hwnd:
            import ctypes
            ctypes.windll.user32.PostMessageW(self._hwnd, WM_CLOSE, 0, 0)

    # ---- внутреннее ----------------------------------------------------------------------------
    def _spawn_job(self):
        if self.on_end is None or (self._job and self._job.is_alive()):
            return
        self._job = threading.Thread(target=self.on_end, name="shutdown-job", daemon=False)
        self._job.start()

    def _run(self):
        import ctypes
        from ctypes import wintypes as w
        user32, kernel32 = ctypes.windll.user32, ctypes.windll.kernel32
        LRESULT = ctypes.c_ssize_t
        WNDPROC = ctypes.WINFUNCTYPE(LRESULT, w.HWND, w.UINT, w.WPARAM, w.LPARAM)
        user32.DefWindowProcW.restype = LRESULT
        user32.DefWindowProcW.argtypes = [w.HWND, w.UINT, w.WPARAM, w.LPARAM]

        class WNDCLASS(ctypes.Structure):
            _fields_ = [("style", w.UINT), ("lpfnWndProc", WNDPROC), ("cbClsExtra", ctypes.c_int), ("cbWndExtra", ctypes.c_int),
                        ("hInstance", w.HINSTANCE), ("hIcon", w.HANDLE), ("hCursor", w.HANDLE), ("hbrBackground", w.HANDLE),
                        ("lpszMenuName", w.LPCWSTR), ("lpszClassName", w.LPCWSTR)]

        def proc(hwnd, msg, wp, lp):
            try:
                if msg == WM_QUERYENDSESSION:
                    self._log(f"WM_QUERYENDSESSION lParam={lp:#x}")
                    try:
                        user32.ShutdownBlockReasonCreate(hwnd, self.reason)
                    except Exception:
                        pass
                    if not (lp & 0x80000000):                          # ENDSESSION_LOGOFF: только выход из учётной записи — не выключаем
                        self._spawn_job()
                    return 1                                           # согласны завершить сеанс
                if msg == WM_ENDSESSION:
                    self._log(f"WM_ENDSESSION wParam={wp}")
                    if wp and not (lp & 0x80000000):                   # сеанс действительно завершается (не logoff)
                        self._spawn_job()
                        if self._job:
                            self._job.join(self.join_timeout)
                            self._log("WM_ENDSESSION: задание завершено" if not self._job.is_alive() else "WM_ENDSESSION: задание не успело")
                    try:
                        user32.ShutdownBlockReasonDestroy(hwnd)
                    except Exception:
                        pass
                    return 0
                if msg == WM_DEVICECHANGE:                              # появился/пропал USB-донгл: сразу пересмотреть связь
                    if wp in (DBT_DEVNODES_CHANGED, DBT_DEVICEARRIVAL) and self.on_devchange:
                        try: self.on_devchange()
                        except Exception: pass
                    return 1
                if msg == WM_POWERBROADCAST:
                    self._log(f"WM_POWERBROADCAST wParam={wp:#x}")
                    if wp == PBT_APMSUSPEND and self.on_suspend:
                        threading.Thread(target=self.on_suspend, daemon=True).start()
                    elif wp in (PBT_APMRESUMEAUTOMATIC, PBT_APMRESUMESUSPEND) and self.on_resume:
                        threading.Thread(target=self.on_resume, daemon=True).start()
                    return 1
                if msg == WM_CLOSE:
                    user32.DestroyWindow(hwnd)
                    return 0
                if msg == WM_DESTROY:
                    user32.PostQuitMessage(0)
                    return 0
            except Exception:
                pass
            return user32.DefWindowProcW(hwnd, msg, wp, lp)

        self._proc = WNDPROC(proc)                                     # держим ссылку, иначе соберёт GC
        cls = WNDCLASS()
        cls.lpfnWndProc = self._proc
        cls.hInstance = kernel32.GetModuleHandleW(None)
        cls.lpszClassName = "G435ProSessionWatcher"
        user32.RegisterClassW.argtypes = [ctypes.POINTER(WNDCLASS)]
        user32.CreateWindowExW.restype = w.HWND
        user32.CreateWindowExW.argtypes = [w.DWORD, w.LPCWSTR, w.LPCWSTR, w.DWORD, ctypes.c_int, ctypes.c_int, ctypes.c_int,
                                           ctypes.c_int, w.HWND, w.HMENU, w.HINSTANCE, w.LPVOID]
        user32.RegisterClassW(ctypes.byref(cls))
        # Обычное окно верхнего уровня (не message-only!), иначе WM_QUERYENDSESSION не придёт. Не показывается.
        self._hwnd = user32.CreateWindowExW(0, cls.lpszClassName, "G435 Pro session watcher", 0, 0, 0, 0, 0, None, None,
                                            cls.hInstance, None)
        self._ready.set()
        msg = w.MSG()
        while user32.GetMessageW(ctypes.byref(msg), None, 0, 0) > 0:
            user32.TranslateMessage(ctypes.byref(msg))
            user32.DispatchMessageW(ctypes.byref(msg))
