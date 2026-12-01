"""CPU / memory / battery for the window - Windows APIs via ctypes, no psutil.

Nothing here touches the network; it only asks the local kernel.
"""

from __future__ import annotations

import ctypes
from ctypes import wintypes


class _FileTime(ctypes.Structure):
    _fields_ = [("lo", wintypes.DWORD), ("hi", wintypes.DWORD)]

    def value(self) -> int:
        return (self.hi << 32) | self.lo


class _MemStatus(ctypes.Structure):
    _fields_ = [("dwLength", wintypes.DWORD), ("dwMemoryLoad", wintypes.DWORD),
                ("ullTotalPhys", ctypes.c_ulonglong), ("ullAvailPhys", ctypes.c_ulonglong),
                ("ullTotalPageFile", ctypes.c_ulonglong), ("ullAvailPageFile", ctypes.c_ulonglong),
                ("ullTotalVirtual", ctypes.c_ulonglong), ("ullAvailVirtual", ctypes.c_ulonglong),
                ("ullAvailExtendedVirtual", ctypes.c_ulonglong)]


class _Power(ctypes.Structure):
    _fields_ = [("ACLineStatus", ctypes.c_byte), ("BatteryFlag", ctypes.c_byte),
                ("BatteryLifePercent", ctypes.c_byte), ("SystemStatusFlag", ctypes.c_byte),
                ("BatteryLifeTime", wintypes.DWORD), ("BatteryFullLifeTime", wintypes.DWORD)]


_last: tuple[int, int] | None = None     # (idle, total) at the previous call


def cpu_percent() -> float:
    """Busy % since the previous call (the first call returns 0)."""
    global _last
    idle, kern, user = _FileTime(), _FileTime(), _FileTime()
    if not ctypes.windll.kernel32.GetSystemTimes(
            ctypes.byref(idle), ctypes.byref(kern), ctypes.byref(user)):
        return 0.0
    now = (idle.value(), kern.value() + user.value())    # kernel time includes idle
    prev, _last = _last, now
    if prev is None or now[1] == prev[1]:
        return 0.0
    return max(0.0, min(100.0, 100.0 * (1 - (now[0] - prev[0]) / (now[1] - prev[1]))))


def memory_percent() -> float:
    m = _MemStatus()
    m.dwLength = ctypes.sizeof(_MemStatus)
    ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(m))
    return float(m.dwMemoryLoad)


def battery() -> tuple[float, bool] | None:
    """(percent, plugged in) or None on a machine without a battery."""
    p = _Power()
    if not ctypes.windll.kernel32.GetSystemPowerStatus(ctypes.byref(p)):
        return None
    pct = p.BatteryLifePercent & 0xFF
    if pct == 255 or (p.BatteryFlag & 0xFF) == 128:      # unknown / no battery
        return None
    return float(pct), p.ACLineStatus == 1


if __name__ == "__main__":
    import time
    cpu_percent()
    time.sleep(0.3)
    c, m, b = cpu_percent(), memory_percent(), battery()
    assert 0 <= c <= 100 and 0 < m <= 100, (c, m)
    print(f"cpu {c:.0f}%  mem {m:.0f}%  battery {b}")
