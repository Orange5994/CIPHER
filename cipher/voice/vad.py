"""Voice-activity detection (energy-based, no extra dependencies).

Instead of recording a fixed 5-second window, this listens continuously and
hands back one *utterance* at a time: it starts capturing when you begin
speaking and stops shortly after you go quiet. That gives natural "just talk"
interaction and keeps the heavier speech-to-text from running on silence.

The threshold auto-calibrates from a moment of ambient room noise at startup.
"""

from __future__ import annotations

import collections
import logging
import math
import queue
import threading

SAMPLE_RATE = 16_000
FRAME_MS = 30
FRAME_LEN = SAMPLE_RATE * FRAME_MS // 1000   # samples per frame (480)
timing = logging.getLogger("cipher.timing")     # file set up by the Assistant


def _rms(frame) -> float:
    import numpy as np

    if len(frame) == 0:
        return 0.0
    return float(np.sqrt(np.mean(np.square(frame, dtype="float64")) + 1e-12))


class _Halted(Exception):
    """The owner pressed stop while the loop was waiting for speech."""


class _FrameQueue(queue.Queue):
    """Frames from the audio callback, read like a blocking InputStream."""

    halt = None                 # threading.Event; set -> stop waiting

    def read(self, n: int):
        # Poll instead of blocking forever: a bare get() waited until the owner
        # next SPOKE, so the stop button did nothing in a quiet room.
        while True:
            try:
                return self.get(timeout=0.1), False
            except queue.Empty:
                if self.halt is not None and self.halt.is_set():
                    raise _Halted


class VoiceActivityDetector:
    def __init__(
        self,
        start_frames: int = 3,       # consecutive loud frames to declare speech
        silence_ms: int = 700,       # trailing quiet before an utterance ends
        max_ms: int = 15_000,        # safety cap on a single utterance
        margin: float = 3.0,         # how far above noise floor counts as speech
        preroll_ms: int = 400,       # audio kept from BEFORE speech was declared
        min_voiced_ms: int = 200,    # below this, treat the segment as noise
        gate=None,                   # callable: True while input must be ignored
        device=None,
        barge_factor: float = 0.0,   # >0: loud speech during the gate interrupts
        on_barge=None,               # called (audio thread) when it does
        end_check=None,              # callable(audio) -> True if the turn is finished
        hold_ms: int = 2000,         # extra quiet allowed after an unfinished phrase
    ) -> None:
        self.barge_factor = barge_factor
        # END OF TURN (2026-10-25). A fixed 650 ms of quiet cut the owner off
        # whenever they paused to think: "I just want you to research the..."
        # was answered as a whole command. A pause is only the end of a turn
        # if what was said sounds finished, so `end_check` is asked first; if
        # it says no, listening carries on for up to `hold_ms` more quiet.
        self.end_check = end_check
        self.hold_frames = hold_ms // FRAME_MS
        self.on_barge = on_barge
        self.start_frames = start_frames
        self.silence_frames = silence_ms // FRAME_MS
        self.max_frames = max_ms // FRAME_MS
        self.margin = margin
        # PREROLL (2026-09-16). This used to keep only `start_frames` - 90 ms,
        # exactly the three frames that tripped the detector and nothing before
        # them. That truncates the ATTACK of the first word, and an
        # energy-based detector trips on vowels, not on the quiet fricative
        # that often starts one. The wake word "cipher" begins with /s/, so the
        # recording reliably began after it: Whisper then received "-ipher open
        # chrome" and wrote down a different word, and the name was never
        # matched. Keeping 400 ms of lead-in costs nothing and is the
        # difference between hearing the name and not.
        self.preroll_frames = max(start_frames, preroll_ms // FRAME_MS)
        # A segment with almost no loud audio in it is room noise, and Whisper
        # does not return "" for noise - it returns confident filler it learnt
        # from captions ("Thanks for watching!", "Playlist, Playlist"). Those
        # were reaching the router as real utterances.
        self.min_voiced_frames = max(1, min_voiced_ms // FRAME_MS)
        # Returns True while CIPHER is speaking. The microphone hears the
        # speakers, so without this the assistant transcribes its own replies:
        # the audio does not stop arriving just because nothing is reading it,
        # it queues in the driver and is handed over on the next read. See
        # _read_frame.
        self.gate = gate
        self.device = device
        self.threshold = 0.0
        # Set (from any thread) to end utterances() and close the microphone.
        self.halt = threading.Event()

    def _calibrate(self, stream, seconds: float = 0.6) -> None:
        """Measure ambient noise to set a speech threshold."""
        import numpy as np

        n = int(seconds * 1000 // FRAME_MS)
        levels = []
        for _ in range(max(n, 5)):
            data, _ = stream.read(FRAME_LEN)
            levels.append(_rms(np.squeeze(data)))
        floor = sorted(levels)[len(levels) // 2]  # median
        self.threshold = max(floor * self.margin, 0.010)

    def utterances(self):
        """Yield float32 numpy arrays, one per detected utterance. Infinite."""
        import numpy as np
        import sounddevice as sd

        # The mic is read on sounddevice's OWN thread, all the time. The loop
        # blocks while CIPHER speaks, so a mic read only by the loop could
        # never notice the owner talking over it. The callback drops frames
        # heard during speech (its own voice) - unless they are loud enough
        # to be a barge-in, then it fires on_barge and keeps them, including
        # the ~0.75 s that led up to it, so the first word ("stop") survives.
        q = _FrameQueue()
        q.halt = self.halt
        recent = collections.deque(maxlen=self.preroll_frames + 12)
        st = {"barged": False, "run": 0, "was_gated": False,
              "peak": 0.0, "bar": 0.0, "best": 0}     # barge-in measurement
        need = 6                                    # 6 x 30 ms = 180 ms
        # Learn CIPHER's own voice level at the mic ACROSS sentences, not per
        # reply. 2026-11-01: echo.clear() every reply (and a 300 ms warmup)
        # left `base` near zero at each reply's start, so the bar fell to its
        # 0.015 floor and CIPHER's own voice (0.06-0.11) tripped the barge -
        # it cut itself off on nearly every sentence (timing log, 23:34-23:35).
        warmup = 25                                 # ~0.75 s of real speaking first
        echo = collections.deque(maxlen=200)        # ~6 s, spans whole replies

        def callback(indata, frames, time_info, status) -> None:
            frame = indata[:, 0].copy()
            gated = bool(self.gate and self.gate())
            if gated and not st["was_gated"]:       # CIPHER started talking
                st["barged"], st["run"] = False, 0
                st["peak"], st["bar"], st["best"] = 0.0, 0.0, 0
                recent.clear()
                # echo is NOT cleared: CIPHER's voice is as loud in this reply
                # as the last, and keeping the estimate stops the bar collapsing.
            if st["was_gated"] and not gated and st["bar"]:   # it stopped
                # How close a talk-over came to counting: if the owner spoke
                # and "loudest" stayed under "needed", barge_in_factor is too
                # high for these speakers and this room.
                timing.info("while speaking: loudest %.4f, needed %.4f, longest "
                            "loud run %d of %d frames, interrupted=%s",
                            st["peak"], st["bar"], st["best"], need, st["barged"])
            st["was_gated"] = gated
            if not gated or st["barged"]:
                q.put(frame)
                return
            recent.append(frame)
            if self.barge_factor <= 0 or self.threshold <= 0:
                return
            # ADAPTIVE (2026-10-17). A fixed "4x the speech threshold" fired
            # once in a whole session: how loud its own voice arrives at the
            # mic depends on volume, speakers and Windows' own ducking, so the
            # bar is measured live instead - the owner must be clearly louder
            # than the echo heard over the last second.
            level = _rms(frame)
            # Judge this frame against the baseline BEFORE it, not including it:
            # during a barge CIPHER is still "speaking" (gated), so the owner's
            # loud frames arrive here too. If they fed the baseline they would
            # raise the bar against themselves and the owner could never win
            # (2026-11-02: a clear 0.24 talk-over did not fire in testing).
            base = sorted(echo)[int(len(echo) * 0.8)] if len(echo) >= warmup else 0.0
            # No fixed floor - the bar is only ever a multiple of the measured
            # echo. Below 0.012 the baseline is near silence (Piper's lead-in or
            # a gap between words) and the barge is not armed; the old 0.015
            # floor armed it here against a near-zero base, which self-triggered.
            bar = base * self.barge_factor
            loud = base >= 0.012 and level > bar
            # Learn CIPHER's own voice ONLY from frames that are not a talk-over,
            # so the owner speaking over it cannot inflate the bar against them.
            if not loud:
                echo.append(level)
            st["run"] = st["run"] + 1 if loud else 0
            if loud and level > st["peak"]:
                st["peak"], st["bar"] = level, bar
            st["best"] = max(st["best"], st["run"])
            if st["run"] >= need:
                st["barged"] = True
                for f in recent:
                    q.put(f)
                recent.clear()
                if self.on_barge:
                    try:
                        self.on_barge()
                    except Exception:
                        pass

        with sd.InputStream(
            samplerate=SAMPLE_RATE, channels=1, dtype="float32",
            blocksize=FRAME_LEN, device=self.device, callback=callback,
        ):
            try:
                self._calibrate(q)
                yield from self.segment(q)
            except _Halted:
                return              # leaving the `with` closes the mic

    def _drain(self, stream) -> None:
        """Throw away whatever the driver buffered while we were not listening."""
        while getattr(stream, "read_available", 0) >= FRAME_LEN:
            stream.read(FRAME_LEN)

    def _read_frame(self, stream):
        """One frame of input, with anything heard during speech discarded.

        Reading has to CONTINUE while CIPHER talks - stopping would only let
        the buffer fill with its own voice and hand it over afterwards. So the
        frames are read and dropped, and when speech ends the backlog is
        drained before listening resumes.
        """
        import numpy as np

        if isinstance(stream, _FrameQueue):     # already gated in the callback
            data, _ = stream.read(FRAME_LEN)
            return np.squeeze(data).copy()
        muted = False
        while True:
            data, _ = stream.read(FRAME_LEN)
            if self.gate is not None and self.gate():
                muted = True
                continue
            if muted:
                self._drain(stream)
                muted = False
                continue
            return np.squeeze(data).copy()

    def segment(self, stream):
        """Yield one utterance per detection from an open frame `stream`.

        Split out from `utterances` so the segmentation can be driven by a
        scripted stream in tests - the microphone half is what cannot be
        exercised in-session, and this is the half where the bugs were.
        """
        import numpy as np

        # Ring buffer of what was heard BEFORE speech was declared, so the
        # start of the first word survives. See preroll_frames.
        preroll = collections.deque(maxlen=self.preroll_frames)
        while True:
            voiced: list = []
            loud = 0                  # loud frames in this segment
            loud_run = 0
            # --- wait for speech to start ---
            while loud_run < self.start_frames:
                frame = self._read_frame(stream)
                preroll.append(frame)
                loud_run = loud_run + 1 if _rms(frame) > self.threshold else 0
            voiced.extend(preroll)
            loud += loud_run
            # --- collect until trailing silence ---
            quiet_run = 0
            limit = self.silence_frames
            checked = False           # end_check already said "unfinished"
            while quiet_run < limit and len(voiced) < self.max_frames:
                frame = self._read_frame(stream)
                voiced.append(frame)
                if _rms(frame) > self.threshold:
                    quiet_run = 0
                    loud += 1
                    if checked:       # they carried on: judge the new ending
                        limit, checked = self.silence_frames, False
                else:
                    quiet_run += 1
                if (quiet_run == self.silence_frames and not checked
                        and self.end_check is not None
                        and loud >= self.min_voiced_frames):
                    # Frames keep queueing in the callback while this runs,
                    # so nothing said during the check is lost.
                    if not self.end_check(np.concatenate(voiced).astype("float32")):
                        limit, checked = self.silence_frames + self.hold_frames, True
            if loud < self.min_voiced_frames:
                continue              # room noise - do not hand it to Whisper
            yield np.concatenate(voiced).astype("float32")
