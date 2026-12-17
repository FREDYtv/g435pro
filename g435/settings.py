import json, os, sys

DIR = os.path.join(os.environ.get("APPDATA", os.path.expanduser("~")), "G435Pro")
FILE = os.path.join(DIR, "settings.json")
DEFAULTS = {"interval_min": 15, "autostart": False, "notify_low": True, "low_threshold": 20,
            "theme": "dark", "tray_style": "badge", "tray_size": "medium", "tray_colors": "level", "keepalive_mode": "fluctuate", "wake_experiment": False,
            "show_lab": False,
            "notify_off_on_start": True,
            "power_off_on_shutdown": True, "power_off_on_sleep": False, "off_cmd": ""}


class Settings(dict):
    def __init__(self):
        super().__init__(DEFAULTS)
        try:
            with open(FILE, encoding="utf-8") as f:
                self.update({k: v for k, v in json.load(f).items() if k in DEFAULTS})
        except (OSError, ValueError):
            pass

    def save(self):
        os.makedirs(DIR, exist_ok=True)
        with open(FILE, "w", encoding="utf-8") as f:
            json.dump(self, f, indent=1)


def set_autostart(on):
    import winreg
    cmd = f'"{sys.executable}"' if getattr(sys, "frozen", False) else \
        f'"{sys.executable.replace("python.exe", "pythonw.exe")}" "{os.path.abspath(sys.argv[0])}"'
    with winreg.OpenKey(winreg.HKEY_CURRENT_USER, r"Software\Microsoft\Windows\CurrentVersion\Run",
                        0, winreg.KEY_SET_VALUE) as k:
        if on:
            winreg.SetValueEx(k, "G435Pro", 0, winreg.REG_SZ, cmd)
        else:
            try: winreg.DeleteValue(k, "G435Pro")
            except FileNotFoundError: pass
