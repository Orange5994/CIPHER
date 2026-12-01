"""Wake-word detection for the name "CIPHER".

openWakeWord ships pretrained models for words like "hey jarvis" / "alexa", but
not for "cipher", and training a custom model is a separate pipeline. So we spot
the wake word from the speech-to-text transcript instead: every captured phrase
is transcribed, and if it contains CIPHER (or a close phonetic variant Whisper
tends to produce), we treat the rest as the command.

This trades a little CPU (STT runs per utterance, gated by the VAD) for zero
training and an exact match on your chosen name. Swap in openWakeWord later for
an always-on, lower-power trigger if you want.

NOTE (renamed from "CIPHER", 2026-09-16): the name is now an ORDINARY ENGLISH
WORD, which inverts the old problem. "CIPHER" was invented, so Whisper mangled it
and the variant list below had to be long; "cipher" comes back spelled
correctly, so the list is short. What it costs instead is the opposite risk -
real words that sound alike, and the word genuinely occurring in speech. Hence
_NOT_THE_NAME below, which the old invented name never needed.
"""

from __future__ import annotations

import difflib
import re

# Spellings Whisper emits for "cipher". Short by design: a real dictionary word
# needs far less phonetic slack than an invented one did.
_VARIANTS = {
    "cipher", "cypher", "sipher", "sypher", "syfer", "siphor",
    # 2026-10-16: renamed to "Kanishka". An invented name again, so Whisper
    # mangles it; these are its likely spellings (two-word "kani shka" is
    # caught by the pair join below, the rest by the fuzzy fallback).
    "kanishka", "kanishk", "kanishqa", "kanishika", "kaneshka", "kenishka",
    "canishka", "conishka", "kanushka", "kaniska",
}

# Words close enough to trip the fuzzy fallback below (measured: all >= 0.82)
# but which are NOT the name. "decipher" is the dangerous one - it contains the
# name, it is ordinary speech for this owner ("decipher that log"), and without
# this it would wake and hand the router the leftover fragment.
_NOT_THE_NAME = {
    "decipher", "deciphers", "deciphered", "deciphering",
    "sniper", "snipers", "sipper", "sippers",
}

# Renderings that are also ordinary English, counted only at the START or END of
# an utterance. Empty for "cipher": the name itself has to match mid-phrase too,
# because "hey cipher open notepad" puts it at index 1 - not an edge.
_WEAK_VARIANTS: set[str] = set()

# Said as two words, Whisper writes two tokens ("sy fer"), which no single-token
# check can ever match. Adjacent pairs are joined and tested too.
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
            return False        # sounds like it, measured >= 0.82, isn't it
        if token in self.variants:
            return True
        # Fuzzy fallback for near-misses ("siphr", "cyphur", ...). Require length
        # >= 4 so short everyday words ("sip", "cy", "fer") never trigger.
        if len(token) < 4:
            return False
        best = max(
            (difflib.SequenceMatcher(None, token, v).ratio() for v in self.variants),
            default=0.0,
        )
        return best >= self.threshold

    def detect(self, text: str) -> tuple[bool, str]:
        """Return (woke, command_text).

        The name may appear ANYWHERE in the phrase, so "CIPHER, open notepad",
        "hey CIPHER", and "how's it going, CIPHER" all wake it. Only the name itself
        is removed - the rest of the phrase comes back VERBATIM, with its
        original case, digits and punctuation.

        That last part is not cosmetic. Rebuilding the command out of [a-z]
        tokens silently deleted every argument that mattered: "scan
        192.168.1.50" arrived as "scan", "set the brightness to 30" lost the 30,
        and dictation was force-lowercased.

        A token containing a path or URL separator is never treated as the name.
        This project lives at R:/BUSINNESS/CIPHER, so "list R:/BUSINNESS/CIPHER" has
        the wake word sitting inside the very path being asked about - removing
        it there would corrupt the command.
        """
        parts = text.split()

        def core(j: int) -> str | None:
            part = parts[j]
            if any(sep in part for sep in ("/", "\\", ":")):
                return None                  # a path or URL, not the spoken name
            return part.strip(".,!?;:'\"-").lower()

        # Single token first, then adjacent pairs ("ka new" -> "kanew").
        for span in range(1, _MAX_JOIN + 1):
            for i in range(len(parts) - span + 1):
                pieces = [core(j) for j in range(i, i + span)]
                if any(c is None for c in pieces):
                    continue
                token = "".join(pieces)
                at_edge = (i == 0) or (i + span == len(parts))
                if token in _WEAK_VARIANTS:
                    if not at_edge:
                        continue            # an ordinary word used mid-sentence
                elif not self._matches(token):
                    continue
                # Tidy the punctuation the removed name left behind
                # ("how's it going, cipher" -> "how's it going"), but leave a
                # trailing "." alone: it may belong to a filename.
                remainder = " ".join(parts[:i] + parts[i + span:])
                return True, (remainder.strip().lstrip(",.;:!? ")
                              .rstrip(" ,;").strip())
        return False, ""
