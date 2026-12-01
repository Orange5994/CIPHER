"""Speech-to-text using faster-whisper (local, offline).

Records from the microphone (push-to-talk style: a fixed window, or until you
stop it) and transcribes to text. The Whisper model is loaded once and reused.
"""

from __future__ import annotations

from pathlib import Path

SAMPLE_RATE = 16_000  # Whisper expects 16 kHz mono


def _offline() -> bool:
    """True when the model must be resolved from the local cache ONLY.

    Without this, huggingface_hub re-validates the cached weights against
    huggingface.co on every load - a real outbound TLS connection, measured,
    with airplane_mode ON. `local_files_only` is what actually stops it; the
    environment variables set in cipher/__init__ are the belt to this braces.
    """
    from .. import OFFLINE
    return OFFLINE


def _cuda_dll_dir() -> Path | None:
    """The folder holding cuBLAS for CUDA 12, or None.

    Whisper's engine (CTranslate2) sees the GPU on its own but cannot find
    cuBLAS, and dies on the first transcription with "cublas64_12.dll is not
    found or cannot be loaded". The chat server's llama.cpp build already ships
    those DLLs, so borrow them rather than download a second copy.
    """
    from ..chat.server import LLAMA_DIR

    if not LLAMA_DIR.exists():
        return None
    hit = next(LLAMA_DIR.rglob("cublas64_12.dll"), None)
    return hit.parent if hit else None


def _trusted(seg) -> bool:
    """Drop segments Whisper itself flags as guesswork (2026-10-17).

    On noise, a video playing, or speech it cannot make out, Whisper invents
    fluent sentences, often repeating them ("a lot of stuff, ... a lot of
    stuff"). Each segment carries the evidence: a high compression ratio means
    repetition, a low average log-prob means low confidence, and a high
    no-speech probability means it doubts anyone spoke. These are faster-
    whisper's own default fallback thresholds.
    """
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
        install_av_stub()  # bypass PyAV if its DLL is blocked/missing

        self.model_name = model
        # Bias recognition toward the assistant's (invented) name so the wake
        # word is heard consistently instead of guessed as a real name.
        self.hotwords = hotwords
        self.initial_prompt = initial_prompt
        # Why the GPU wasn't used, if it wasn't. Callers print it: a quiet fall
        # back to a 7x slower path just looks like CIPHER got sluggish.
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
            from faster_whisper import WhisperModel  # lazy import
            # int8 on CPU is fast and light; good enough for commands.
            self._model = WhisperModel(model, device="cpu", compute_type="int8",
                                       local_files_only=_offline())

    @staticmethod
    def _load_gpu(model: str):
        """Load onto the GPU and PROVE it works, or raise.

        Measured 2026-09-15 on the RTX 3050, tiny.en, 12 Piper-spoken commands:
        170 ms per command against 1195 ms on the CPU, identical transcripts,
        163 MB of VRAM. Loading alone proves nothing - the missing-DLL failure
        only shows up on the first encode, and the run loop's warm-up swallows
        exceptions. So encode a second of silence HERE, where a failure can
        still fall back to the CPU instead of breaking every later command.
        """
        import os

        import numpy as np
        from faster_whisper import WhisperModel

        dll_dir = _cuda_dll_dir()
        if dll_dir is not None:
            # CTranslate2 loads cuBLAS lazily by name, which searches PATH.
            d = str(dll_dir)
            if d not in os.environ.get("PATH", "").split(os.pathsep):
                os.environ["PATH"] = d + os.pathsep + os.environ.get("PATH", "")
        m = WhisperModel(model, device="cuda", compute_type="int8_float16",
                         local_files_only=_offline())
        segments, _ = m.transcribe(np.zeros(SAMPLE_RATE, dtype="float32"),
                                   language="en", beam_size=1,
                                   without_timestamps=True)
        list(segments)          # the generator is lazy; this forces the encode
        return m

    def record(self, seconds: float = 5.0):
        """Record `seconds` of mono 16 kHz audio and return a float32 array."""
        import numpy as np
        import sounddevice as sd

        frames = int(seconds * SAMPLE_RATE)
        audio = sd.rec(frames, samplerate=SAMPLE_RATE, channels=1, dtype="float32")
        sd.wait()
        return np.squeeze(audio)

    def _kwargs(self) -> dict:
        # Commands are short and self-contained, so the expensive decoding
        # options buy nothing here: a beam search over 5 candidates, timestamp
        # tokens and carrying context between utterances all cost time on every
        # single thing you say.
        kw = {
            "language": "en",
            # 5 since 2026-10-17: the owner asked for the best accuracy, and on
            # the GPU the beam costs ~0.2 s - worth it for fewer mishearings.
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
            # The hint text is English command vocabulary: for Hindi it only
            # pulls the transcript toward English (or translates it).
            kw.pop("initial_prompt", None)
            kw.pop("hotwords", None)
        kw["language"] = lang
        segments, _info = self._model.transcribe(audio, **kw)
        return " ".join(s.text.strip() for s in segments if _trusted(s)).strip()

    def _pick_language(self, audio) -> str:
        """The most likely of `self.languages` for this utterance.

        Restricted to the owner's languages (default English + Hindi): open
        auto-detect labels a short English phrase Welsh or Urdu now and then.
        A model without detection (*.en) is English only. Costs one extra
        encoder pass, ~0.1 s on the GPU.
        """
        langs = self.languages
        if len(langs) < 2 or self.model_name.endswith(".en"):
            return langs[0] if langs else "en"
        try:
            _, _, probs = self._model.detect_language(audio)
        except Exception:
            return langs[0]
        scores = dict(probs)
        # Spoken Hindi and Urdu are one language to the ear; Whisper splits
        # Hindi speech between them (measured: hi 0.58 / ur 0.24 on 1.5 s).
        # Split, the Hindi share could lose to English; English speech scores
        # ur ~0, so counting them together moves no English utterance.
        if "hi" in langs and "ur" not in langs:
            scores["hi"] = scores.get("hi", 0.0) + scores.get("ur", 0.0)
        return max(langs, key=lambda l: scores.get(l, 0.0))

    def transcribe_file(self, path: str | Path) -> str:
        # Decode via soundfile (not PyAV), then reuse the array path.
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
        """Record from the mic for `seconds` and return the transcript."""
        return self.transcribe_audio(self.record(seconds))
