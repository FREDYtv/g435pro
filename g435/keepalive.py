"""Защита G435 от автоотключения — порт алгоритма vrubleg/soundkeeper (MIT).

Режим по умолчанию «Fluctuate» как в Sound Keeper: поток из нулей, а 50 раз в секунду один отсчёт
±минимального значения (1/32767, с чередованием знака). Это абсолютно неслышно, но не «цифровая тишина».
Режим «Sine»: синус 1 Гц, амплитуда 0,1% (запасной вариант из советов Sound Keeper).
Поток открывается только на устройстве G435 (WASAPI shared), сам переоткрывается при его пропаже.
"""
import threading
import time

import numpy as np
import sounddevice as sd

MIN_SAMPLE = 3.0518509e-5      # 1/32767 — минимальное отклонение 16-бит от нуля
REFRESH_EVERY = 10.0           # не чаще раза в 10 с обновлять список устройств PortAudio
RETRY_WAIT = 3.0               # пауза перед повтором, если G435 не найден


def find_g435_output():
    for i, d in enumerate(sd.query_devices()):
        if d["max_output_channels"] > 0 and "G435" in d["name"] and \
                "WASAPI" in sd.query_hostapis(d["hostapi"])["name"]:
            return i
    return None


class KeepAlive:
    def __init__(self, mode="fluctuate", freq=50.0):
        self.mode, self.freq = mode, freq
        self.active = False
        self._stop = threading.Event()
        self._t = None

    def start(self):
        if self._t and self._t.is_alive():
            return
        stop = threading.Event()                  # свой Event на каждый поток: старый поток не оживёт после restart
        self._stop = stop
        self._t = threading.Thread(target=self._loop, args=(stop,), daemon=True)
        self._t.start()

    def stop(self):
        self._stop.set()

    def restart(self):
        self.stop()
        if self._t:
            self._t.join(timeout=8)
        self.start()

    def _make_callback(self, rate):
        state = {"n": 0}
        once = max(int(rate / self.freq), 2)
        mode = self.mode

        def cb(out, frames, t, status):
            n0 = state["n"]
            idx = np.arange(n0, n0 + frames, dtype=np.int64)
            if mode == "sine":
                sig = (0.001 * np.sin(2 * np.pi * idx / rate)).astype("float32")
            else:
                sig = np.zeros(frames, dtype="float32")
                hit = (idx % once) == 0
                sign = np.where((idx[hit] // once) & 1, -1.0, 1.0)
                sig[hit] = (sign * MIN_SAMPLE).astype("float32")
            out[:] = sig[:, None]
            state["n"] = n0 + frames
        return cb

    def _loop(self, stop):
        last_refresh, force_refresh = 0.0, False
        while not stop.is_set():
            stream = None
            try:
                # PortAudio переинициализируем только если устройство не найдено/не открылось, и не чаще REFRESH_EVERY:
                # Pa_Terminate/Pa_Initialize дёргает весь WASAPI-стек процесса и при частых повторах может мешать звуку.
                if force_refresh and time.time() - last_refresh >= REFRESH_EVERY:
                    sd._terminate(); sd._initialize()
                    last_refresh, force_refresh = time.time(), False
                dev = find_g435_output()
                if dev is None:
                    force_refresh = True
                    raise RuntimeError("G435 не найден в списке аудио")
                info = sd.query_devices(dev)
                rate = int(info["default_samplerate"])
                stream = sd.OutputStream(device=dev, channels=min(2, info["max_output_channels"]),
                                         samplerate=rate, dtype="float32", latency="high",
                                         callback=self._make_callback(rate))
                stream.start()
                self.active = True
                force_refresh = False
                while not stop.wait(2) and stream.active:
                    pass
                force_refresh = not stream.active
            except Exception:
                force_refresh = True
            finally:
                self.active = False
                if stream:
                    try: stream.close()
                    except Exception: pass
            stop.wait(RETRY_WAIT)
