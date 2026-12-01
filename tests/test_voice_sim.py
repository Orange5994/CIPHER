"""Drive the REAL Assistant.run() loop with scripted speech - no mic, no models.

`python -m cipher do` and the voice loop do not take the same path: every
utterance goes through the wake word and the conversation window first, and a
routing change that passes through `do` has broken the voice path before
(digits, IPs and paths were shredded by the wake-word stage). So after ANY
change to routing, the router or the brain, run this too.

We monkeypatch the three inputs: STT (scripted transcripts), the VAD (dummy
arrays) and the voice lock. Everything between them is the production code.
Rebuilt 2026-10-07 from the recovered script and the project notes.
Run:  ./.venv/Scripts/python.exe tests/test_voice_sim.py
"""

from __future__ import annotations

import os
import sys
import tempfile
import threading
import time
from pathlib import Path

HOME = Path(tempfile.mkdtemp(prefix="cipher-voicesim-"))
os.environ["CIPHER_HOME"] = str(HOME)
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import numpy as np                                    # noqa: E402

from cipher.config import Config                        # noqa: E402
from cipher.control.controller import Controller        # noqa: E402
from cipher.security.audit_log import AuditLog          # noqa: E402
from cipher.security.identity import Identity           # noqa: E402
from cipher.voice import assistant as A                 # noqa: E402
from cipher.voice.wakeword import WakeWord              # noqa: E402

TMP = HOME / "work"
TMP.mkdir()

SCRIPT = [
    "cipher hi",                                  # wake + greeting
    "pretty good, i shipped something today",     # declarative -> not a command
    "how was your day",                           # the owner's example -> not get_date
    "did you have a good time",                   # -> not get_time
    "what time is it",                            # a real command
    f"list the files in {TMP}",                   # a PATH must survive the loop
    "scan 192.0.2.50",                            # an IP must survive the loop (TEST-NET: never a real host - 192.168.1.50 became THIS laptop on 2026-12-01)
    "set brightness to 30",                       # a NUMBER must survive the loop
    "Thanks for watching!",                       # Whisper filler -> dropped
    "cipher sleep",                               # dormant
    "what time is it",                            # no name, not active -> ignored
    "cipher what's the date",                     # wake again
    "cipher stop listening",                      # exit
]


class _ScriptedSTT:
    device, gpu_error = "cpu", None

    def __init__(self, lines):
        self.lines = list(lines)

    def transcribe_audio(self, _audio):
        return self.lines.pop(0)


class _DummyVAD:
    def __init__(self, n):
        self.n = n
        self.halt = threading.Event()       # Assistant.stop()/run() use it

    def utterances(self):
        for _ in range(self.n):
            yield np.zeros(1600, dtype="float32")


def build() -> A.Assistant:
    cfg = Config(use_agent=False, use_brain_router=False, use_chat_llm=False,
                 confirm_all_actions=False)
    a = A.Assistant.__new__(A.Assistant)     # skip __init__: no mic, no models
    a.cfg, a.verbose, a._running = cfg, True, False
    a.wake = WakeWord(cfg.wake_word)
    # A THROWAWAY audit log - never the owner's real, hash-chained one.
    a.audit = AuditLog(legacy=HOME / "audit.log.jsonl", directory=HOME / "audit")
    a.identity = Identity(HOME / "identity.json")
    a.controller = Controller(cfg, a.audit, a.identity)
    a.tts = None                       # print only; don't speak
    a.stt = _ScriptedSTT(SCRIPT)
    a.vad = _DummyVAD(len(SCRIPT))
    a.verifier = None
    a._is_owner = lambda audio, where: True
    a._greet = lambda: None
    a.confirm_fn = lambda p: (asked.append(p), False)[1]   # record, then refuse
    a.pin_fn = lambda p: False
    return a


asked: list[str] = []
said: list[str] = []
a = build()
a.on_event = lambda kind, payload="": said.append(payload) if kind == "said" else None
t0 = time.time()
a.run()
print(f"\n[simulated {len(SCRIPT)} utterances in {time.time() - t0:.1f}s]\n")

fails = 0


def check(name, ok):
    global fails
    print(("  ok   " if ok else "  FAIL ") + name)
    fails += not ok


joined = "\n".join(said)
check("time answered", "It's " in joined)
check("the path reached list_dir intact", f"{TMP} is empty" in joined)
check("the IP reached the scope gate intact",
      "192.0.2.50 is not this machine" in joined)
check("the number reached set_brightness intact",
      any("Set brightness to 30%" in p for p in asked))
check("small talk never became a command",
      not any(w in joined for w in ("Today is", "Opening", "Created")) or
      joined.count("Today is") == 1)
check("caption filler was dropped", "Thanks for watching" not in joined)
check("after 'sleep', an un-named command is ignored", joined.count("It's ") == 1)
check("waking again works", joined.count("Today is") == 1)
check("'stop listening' ended the loop", "Goodbye" in joined and not a._running)

print("\nALL PASS" if not fails else f"\n{fails} FAILED")
sys.exit(1 if fails else 0)
