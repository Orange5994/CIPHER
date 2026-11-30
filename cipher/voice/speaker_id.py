from __future__ import annotations

from ..config import DATA_DIR

VOICEPRINT = DATA_DIR / "voiceprint.npy"
RATE = 16000


class SpeakerVerifier:
    def __init__(self, threshold: float = 0.55, path=VOICEPRINT) -> None:
        self.threshold = threshold
        self.path = path
        self._encoder = None
        self._ref = None

    def _enc(self):
        if self._encoder is None:
            from ._compat import install_webrtcvad_stub
            install_webrtcvad_stub()
            from resemblyzer import VoiceEncoder
            self._encoder = VoiceEncoder("cpu", verbose=False)
        return self._encoder

    def _embed(self, audio):
        import numpy as np
        from resemblyzer import preprocess_wav
        wav = preprocess_wav(np.asarray(audio, dtype=np.float32), source_sr=RATE)
        return self._enc().embed_utterance(wav)

    def is_enrolled(self) -> bool:
        return self.path.exists()

    def _reference(self):
        import numpy as np
        if self._ref is None and self.is_enrolled():
            self._ref = np.load(self.path)
        return self._ref

    def enroll(self, samples: list) -> None:
        import numpy as np
        embs = np.stack([self._embed(s) for s in samples])
        self.path.parent.mkdir(parents=True, exist_ok=True)
        np.save(self.path, embs)
        self._ref = embs

    def score(self, audio) -> float:
        import numpy as np
        ref = self._reference()
        if ref is None:
            return 0.0
        e = self._embed(audio)
        if ref.ndim == 1:
            return float(np.dot(ref, e) / np.linalg.norm(ref))
        sims = np.sort(ref @ e)[::-1]
        return float(sims[:2].mean())

    def verify(self, audio) -> tuple[bool, float]:
        s = self.score(audio)
        return s >= self.threshold, s

    def suggest_threshold(self, floor: float = 0.45, ceiling: float = 0.65,
                          margin: float = 0.08) -> float | None:
        import numpy as np
        ref = self._reference()
        if ref is None or ref.ndim == 1 or len(ref) < 3:
            return None
        sims = ref @ ref.T
        loo = [np.sort(np.delete(sims[i], i))[::-1][:2].mean() for i in range(len(ref))]
        return float(min(max(min(loo) - margin, floor), ceiling))
