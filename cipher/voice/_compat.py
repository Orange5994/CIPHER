"""Stand-ins for native modules this machine cannot (or need not) load.

Windows Smart App Control blocks some pip wheels' DLLs on this laptop. Two are
imported by dependencies but never actually used by CIPHER, so a dummy module
in sys.modules is the whole fix. Rebuilt 2026-10-07 from the Phase 1 notes.

  av        - PyAV, pulled in by faster-whisper to DECODE FILES. CIPHER hands
              Whisper numpy arrays (and decodes files with soundfile), so av is
              never called - but its DLL was blocked consistently and the bare
              import crashed `run` at STT load.
  webrtcvad - a C extension resemblyzer imports at module level. No wheel for
              this Python and it will not compile; resemblyzer's own VAD is
              never used (CIPHER has its own in vad.py).
"""

from __future__ import annotations

import sys
import types


def _stub(name: str, doc: str) -> None:
    if name in sys.modules:
        return
    try:
        __import__(name)            # the real thing, if it loads, wins
        return
    except Exception:
        pass
    mod = types.ModuleType(name)
    mod.__doc__ = doc

    def _unused(*_a, **_k):
        raise RuntimeError(f"{name} is stubbed out by cipher.voice._compat")

    def _getattr(attr):
        # Dunders must stay MISSING: import machinery and inspect probe
        # __file__, __path__, __spec__... and a function there breaks them.
        if attr.startswith("__"):
            raise AttributeError(attr)
        return _unused                    # any real attribute -> raises if CALLED

    mod.__getattr__ = _getattr
    sys.modules[name] = mod


def install_av_stub() -> None:
    _stub("av", "stub: faster-whisper only uses av to decode files; CIPHER passes arrays")


def install_webrtcvad_stub() -> None:
    _stub("webrtcvad", "stub: resemblyzer imports it, CIPHER never calls it")
