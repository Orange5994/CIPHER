from __future__ import annotations

from pathlib import Path

SAMPLE_RATE = 16_000


def _offline() -> bool:
    from .. import OFFLINE
    return OFFLINE


def _cuda_dll_dir() -> Path | None:
    from ..chat.server import LLAMA_DIR

    if not LLAMA_DIR.exists():
        return None
    hit = next(LLAMA_DIR.rglob("cublas64_12.dll"), None)
    return hit.parent if hit else None


def _trusted(seg) -> bool:
    if getattr(seg, "compression_ratio", 0.0) > 2.4:
        return False
    if getattr(seg, "avg_logprob", 0.0) < -1.0:
        return False
    if getattr(seg, "no_speech_prob", 0.0) > 0.6:
        return False
    return True


class Transcriber:
    def __init__(self, model: str = "base.en", hotwords: str | None = None,
                 initial_prompt: str | None = None, device: str = "auto",
                 languages: list[str] | None = None) -> None:
        self.languages = list(languages or ["en"])
        self.last_language = self.languages[0]
        from ._compat import install_av_stub
        install_av_stub()

        self.model_name = model
        self.hotwords = hotwords
        self.initial_prompt = initial_prompt
        self.gpu_error: str | None = None

        self._model = None
        self.device = "cpu"
        if device != "cpu":
            try:
                self._model = self._load_gpu(model)
                self.device = "cuda"
            except Exception as e:
                self.gpu_error = f"{type(e).__name__}: {e}"[:200]
        if self._model is None:
            from faster_whisper import WhisperModel
            self._model = WhisperModel(model, device="cpu", compute_type="int8",
                                       local_files_only=_offline())

    @staticmethod
    def _load_gpu(model: str):
        import os

        import numpy as np
        from faster_whisper import WhisperModel

        dll_dir = _cuda_dll_dir()
        if dll_dir is not None:
            d = str(dll_dir)
            if d not in os.environ.get("PATH", "").split(os.pathsep):
                os.environ["PATH"] = d + os.pathsep + os.environ.get("PATH", "")
        m = WhisperModel(model, device="cuda", compute_type="int8_float16",
                         local_files_only=_offline())
        segments, _ = m.transcribe(np.zeros(SAMPLE_RATE, dtype="float32"),
                                   language="en", beam_size=1,
                                   without_timestamps=True)
        list(segments)
        return m

    def record(self, seconds: float = 5.0):
        import numpy as np
        import sounddevice as sd

        frames = int(seconds * SAMPLE_RATE)
        audio = sd.rec(frames, samplerate=SAMPLE_RATE, channels=1, dtype="float32")
        sd.wait()
        return np.squeeze(audio)

    def _kwargs(self) -> dict:
        kw = {
            "language": "en",
            "beam_size": 5,
            "without_timestamps": True,
            "condition_on_previous_text": False,
        }
        if self.hotwords:
            kw["hotwords"] = self.hotwords
        if self.initial_prompt:
            kw["initial_prompt"] = self.initial_prompt
        return kw

    def transcribe_audio(self, audio) -> str:
        kw = self._kwargs()
        lang = self._pick_language(audio)
        self.last_language = lang
        if lang != "en":
            kw.pop("initial_prompt", None)
            kw.pop("hotwords", None)
        kw["language"] = lang
        segments, _info = self._model.transcribe(audio, **kw)
        return " ".join(s.text.strip() for s in segments if _trusted(s)).strip()

    def _pick_language(self, audio) -> str:
        langs = self.languages
        if len(langs) < 2 or self.model_name.endswith(".en"):
            return langs[0] if langs else "en"
        try:
            _, _, probs = self._model.detect_language(audio)
        except Exception:
            return langs[0]
        scores = dict(probs)
        if "hi" in langs and "ur" not in langs:
            scores["hi"] = scores.get("hi", 0.0) + scores.get("ur", 0.0)
        return max(langs, key=lambda l: scores.get(l, 0.0))

    def transcribe_file(self, path: str | Path) -> str:
        import numpy as np
        import soundfile as sf

        audio, sr = sf.read(str(path), dtype="float32")
        if audio.ndim > 1:
            audio = audio.mean(axis=1)
        if sr != 16_000:
            tgt = int(len(audio) * 16_000 / sr)
            audio = np.interp(np.linspace(0, len(audio), tgt, endpoint=False),
                              np.arange(len(audio)), audio).astype("float32")
        return self.transcribe_audio(audio)

    def listen(self, seconds: float = 5.0) -> str:
        return self.transcribe_audio(self.record(seconds))
