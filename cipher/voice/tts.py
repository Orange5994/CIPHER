"""Text-to-speech with Piper - a local neural voice, nothing leaves the laptop.

Voices live in models/piper/<name>.onnx (+ .onnx.json). Rebuilt 2026-10-07
around the recovered method list and say_stream design.
"""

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
timing = logging.getLogger("cipher.timing")     # file set up by the Assistant


def is_hindi(text: str) -> bool:
    """Mostly Devanagari? Decides which voice reads a reply."""
    letters = [c for c in text if c.isalpha()]
    dev = sum(1 for c in letters if "ऀ" <= c <= "ॿ")
    return bool(letters) and dev / len(letters) > 0.3


# Piper reads marks out loud: "**Bold**: see https://example.com/a/b?c=d" took
# 10 s to say ("asterisk asterisk ... h t t p s colon slash slash"), measured
# 2026-11-13. The persona asks for plain words; a 4B model still slips.
_LINK = re.compile(r"https?://(?:www\.)?([^/\s)]+)[^\s)]*")
_MARKS = re.compile(r"[*_`~|\\\[\]{}]+|(?<!\w)#+")      # "C#" keeps its sharp


def speakable(text: str) -> str:
    """The text as a person would read it aloud: no markdown, links by site."""
    text = _LINK.sub(r"\1", text)
    return " ".join(_MARKS.sub(" ", text).split())


def _load(voice: str):
    from piper import PiperVoice           # lazy: onnxruntime
    model = VOICES_DIR / f"{voice}.onnx"
    if not model.exists():
        raise FileNotFoundError(
            f"Piper voice not found: {model}. Download {voice}.onnx and "
            f"{voice}.onnx.json into {VOICES_DIR}.")
    return PiperVoice.load(str(model))


class Speaker:
    def __init__(self, voice: str = "en_US-amy-low", hindi: str = "") -> None:
        self.voice = _load(voice)
        # The voice for Hindi replies. The English voice cannot read
        # Devanagari, so without one a Hindi reply is shown, not spoken.
        self.hindi = _load(hindi) if hindi else None
        self.rate = self.voice.config.sample_rate
        self.speaking = threading.Event()      # read by the VAD gate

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
        """(float32 mono array, sample rate)."""
        import numpy as np
        data = self.to_wav_bytes(text)
        if not data:                        # Hindi with no Hindi voice: silence
            return np.zeros(1, dtype=np.float32), self.rate
        with wave.open(io.BytesIO(data), "rb") as w:
            pcm = np.frombuffer(w.readframes(w.getnframes()), dtype=np.int16)
            return pcm.astype(np.float32) / 32768.0, w.getframerate()

    def _play(self, audio, rate, stop_event=None) -> bool:
        """Play one clip. Returns False if interrupted by `stop_event`."""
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
        """Speak `text` aloud through the default output device."""
        audio, rate = self.to_audio(text)
        self._play(audio, rate, stop_event)

    def say_stream(self, chunks, stop_event=None) -> str:
        """Speak an iterable of text chunks, synthesizing ahead of playback.

        Piper takes ~2.4s to synthesize a 113-character reply and emits nothing
        until it is done, so speaking a reply in one piece means the owner sits
        through generation AND synthesis before hearing a sound. Here a worker
        thread synthesizes chunk N+1 while chunk N is playing, so the wait is
        only ever for the FIRST chunk.

        Returns everything that was actually spoken.
        """
        q: queue.Queue = queue.Queue(maxsize=3)
        spoken: list[str] = []
        clock = time.monotonic

        def produce() -> None:
            try:
                it = iter(chunks)
                while True:
                    t0 = clock()
                    chunk = next(it, None)          # waits for the model
                    if chunk is None:
                        break
                    if stop_event is not None and stop_event.is_set():
                        break
                    text = chunk.strip()
                    if not text:
                        continue
                    t1 = clock()
                    try:
                        # A piece that stops without punctuation is the first
                        # half of a sentence (see client.sentences). A comma
                        # keeps the voice up instead of dropping as if done.
                        audio, rate = self.to_audio(
                            text if text[-1] in ".!?।,;:…" else text + ",")
                    except Exception:
                        continue
                    q.put((text, audio, rate, t1 - t0, clock() - t1))
            finally:
                q.put(None)

        threading.Thread(target=produce, daemon=True).start()
        # ONE output stream for the whole reply (2026-11-01). sd.play() per
        # sentence opened a new device stream each time; the owner heard
        # "some words, a stop, then it starts again" although the model writes
        # 16x faster than speech and Piper synthesizes 6x faster (measured).
        # Re-opening the device is the remaining gap - worst on Bluetooth.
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
                # Silence before this sentence, and whose fault it was: the
                # model still writing it, or Piper still turning it into audio.
                timing.info("sentence %d: %d chars | model %.2fs | voice %.2fs | "
                            "plays %.1fs | silence before it %.2fs",
                            n, len(text), model_s, synth_s, len(audio) / rate,
                            clock() - t0)
                if out is None or out.samplerate != rate:   # Hindi voice may differ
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
                (out.abort if cut else out.stop)()      # stop() lets the tail play
                out.close()
            self.speaking.clear()
        return " ".join(spoken)

    @staticmethod
    def _write(out, audio, stop_event) -> bool:
        """Feed one clip in 50 ms blocks; False as soon as stop_event is set."""
        block = max(1, int(out.samplerate * 0.05))
        for i in range(0, len(audio), block):
            if stop_event is not None and stop_event.is_set():
                return False
            out.write(audio[i:i + block].reshape(-1, 1))   # blocks: real-time pace
        return True

    def save(self, text: str, path: str | Path) -> Path:
        p = Path(path)
        p.write_bytes(self.to_wav_bytes(text))
        return p
