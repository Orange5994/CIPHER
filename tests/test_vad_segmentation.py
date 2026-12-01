"""How the microphone is cut into utterances - driven by a scripted stream.

Run:  ./.venv/Scripts/python.exe tests/test_vad_segmentation.py

The live mic cannot be exercised in-session, and segmentation is exactly where
the "CIPHER isn't answering" bug lived: the recorded session of 2026-09-16
shows fragments one or two seconds apart, none of them a whole command, and not
one containing the wake word. `VoiceActivityDetector.segment` takes any object
with .read(n), so the frame pattern can be written down and the result checked.
"""

from __future__ import annotations

import sys
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from cipher.voice.vad import FRAME_LEN, VoiceActivityDetector  # noqa: E402

QUIET, LOUD = 0.001, 0.200      # frame amplitudes either side of the threshold
ok = bad = 0


def check(label: str, cond: bool) -> None:
    global ok, bad
    if cond:
        ok += 1
        print(f"  ok   {label}")
    else:
        bad += 1
        print(f"  FAIL {label}")


class Script:
    """A fake input stream. `plan` is [(amplitude, frame count), ...]."""

    def __init__(self, plan):
        self.frames = []
        for amp, n in plan:
            for _ in range(n):
                self.frames.append(np.full(FRAME_LEN, amp, dtype="float32"))
        self.i = 0

    def read(self, n):
        if self.i >= len(self.frames):
            raise EOFError                      # ends the infinite generator
        f = self.frames[self.i]
        self.i += 1
        return f.reshape(-1, 1), False


def run(vad, plan):
    """Collect every utterance the detector yields from `plan`."""
    out = []
    try:
        for utt in vad.segment(Script(plan)):
            out.append(utt)
    except EOFError:
        pass
    return out


def run_on(vad, script):
    """Like `run`, but against a Script the caller already holds."""
    out = []
    try:
        for utt in vad.segment(script):
            out.append(utt)
    except EOFError:
        pass
    return out


def run_on(vad, script):
    """Like `run`, but against a Script the caller already holds, so a gate can
    watch how far through it the detector has read."""
    out = []
    try:
        for utt in vad.segment(script):
            out.append(utt)
    except EOFError:
        pass
    return out


def make(**kw):
    vad = VoiceActivityDetector(**kw)
    vad.threshold = 0.01            # skip _calibrate; fix the bar explicitly
    return vad


print("\nthe start of the first word survives (the wake-word bug)")
# 20 quiet frames of lead-in, then speech. The detector needs 3 loud frames to
# trigger, so everything before that is only kept if preroll keeps it.
vad = make(silence_ms=650, preroll_ms=400, min_voiced_ms=200)
utts = run(vad, [(QUIET, 20), (LOUD, 40), (QUIET, 40)])
check("one utterance detected", len(utts) == 1)
check("400 ms of lead-in is kept (13 frames of preroll)",
      bool(utts) and len(utts[0]) >= FRAME_LEN * 43)
check("the utterance BEGINS quiet, i.e. before the onset",
      bool(utts) and abs(float(utts[0][0])) < 0.01)

old = make(silence_ms=650, preroll_ms=90, min_voiced_ms=200)   # the old 3-frame preroll
old_utts = run(old, [(QUIET, 20), (LOUD, 40), (QUIET, 40)])
check("the OLD 90 ms preroll kept less audio",
      bool(old_utts) and len(old_utts[0]) < len(utts[0]))

print("\na pause mid-sentence does not split the command")
# 300 ms of pause ("cipher ... open google chrome") against a 650 ms threshold.
vad = make(silence_ms=650, preroll_ms=400, min_voiced_ms=200)
utts = run(vad, [(QUIET, 20), (LOUD, 20), (QUIET, 10), (LOUD, 30), (QUIET, 40)])
check("a 300 ms gap stays ONE utterance", len(utts) == 1)

short = make(silence_ms=270, preroll_ms=400, min_voiced_ms=200)  # ~the old 450
utts_short = run(short, [(QUIET, 20), (LOUD, 20), (QUIET, 10), (LOUD, 30), (QUIET, 40)])
check("a shorter trailing-silence setting splits it in two", len(utts_short) == 2)

print("\na real gap still ends the utterance")
vad = make(silence_ms=650, preroll_ms=400, min_voiced_ms=200)
utts = run(vad, [(QUIET, 20), (LOUD, 30), (QUIET, 40), (LOUD, 30), (QUIET, 40)])
check("two separate commands stay separate", len(utts) == 2)

print("\nroom noise is never sent to Whisper")
vad = make(silence_ms=650, preroll_ms=400, min_voiced_ms=200)
# A single blip - a door, a keystroke - is 3 loud frames: enough to TRIGGER,
# not enough to be speech. This is what produced "Thanks for watching!".
utts = run(vad, [(QUIET, 20), (LOUD, 3), (QUIET, 40), (QUIET, 40)])
check("a 90 ms blip is discarded as noise", len(utts) == 0)
utts = run(make(silence_ms=650, preroll_ms=400, min_voiced_ms=200),
           [(QUIET, 20), (LOUD, 10), (QUIET, 40)])
check("300 ms of real speech is still kept", len(utts) == 1)

print("\nCIPHER does not hear itself")
# The greeting and every reply play with the microphone OPEN. Without the gate
# the assistant transcribes its own voice and answers itself; this is what
# makes speaking the greeting over a live loop safe.
speech = Script([(QUIET, 20), (LOUD, 40), (QUIET, 40)])
vad = make(silence_ms=650, preroll_ms=400, min_voiced_ms=200)
vad.gate = lambda: speech.i < 70      # "speaking" for the whole loud stretch
check("nothing is yielded while CIPHER is speaking", len(run_on(vad, speech)) == 0)

# Same audio, but CIPHER is silent: it must still be heard normally, so the
# gate is proven to be what suppressed it above and not the audio itself.
vad = make(silence_ms=650, preroll_ms=400, min_voiced_ms=200)
check("the identical audio IS heard when not speaking",
      len(run(vad, [(QUIET, 20), (LOUD, 40), (QUIET, 40)])) == 1)

# And listening resumes once it stops talking.
speech = Script([(QUIET, 10), (LOUD, 20), (QUIET, 10), (LOUD, 40), (QUIET, 40)])
vad = make(silence_ms=650, preroll_ms=400, min_voiced_ms=200)
vad.gate = lambda: speech.i < 40      # only the FIRST burst is CIPHER's voice
check("the owner is heard again after CIPHER stops", len(run_on(vad, speech)) == 1)

print("\nCIPHER does not hear itself")
# The greeting and every reply play with the microphone OPEN. Without the gate
# the assistant transcribes its own voice and can answer itself; this is what
# makes speaking the greeting over an already-listening loop safe.
speech = Script([(QUIET, 20), (LOUD, 40), (QUIET, 40)])
vad = make(silence_ms=650, preroll_ms=400, min_voiced_ms=200)
vad.gate = lambda: speech.i < 70        # "speaking" across the whole loud part
check("nothing is yielded while CIPHER is speaking", len(run_on(vad, speech)) == 0)

# The SAME audio with no gate must still be heard, so it is proven that the
# gate suppressed it rather than the audio simply being too quiet.
check("the identical audio IS heard when not speaking",
      len(run(make(silence_ms=650, preroll_ms=400, min_voiced_ms=200),
              [(QUIET, 20), (LOUD, 40), (QUIET, 40)])) == 1)

speech = Script([(QUIET, 10), (LOUD, 20), (QUIET, 10), (LOUD, 40), (QUIET, 40)])
vad = make(silence_ms=650, preroll_ms=400, min_voiced_ms=200)
vad.gate = lambda: speech.i < 40        # only the FIRST burst is CIPHER's voice
check("the owner is heard again once CIPHER stops", len(run_on(vad, speech)) == 1)

print("\na pause mid-sentence waits; a finished sentence does not (2026-10-25)")
# "I just want you to research the..." [1.2 s thinking] "...NVIDIA models".
# A 1.2 s pause is past the 650 ms end-of-turn, so it used to be cut in two.
paused = [(QUIET, 20), (LOUD, 30), (QUIET, 40), (LOUD, 30), (QUIET, 100)]
vad = make(silence_ms=650, preroll_ms=400, min_voiced_ms=200,
           end_check=lambda a: len(a) > FRAME_LEN * 100)   # first half "unfinished"
check("an unfinished phrase + pause + the rest is ONE turn", len(run(vad, paused)) == 1)
vad = make(silence_ms=650, preroll_ms=400, min_voiced_ms=200, end_check=lambda a: True)
check("finished phrases still split at 650 ms", len(run(vad, paused)) == 2)
vad = make(silence_ms=650, preroll_ms=400, min_voiced_ms=200, hold_ms=2000,
           end_check=lambda a: False)
check("an unfinished phrase alone still ends after the hold",
      len(run(vad, [(QUIET, 20), (LOUD, 30), (QUIET, 100)])) == 1)

from cipher.voice.assistant import _unfinished  # noqa: E402
for said in ("Do you want to...", "I just want you to research the...", "I cannot open",
             "Research, I just wanted to research about the"):
    check(f"unfinished: {said!r}", _unfinished(said))
for said in ("What time is it?", "Open notepad.", "It's going great.", "Bye-bye."):
    check(f"finished: {said!r}", not _unfinished(said))

print(f"\n  {ok}/{ok + bad} correct, {bad} wrong\n")
sys.exit(1 if bad else 0)
