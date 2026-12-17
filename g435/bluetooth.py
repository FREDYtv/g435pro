"""Заряд G435 по Bluetooth: свойство батареи из Windows PnP (идея G435-Companion)."""
import subprocess

_PS = ("Get-PnpDevice -FriendlyName '*G435*' -ErrorAction SilentlyContinue | "
       "ForEach-Object { (Get-PnpDeviceProperty -InstanceId $_.InstanceId "
       "-KeyName '{104EA319-6EE2-4701-BD47-8DDBF425BBE5} 2' -ErrorAction SilentlyContinue).Data } | "
       "Where-Object { $_ -ne $null } | Select-Object -First 1")


def read_bluetooth_percent():
    """Вернёт процент 0..100 или None, если Windows его не отдаёт."""
    try:
        out = subprocess.run(["powershell", "-NoProfile", "-Command", _PS], capture_output=True,
                             text=True, timeout=15, creationflags=0x08000000).stdout.strip()
        v = int(out)
        return v if 0 <= v <= 100 else None
    except Exception:
        return None
