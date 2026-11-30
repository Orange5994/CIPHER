from __future__ import annotations

import io
import logging
import queue
import re
import threading
import time
import wave
from pathlib import Path

from ..config import PROJECT_ROOT

VOICES_DIR = PROJECT_ROOT / "models" / "piper"
timing = logging.getLogger("cipher.timing")


def is_hindi(text: str) -> bool:
    letters = [c for c in text if c.isalpha()]
    dev = sum(1 for c in letters if "ऀ" <= c <= "ॿ")
    return bool(letters) and dev / len(letters) > 0.3


_LINK = re.compile(r"https?://(?:www\.)?([^/\s)]+)[^\s)]*")
_MARKS = re.compile(r"[*_`~|\\\[\]{}]+|(?<!\w)#+")


def speakable(text: str) -> str:
    text = _LINK.sub(r"\1", text)
    return " ".join(_MARKS.sub(" ", text).split())


def _load(voice: str):
    from piper import PiperVoice
    model = VOICES_DIR / f"{voice}.onnx"
    if not model.exists():
        raise FileNotFoundError(
            f"Piper voice not found: {model}. Download {voice}.onnx and "
            f"{voice}.onnx.json into {VOICES_DIR}.")
    return PiperVoice.load(str(model))


class Speaker:
    def __init__(self, voice: str = "en_US-amy-low", hindi: str = "") -> None:
        self.voice = _load(voice)
        self.hindi = _load(hindi) if hindi else None
        self.rate = self.voice.config.sample_rate
        self.speaking = threading.Event()

    def to_wav_bytes(self, text: str) -> bytes:
        text = speakable(text)
        if not text:
            return b""
        voice = self.voice
        if is_hindi(text):
            if self.hindi is None:
                return b""
            voice = self.hindi
        buf = io.BytesIO()
        with wave.open(buf, "wb") as w:
            voice.synthesize_wav(text, w)
        return buf.getvalue()

    def to_audio(self, text: str):
        import numpy as np
        data = self.to_wav_bytes(text)
        if not data:
            return np.zeros(1, dtype=np.float32), self.rate
        with wave.open(io.BytesIO(data), "rb") as w:
            pcm = np.frombuffer(w.readframes(w.getnframes()), dtype=np.int16)
            return pcm.astype(np.float32) / 32768.0, w.getframerate()

    def _play(self, audio, rate, stop_event=None) -> bool:
        import sounddevice as sd
        self.speaking.set()
        try:
            sd.play(audio, rate)
            step = 0.05
            remaining = len(audio) / rate
            while remaining > 0:
                if stop_event is not None and stop_event.is_set():
                    sd.stop()
                    return False
                sd.sleep(int(step * 1000))
                remaining -= step
            sd.wait()
            return True
        finally:
            self.speaking.clear()

    def say(self, text: str, stop_event=None) -> None:
        audio, rate = self.to_audio(text)
        self._play(audio, rate, stop_event)

    def say_stream(self, chunks, stop_event=None) -> str:
        q: queue.Queue = queue.Queue(maxsize=3)
        spoken: list[str] = []
        clock = time.monotonic

        def produce() -> None:
            try:
                it = iter(chunks)
                while True:
                    t0 = clock()
                    chunk = next(it, None)
                    if chunk is None:
                        break
                    if stop_event is not None and stop_event.is_set():
                        break
                    text = chunk.strip()
                    if not text:
                        continue
                    t1 = clock()
                    try:
                        audio, rate = self.to_audio(
                            text if text[-1] in ".!?।,;:…" else text + ",")
                    except Exception:
                        continue
                    q.put((text, audio, rate, t1 - t0, clock() - t1))
            finally:
                q.put(None)

        threading.Thread(target=produce, daemon=True).start()
        import sounddevice as sd
        out = None
        cut = False
        n = 0
        self.speaking.set()
        try:
            while True:
                t0 = clock()
                item = q.get()
                if item is None:
                    break
                text, audio, rate, model_s, synth_s = item
                n += 1
                timing.info("sentence %d: %d chars | model %.2fs | voice %.2fs | "
                            "plays %.1fs | silence before it %.2fs",
                            n, len(text), model_s, synth_s, len(audio) / rate,
                            clock() - t0)
                if out is None or out.samplerate != rate:
                    if out is not None:
                        out.stop()
                        out.close()
                    out = sd.OutputStream(samplerate=rate, channels=1, dtype="float32")
                    out.start()
                if not self._write(out, audio, stop_event):
                    timing.info("sentence %d: cut off (interrupt/stop)", n)
                    cut = True
                    break
                spoken.append(text)
        finally:
            if out is not None:
                (out.abort if cut else out.stop)()
                out.close()
            self.speaking.clear()
        return " ".join(spoken)

    @staticmethod
    def _write(out, audio, stop_event) -> bool:
        block = max(1, int(out.samplerate * 0.05))
        for i in range(0, len(audio), block):
            if stop_event is not None and stop_event.is_set():
                return False
            out.write(audio[i:i + block].reshape(-1, 1))
        return True

    def save(self, text: str, path: str | Path) -> Path:
        p = Path(path)
        p.write_bytes(self.to_wav_bytes(text))
        return p
