from __future__ import annotations

import sys
import types


def _stub(name: str, doc: str) -> None:
    if name in sys.modules:
        return
    try:
        __import__(name)
        return
    except Exception:
        pass
    mod = types.ModuleType(name)
    mod.__doc__ = doc

    def _unused(*_a, **_k):
        raise RuntimeError(f"{name} is stubbed out by cipher.voice._compat")

    def _getattr(attr):
        if attr.startswith("__"):
            raise AttributeError(attr)
        return _unused

    mod.__getattr__ = _getattr
    sys.modules[name] = mod


def install_av_stub() -> None:
    _stub("av", "stub: faster-whisper only uses av to decode files; CIPHER passes arrays")


def install_webrtcvad_stub() -> None:
    _stub("webrtcvad", "stub: resemblyzer imports it, CIPHER never calls it")
