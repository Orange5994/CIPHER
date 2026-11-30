__version__ = "0.1.0"


def _enforce_offline() -> bool:
    import json
    import os
    from pathlib import Path

    airplane = True
    try:
        data_dir = Path(os.environ.get(
            "CIPHER_HOME", Path(__file__).resolve().parent.parent / "data"))
        cfg = data_dir / "config.json"
        if cfg.exists():
            airplane = bool(json.loads(cfg.read_text(encoding="utf-8"))
                            .get("airplane_mode", True))
    except Exception:
        airplane = True

    for var in ("HF_HUB_DISABLE_TELEMETRY", "DO_NOT_TRACK",
                "HF_HUB_DISABLE_IMPLICIT_TOKEN"):
        os.environ.setdefault(var, "1")

    if airplane:
        for var in ("HF_HUB_OFFLINE", "TRANSFORMERS_OFFLINE",
                    "HF_DATASETS_OFFLINE"):
            os.environ.setdefault(var, "1")
    return airplane


OFFLINE = _enforce_offline()


def _full_speed(handle: int | None = None) -> bool:
    import os
    if os.name != "nt":
        return False
    try:
        import ctypes
        from ctypes import wintypes

        class _Throttle(ctypes.Structure):
            _fields_ = [("Version", wintypes.ULONG),
                        ("ControlMask", wintypes.ULONG),
                        ("StateMask", wintypes.ULONG)]

        k32 = ctypes.WinDLL("kernel32", use_last_error=True)
        k32.GetCurrentProcess.restype = wintypes.HANDLE
        k32.SetProcessInformation.argtypes = [
            wintypes.HANDLE, ctypes.c_int, ctypes.c_void_p, wintypes.DWORD]
        t = _Throttle(1, 0x1, 0)
        target = wintypes.HANDLE(handle) if handle else k32.GetCurrentProcess()
        return bool(k32.SetProcessInformation(target, 4, ctypes.byref(t),
                                              ctypes.sizeof(t)))
    except Exception:
        return False


_full_speed()

from .control import web as _web

_web.install()
