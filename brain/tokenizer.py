"""A character-level tokenizer, from scratch.

The simplest honest tokenizer: every distinct character in the training text
becomes one token. No external vocab, no BPE library — you can read the entire
mapping. It's perfect for learning and for small models; we can graduate to
subword (BPE) tokenization later when the model and data grow.
"""

from __future__ import annotations

import json
from pathlib import Path


class CharTokenizer:
    def __init__(self, chars: list[str]) -> None:
        self.chars = chars
        self.stoi = {c: i for i, c in enumerate(chars)}   # string -> int
        self.itos = {i: c for i, c in enumerate(chars)}   # int -> string

    @property
    def vocab_size(self) -> int:
        return len(self.chars)

    @classmethod
    def from_text(cls, text: str) -> "CharTokenizer":
        return cls(sorted(set(text)))

    def encode(self, s: str) -> list[int]:
        # Unknown characters are skipped (kept simple for a char model).
        return [self.stoi[c] for c in s if c in self.stoi]

    def decode(self, ids: list[int]) -> str:
        return "".join(self.itos[i] for i in ids)

    def save(self, path: str | Path) -> None:
        Path(path).write_text(json.dumps({"chars": self.chars}, ensure_ascii=False),
                              encoding="utf-8")

    @classmethod
    def load(cls, path: str | Path) -> "CharTokenizer":
        data = json.loads(Path(path).read_text(encoding="utf-8"))
        return cls(data["chars"])
