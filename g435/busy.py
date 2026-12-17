"""Идёт ли воспроизведение в других программах (чтобы не опрашивать донгл 0ACB во время звука)."""
import os

_SESSION_STATE_ACTIVE = 1


def other_audio_playing():
    """True — в другой программе есть активная аудио-сессия (даже тихая).

    Опрос донгла 0ACB переводит USB-мост в bootloader и обрывает звук, поэтому
    проверять надо именно состояние сессии, а не громкость: в тихом месте или
    на паузе трека пик может быть ниже любого порога. При ошибке проверки
    возвращаем True — лучше отложить опрос, чем прервать звук.
    """
    try:
        from pycaw.pycaw import AudioUtilities
        sessions = AudioUtilities.GetAllSessions()
    except Exception:
        return True
    me = os.getpid()
    for s in sessions:
        try:
            p = s.Process
            if p is not None and p.pid == me:
                continue
            state = getattr(s, "State", None)
            if state is None:
                state = s._ctl.GetState()
            if int(state) == _SESSION_STATE_ACTIVE:
                return True
        except Exception:
            continue
    return False
