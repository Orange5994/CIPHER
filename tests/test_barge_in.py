"""Barge-in: talking over CIPHER stops it, and its own voice does not.

A fake `sounddevice` drives the VAD's real audio callback with scripted
frames, so the gate / barge logic runs exactly as it does on the microphone.
"""

import sys
import threading
import types
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from cipher.voice import vad as V  # noqa: E402

speaking = threading.Event()
fired = []
script = []          # (level, speaking?) per 30 ms frame, fed by the fake mic


class FakeStream:
    def __init__(self, callback=None, **kw):
        self.cb = callback

    def __enter__(self):
        def feed():
            for i, (level, talk) in enumerate(script):
                if i == 20:                           # let calibration finish,
                    import time                       # as real time would
                    time.sleep(0.5)
                speaking.set() if talk else speaking.clear()
                self.cb(np.full((V.FRAME_LEN, 1), level, "float32"), V.FRAME_LEN, None, None)
            speaking.clear()
            for _ in range(60):                       # trailing silence
                self.cb(np.full((V.FRAME_LEN, 1), 0.001, "float32"), V.FRAME_LEN, None, None)
        threading.Thread(target=feed, daemon=True).start()
        return self

    def __exit__(self, *a):
        return False


sys.modules["sounddevice"] = types.SimpleNamespace(InputStream=FakeStream)


def run(frames):
    script[:] = frames
    fired.clear()
    d = V.VoiceActivityDetector(gate=speaking.is_set, barge_factor=2.0,
                                on_barge=lambda: fired.append(1))
    gen = d.utterances()
    out = []
    t = threading.Thread(target=lambda: out.append(next(gen)), daemon=True)
    t.start()
    t.join(3)
    return out


quiet = [(0.001, False)] * 20                         # calibration: floor 0.001 -> thr 0.01
echo = [(0.02, True)] * 40                            # its own voice: loud, under 4x
owner = [(0.08, True)] * 15 + [(0.08, False)] * 10   # owner talks over it

got = run(quiet + echo)
assert not fired and not got, "its own voice must not interrupt or be transcribed"

got = run(quiet + echo + owner)
assert fired == [1], "talking over CIPHER must fire barge-in once"
assert got and len(got[0]) >= 25 * V.FRAME_LEN, "the interrupting words must be kept"

# Regression (2026-11-01): CIPHER's own LOUD voice, with a quiet gap between
# two sentences, used to self-trigger - the bar collapsed to its floor at each
# sentence start. It must stay silent throughout.
loud = [(0.09, True)] * 40
gap = [(0.001, True)] * 8                             # between-sentence silence
got = run(quiet + loud + gap + loud)
assert not fired, "its own voice across a gap must never fire barge-in"

print("test_barge_in: OK")
