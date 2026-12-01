"""CIPHER - a private, voice-controlled AI assistant.

Design principles:
  * Private    - local-first; nothing leaves the machine without a logged decision.
  * Personal   - authenticates *you* and refuses everyone else.
  * Controlled - acts only on command; asks before anything destructive; logs all.
"""

__version__ = "0.1.0"


def _enforce_offline() -> bool:
    """Make `airplane_mode` mean something, before anything can phone home.

    Until 2026-09-16 `airplane_mode` was only PRINTED by `status`; nothing
    read it. It was measured doing exactly what it promised not to: loading the
    transcriber resolved the model through huggingface_hub, which looked up
    huggingface.co and opened a TLS connection on every single startup, with
    airplane_mode ON. The weights were already cached - it was contacting the
    hub to re-validate them.

    huggingface_hub reads these environment variables ONCE, when it is
    imported, so this has to run before any submodule of `cipher` is imported.
    That is why it lives in the package __init__ rather than somewhere tidier.

    Fails CLOSED: if the config cannot be read for any reason, offline is
    assumed. A privacy control that switches itself off when confused is not a
    privacy control.
    """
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

    # Telemetry is off ALWAYS, airplane_mode or not: there is no setting under
    # which CIPHER's libraries should report usage to anyone.
    for var in ("HF_HUB_DISABLE_TELEMETRY", "DO_NOT_TRACK",
                "HF_HUB_DISABLE_IMPLICIT_TOKEN"):
        os.environ.setdefault(var, "1")

    if airplane:
        # setdefault, so someone who deliberately exported one of these keeps
        # their setting - this tightens the default, it does not seize control.
        for var in ("HF_HUB_OFFLINE", "TRANSFORMERS_OFFLINE",
                    "HF_DATASETS_OFFLINE"):
            os.environ.setdefault(var, "1")
    return airplane


OFFLINE = _enforce_offline()


def _full_speed(handle: int | None = None) -> bool:
    """Tell Windows never to power-throttle a process (default: this one).

    Measured 2026-11-13 on this laptop (i5-13500HX): whenever CIPHER's window
    is not the one in front, Windows 11 moves it to the efficiency cores, and
    Piper drops from 5.6x real-time to 1.6x. The next sentence then takes
    longer to synthesize than the current one takes to play - "some words, a
    stop, then it starts again". A voice assistant is in the background by
    definition, so it opts out. Returns False (and changes nothing) elsewhere.
    """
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
        # ProcessPowerThrottling = 4. Control EXECUTION_SPEED (0x1) with the
        # state bit clear = "never EcoQoS", instead of "let Windows decide".
        t = _Throttle(1, 0x1, 0)
        target = wintypes.HANDLE(handle) if handle else k32.GetCurrentProcess()
        return bool(k32.SetProcessInformation(target, 4, ctypes.byref(t),
                                              ctypes.sizeof(t)))
    except Exception:
        return False


_full_speed()

# Layer 0 of the web gateway (2026-11-01): from here on, a connection or DNS
# lookup to anything but this machine is refused unless it comes from inside
# cipher/control/web.py. Installed always, web on or off.
from .control import web as _web  # noqa: E402

_web.install()
