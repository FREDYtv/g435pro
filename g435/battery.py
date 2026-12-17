"""Оценка заряда по напряжению: сглаживание и признак зарядки (порт hub/src/battery.rs из minchiki/g435-hub, MIT).

Наушники сообщают только напряжение. Процент — оценка по кривой из protocol.CURVE.
- Внутри сеанса замеры шумят на ±5 мВ, между сеансами — до ~20 мВ из-за нагрузки,
  поэтому процент считается по медиане последних ≤3 замеров за 45 мин, а при разрядке
  показанное значение не растёт.
- Если последний замер ниже медианы на ≥15 мВ (быстрое падение в конце разрядки), верим ему.
- Зарядка — вывод по росту напряжения (≥30 мВ за шаг или ≥45 мВ над минимумом за 30 мин),
  а не сигнал устройства: держится, пока напряжение не упадёт больше чем на 15 мВ.
- Перерыв >2 ч (наушники были выключены/заряжались) сбрасывает ограничение «не растёт».
"""
import time

GAP_RESET = 2 * 3600.0
SMOOTH_WINDOW = 45 * 60.0
CHARGE_RISE = 30
CHARGE_WINDOW = 30 * 60.0
CHARGE_RISE_WINDOW = 45
FALLING_MV = 15


class BatteryEstimator:
    def __init__(self, mv_to_percent):
        self._to_pct = mv_to_percent
        self.history = []                 # (timestamp, mV) по порядку поступления
        self.percent = None
        self.charging = False

    def reset(self):
        self.history = []
        self.percent = None
        self.charging = False

    @staticmethod
    def _rising_at(h, i):
        """Напряжение в замере i выше минимального за последние 30 мин на ≥45 мВ."""
        ts, mv = h[i]
        lows = [h[k][1] for k in range(i - 1, -1, -1) if ts - h[k][0] <= CHARGE_WINDOW]
        return bool(lows) and mv - min(lows) >= CHARGE_RISE_WINDOW

    def _discharge_start(self, h):
        """Индекс начала текущего отрезка разрядки: после последнего роста ≥30 мВ, паузы >2 ч или накопленного роста."""
        for i in range(len(h) - 1, 0, -1):
            if h[i][1] - h[i - 1][1] >= CHARGE_RISE or h[i][0] - h[i - 1][0] > GAP_RESET or self._rising_at(h, i):
                return i
        return 0

    def update(self, mv, now=None):
        """Добавляет замер напряжения (мВ), возвращает (percent, charging)."""
        now = time.time() if now is None else now
        h = self.history
        h.append((now, int(mv)))
        i = len(h) - 1
        before = h[i - 1] if i else None
        delta = h[i][1] - before[1] if before else None
        fresh_gap = before is None or now - before[0] > GAP_RESET
        was_charging = self.charging

        if delta is not None and delta >= CHARGE_RISE:
            charging = True
        elif before is not None and not fresh_gap and self._rising_at(h, i):
            charging = True
        elif was_charging and delta is not None and not fresh_gap and delta > -FALLING_MV:
            charging = True
        else:
            charging = False

        segment = h[self._discharge_start(h):]
        window = []
        for s in reversed(segment):
            if now - s[0] > SMOOTH_WINDOW or len(window) >= 3:
                break
            window.append(s[1])
        median = sorted(window)[len(window) // 2]
        use = h[i][1] if h[i][1] <= median - FALLING_MV else median
        smoothed = self._to_pct(use)
        if self.percent is not None and not charging and not was_charging and not fresh_gap:
            percent = min(smoothed, self.percent)
        else:
            percent = smoothed

        self.charging, self.percent = charging, percent
        return percent, charging
