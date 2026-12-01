"""The second factor: a PIN only the owner knows. Rebuilt 2026-10-07.

The PIN is never stored. identity.json holds a random salt and a scrypt hash
(PBKDF2 if this Python's OpenSSL lacks scrypt), and verification compares in
constant time so response timing reveals nothing about how close a guess was.
"""

from __future__ import annotations

import hashlib
import hmac
import json
import os

from ..config import DATA_DIR

IDENTITY_PATH = DATA_DIR / "identity.json"
MIN_PIN = 4

_SCRYPT = {"n": 2 ** 14, "r": 8, "p": 1}
_PBKDF2_ROUNDS = 600_000


def _derive(pin: str, salt: bytes, kdf: str) -> bytes:
    if kdf == "scrypt":
        return hashlib.scrypt(pin.encode(), salt=salt, dklen=32, **_SCRYPT)
    return hashlib.pbkdf2_hmac("sha256", pin.encode(), salt, _PBKDF2_ROUNDS)


def _best_kdf() -> str:
    return "scrypt" if hasattr(hashlib, "scrypt") else "pbkdf2"


class Identity:
    def __init__(self, path=IDENTITY_PATH) -> None:
        self.path = path

    def is_enrolled(self) -> bool:
        return self.path.exists()

    def enroll_pin(self, pin: str) -> None:
        if len(pin) < MIN_PIN:
            raise ValueError(f"PIN must be at least {MIN_PIN} characters.")
        salt, kdf = os.urandom(16), _best_kdf()
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.path.write_text(json.dumps({
            "kdf": kdf, "salt": salt.hex(), "hash": _derive(pin, salt, kdf).hex(),
        }), encoding="utf-8")

    def verify_pin(self, pin: str | None) -> bool:
        if not pin or not self.is_enrolled():
            return False
        rec = json.loads(self.path.read_text(encoding="utf-8"))
        got = _derive(pin, bytes.fromhex(rec["salt"]), rec["kdf"])
        return hmac.compare_digest(got, bytes.fromhex(rec["hash"]))
