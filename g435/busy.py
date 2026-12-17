"""Идёт ли воспроизведение в других программах (чтобы не опрашивать донгл 0ACB во время звука)."""
import os


def other_audio_playing():
    try:
        from pycaw.pycaw import AudioUtilities, IAudioMeterInformation
        for s in AudioUtilities.GetAllSessions():
            if s.Process is None or s.Process.pid == os.getpid():
                continue
            meter = s._ctl.QueryInterface(IAudioMeterInformation)
            if meter.GetPeakValue() > 0.001:
                return True
    except Exception:
        pass
    return False
