from __future__ import annotations

import collections
import logging
import math
import queue
import threading

SAMPLE_RATE = 16_000
FRAME_MS = 30
FRAME_LEN = SAMPLE_RATE * FRAME_MS // 1000
timing = logging.getLogger("cipher.timing")


def _rms(frame) -> float:
    import numpy as np

    if len(frame) == 0:
        return 0.0
    return float(np.sqrt(np.mean(np.square(frame, dtype="float64")) + 1e-12))


class _Halted(Exception):
    pass


class _FrameQueue(queue.Queue):

    halt = None

    def read(self, n: int):
        while True:
            try:
                return self.get(timeout=0.1), False
            except queue.Empty:
                if self.halt is not None and self.halt.is_set():
                    raise _Halted


class VoiceActivityDetector:
    def __init__(
        self,
        start_frames: int = 3,
        silence_ms: int = 700,
        max_ms: int = 15_000,
        margin: float = 3.0,
        preroll_ms: int = 400,
        min_voiced_ms: int = 200,
        gate=None,
        device=None,
        barge_factor: float = 0.0,
        on_barge=None,
        end_check=None,
        hold_ms: int = 2000,
    ) -> None:
        self.barge_factor = barge_factor
        self.end_check = end_check
        self.hold_frames = hold_ms // FRAME_MS
        self.on_barge = on_barge
        self.start_frames = start_frames
        self.silence_frames = silence_ms // FRAME_MS
        self.max_frames = max_ms // FRAME_MS
        self.margin = margin
        self.preroll_frames = max(start_frames, preroll_ms // FRAME_MS)
        self.min_voiced_frames = max(1, min_voiced_ms // FRAME_MS)
        self.gate = gate
        self.device = device
        self.threshold = 0.0
        self.halt = threading.Event()

    def _calibrate(self, stream, seconds: float = 0.6) -> None:
        import numpy as np

        n = int(seconds * 1000 // FRAME_MS)
        levels = []
        for _ in range(max(n, 5)):
            data, _ = stream.read(FRAME_LEN)
            levels.append(_rms(np.squeeze(data)))
        floor = sorted(levels)[len(levels) // 2]
        self.threshold = max(floor * self.margin, 0.010)

    def utterances(self):
        import numpy as np
        import sounddevice as sd

        q = _FrameQueue()
        q.halt = self.halt
        recent = collections.deque(maxlen=self.preroll_frames + 12)
        st = {"barged": False, "run": 0, "was_gated": False,
              "peak": 0.0, "bar": 0.0, "best": 0}
        need = 6
        warmup = 25
        echo = collections.deque(maxlen=200)

        def callback(indata, frames, time_info, status) -> None:
            frame = indata[:, 0].copy()
            gated = bool(self.gate and self.gate())
            if gated and not st["was_gated"]:
                st["barged"], st["run"] = False, 0
                st["peak"], st["bar"], st["best"] = 0.0, 0.0, 0
                recent.clear()
            if st["was_gated"] and not gated and st["bar"]:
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
            level = _rms(frame)
            base = sorted(echo)[int(len(echo) * 0.8)] if len(echo) >= warmup else 0.0
            bar = base * self.barge_factor
            loud = base >= 0.012 and level > bar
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
                return

    def _drain(self, stream) -> None:
        while getattr(stream, "read_available", 0) >= FRAME_LEN:
            stream.read(FRAME_LEN)

    def _read_frame(self, stream):
        import numpy as np

        if isinstance(stream, _FrameQueue):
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
        import numpy as np

        preroll = collections.deque(maxlen=self.preroll_frames)
        while True:
            voiced: list = []
            loud = 0
            loud_run = 0
            while loud_run < self.start_frames:
                frame = self._read_frame(stream)
                preroll.append(frame)
                loud_run = loud_run + 1 if _rms(frame) > self.threshold else 0
            voiced.extend(preroll)
            loud += loud_run
            quiet_run = 0
            limit = self.silence_frames
            checked = False
            while quiet_run < limit and len(voiced) < self.max_frames:
                frame = self._read_frame(stream)
                voiced.append(frame)
                if _rms(frame) > self.threshold:
                    quiet_run = 0
                    loud += 1
                    if checked:
                        limit, checked = self.silence_frames, False
                else:
                    quiet_run += 1
                if (quiet_run == self.silence_frames and not checked
                        and self.end_check is not None
                        and loud >= self.min_voiced_frames):
                    if not self.end_check(np.concatenate(voiced).astype("float32")):
                        limit, checked = self.silence_frames + self.hold_frames, True
            if loud < self.min_voiced_frames:
                continue
            yield np.concatenate(voiced).astype("float32")
