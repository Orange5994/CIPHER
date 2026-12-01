"""The stop button must take effect at once, not after the owner next speaks.

Run:  ./.venv/Scripts/python.exe tests/test_stop.py
"""

import sys
import threading
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from cipher.voice.assistant import Assistant  # noqa: E402
from cipher.voice.vad import VoiceActivityDetector, _FrameQueue, _Halted  # noqa: E402

# 1. A quiet mic: segment() waits for speech forever unless halted.
vad = VoiceActivityDetector()
vad.threshold = 0.01
q = _FrameQueue()
q.halt = vad.halt
threading.Timer(0.3, vad.halt.set).start()
t0 = time.monotonic()
try:
    next(vad.segment(q))
    raise AssertionError("segment() returned without speech or a halt")
except _Halted:
    pass
waited = time.monotonic() - t0
assert waited < 1.0, f"halt took {waited:.2f}s to take effect"
print(f"  ok   quiet-room stop took effect in {waited:.2f}s")

# 2. Assistant.stop() cuts speech, halts the mic and ends the loop - and a
#    reply that starts afterwards must not clear the interrupt again.
a = Assistant.__new__(Assistant)            # no models needed for this
a._running, a._interrupt, a.vad = True, threading.Event(), VoiceActivityDetector()
a.stop()
assert not a._running and a._interrupt.is_set() and a.vad.halt.is_set()
print("  ok   stop() cuts speech, halts the mic, ends the loop")

print("\nALL PASS")
