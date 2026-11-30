from __future__ import annotations

import difflib
import re

_VARIANTS = {
    "cipher", "cypher", "sipher", "sypher", "syfer", "siphor",
    "kanishka", "kanishk", "kanishqa", "kanishika", "kaneshka", "kenishka",
    "canishka", "conishka", "kanushka", "kaniska",
}

_NOT_THE_NAME = {
    "decipher", "deciphers", "deciphered", "deciphering",
    "sniper", "snipers", "sipper", "sippers",
}

_WEAK_VARIANTS: set[str] = set()

_MAX_JOIN = 2

_WORD_RE = re.compile(r"[a-z']+")


def _tokens(text: str) -> list[str]:
    return _WORD_RE.findall(text.lower())


class WakeWord:
    def __init__(self, name: str = "cipher", threshold: float = 0.82) -> None:
        self.name = name.lower()
        self.threshold = threshold
        self.variants = _VARIANTS | {self.name}

    def _matches(self, token: str) -> bool:
        if token in _NOT_THE_NAME:
            return False
        if token in self.variants:
            return True
        if len(token) < 4:
            return False
        best = max(
            (difflib.SequenceMatcher(None, token, v).ratio() for v in self.variants),
            default=0.0,
        )
        return best >= self.threshold

    def detect(self, text: str) -> tuple[bool, str]:
        parts = text.split()

        def core(j: int) -> str | None:
            part = parts[j]
            if any(sep in part for sep in ("/", "\\", ":")):
                return None
            return part.strip(".,!?;:'\"-").lower()

        for span in range(1, _MAX_JOIN + 1):
            for i in range(len(parts) - span + 1):
                pieces = [core(j) for j in range(i, i + span)]
                if any(c is None for c in pieces):
                    continue
                token = "".join(pieces)
                at_edge = (i == 0) or (i + span == len(parts))
                if token in _WEAK_VARIANTS:
                    if not at_edge:
                        continue
                elif not self._matches(token):
                    continue
                remainder = " ".join(parts[:i] + parts[i + span:])
                return True, (remainder.strip().lstrip(",.;:!? ")
                              .rstrip(" ,;").strip())
        return False, ""
