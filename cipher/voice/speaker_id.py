"""Owner voice lock: a Resemblyzer voiceprint and a cosine-similarity check.

CONVENIENCE-GRADE BY DESIGN. A recording of the owner can pass it. It keeps
other people in the room from commanding the laptop; the typed PIN is what
protects anything destructive. Same speaker scores ~0.65-0.85, short commands
at the low end - see config.voice_threshold.

The voiceprint keeps one embedding PER enrollment sample (2-D), not their
average: comparing against each sample separately is more forgiving of a
short command, and it lets suggest_threshold measure how consistent the owner
actually is. A 1-D (averaged) print from older enrollments still works.
Rebuilt 2026-10-07.
"""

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
            from resemblyzer import VoiceEncoder     # lazy: torch
            self._encoder = VoiceEncoder("cpu", verbose=False)
        return self._encoder

    def _embed(self, audio):
        import numpy as np
        enc = self._enc()       # installs the webrtcvad stub BEFORE resemblyzer.audio loads
        from resemblyzer.audio import normalize_volume
        from resemblyzer.hparams import audio_norm_target_dBFS
        # Not preprocess_wav (2026-11-30): its trim_long_silences CALLS webrtcvad,
        # which is a stub here, so enrolment crashed. The audio is already 16 kHz
        # (no resample) and the VAD already cut the silences; only the volume
        # normalisation is left, and that is plain numpy.
        wav = normalize_volume(np.asarray(audio, dtype=np.float32),
                               audio_norm_target_dBFS, increase_only=True)
        return enc.embed_utterance(wav)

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
        """Similarity to the owner, 0..1 (embeddings are L2-normalised)."""
        import numpy as np
        ref = self._reference()
        if ref is None:
            return 0.0
        e = self._embed(audio)
        if ref.ndim == 1:                 # a print enrolled by the old averaging
            return float(np.dot(ref, e) / np.linalg.norm(ref))
        # Mean of the best two: one lucky sample can't carry an impostor, and
        # one bad sample can't sink the owner.
        sims = np.sort(ref @ e)[::-1]
        return float(sims[:2].mean())

    def verify(self, audio) -> tuple[bool, float]:
        s = self.score(audio)
        return s >= self.threshold, s

    def suggest_threshold(self, floor: float = 0.45, ceiling: float = 0.65,
                          margin: float = 0.08) -> float | None:
        """A threshold just under how similar the owner is to THEMSELVES.

        Leave-one-out over the enrolled samples. None when there is too little
        to measure from (fewer than 3 samples, or a legacy averaged print).
        """
        import numpy as np
        ref = self._reference()
        if ref is None or ref.ndim == 1 or len(ref) < 3:
            return None
        sims = ref @ ref.T
        loo = [np.sort(np.delete(sims[i], i))[::-1][:2].mean() for i in range(len(ref))]
        return float(min(max(min(loo) - margin, floor), ceiling))
