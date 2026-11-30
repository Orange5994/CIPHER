from __future__ import annotations

import base64
import io
import json
import os
import shutil
import tarfile
from pathlib import Path

from ..config import DATA_DIR

VAULT_META = DATA_DIR / "vault.meta.json"
VAULT_ENC = DATA_DIR / "vault.enc"
_CANARY = b"kanu-vault-ok"

SENSITIVE = ["identity.json", "audit.log.jsonl", "audit", "scopes.json",
             "voiceprint.npy", "config.json", "library"]

_SCRYPT_N, _SCRYPT_R, _SCRYPT_P = 2 ** 15, 8, 1


def _derive_key(passphrase: str, salt: bytes) -> bytes:
    from cryptography.hazmat.primitives.kdf.scrypt import Scrypt

    kdf = Scrypt(salt=salt, length=32, n=_SCRYPT_N, r=_SCRYPT_R, p=_SCRYPT_P)
    return base64.urlsafe_b64encode(kdf.derive(passphrase.encode("utf-8")))


def _fernet(passphrase: str, salt: bytes):
    from cryptography.fernet import Fernet
    return Fernet(_derive_key(passphrase, salt))


def _salt() -> bytes:
    return bytes.fromhex(json.loads(VAULT_META.read_text(encoding="utf-8"))["salt"])


def is_initialized() -> bool:
    return VAULT_META.exists()


def is_locked() -> bool:
    return VAULT_ENC.exists()


def init(passphrase: str) -> None:
    if is_initialized():
        raise RuntimeError("Vault already initialized.")
    if len(passphrase) < 8:
        raise ValueError("Passphrase must be at least 8 characters.")
    salt = os.urandom(16)
    canary = _fernet(passphrase, salt).encrypt(_CANARY).decode()
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    VAULT_META.write_text(json.dumps({"salt": salt.hex(), "canary": canary}),
                          encoding="utf-8")


def verify(passphrase: str) -> bool:
    from cryptography.fernet import InvalidToken
    if not is_initialized():
        return False
    meta = json.loads(VAULT_META.read_text(encoding="utf-8"))
    try:
        return _fernet(passphrase, bytes.fromhex(meta["salt"])).decrypt(
            meta["canary"].encode()) == _CANARY
    except InvalidToken:
        return False


def _tar_paths(paths: list[Path], base: Path) -> bytes:
    buf = io.BytesIO()
    with tarfile.open(fileobj=buf, mode="w:gz") as tar:
        for p in paths:
            tar.add(p, arcname=str(p.relative_to(base)))
    return buf.getvalue()


def _untar(blob: bytes, dest: Path) -> list[str]:
    dest = dest.resolve()
    names = []
    with tarfile.open(fileobj=io.BytesIO(blob), mode="r:gz") as tar:
        for m in tar.getmembers():
            target = (dest / m.name).resolve()
            if not target.is_relative_to(dest) or m.issym() or m.islnk():
                raise ValueError(f"Refusing unsafe archive member: {m.name}")
        tar.extractall(dest, filter="data")
        names = tar.getnames()
    return names


def lock(passphrase: str) -> int:
    if not verify(passphrase):
        raise ValueError("Wrong passphrase.")
    if is_locked():
        raise RuntimeError("Already locked.")
    paths = [DATA_DIR / name for name in SENSITIVE]
    present = [p for p in paths if p.exists()]
    if not present:
        raise RuntimeError("Nothing to lock yet.")
    blob = _fernet(passphrase, _salt()).encrypt(_tar_paths(present, DATA_DIR))
    VAULT_ENC.write_bytes(blob)
    for p in present:
        shutil.rmtree(p) if p.is_dir() else p.unlink()
    return len(present)


def unlock(passphrase: str) -> int:
    from cryptography.fernet import InvalidToken
    if not is_locked():
        raise RuntimeError("Not locked.")
    try:
        raw = _fernet(passphrase, _salt()).decrypt(VAULT_ENC.read_bytes())
    except InvalidToken:
        raise ValueError("Wrong passphrase.") from None
    names = _untar(raw, DATA_DIR)
    VAULT_ENC.unlink()
    return len(names)


_BACKUP_MAGIC = b"KANU1\n"


def backup(passphrase: str, out_path: str) -> str:
    if len(passphrase) < 8:
        raise ValueError("Passphrase must be at least 8 characters.")
    present = [DATA_DIR / n for n in SENSITIVE if (DATA_DIR / n).exists()]
    if is_locked():
        present.append(VAULT_ENC)
    if VAULT_META.exists():
        present.append(VAULT_META)
    if not present:
        raise RuntimeError("Nothing to back up yet.")
    salt = os.urandom(16)
    blob = _fernet(passphrase, salt).encrypt(_tar_paths(present, DATA_DIR))
    out = Path(out_path)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_bytes(_BACKUP_MAGIC + salt + blob)
    return str(out)


def restore(passphrase: str, in_path: str) -> list[str]:
    from cryptography.fernet import InvalidToken
    data = Path(in_path).read_bytes()
    if not data.startswith(_BACKUP_MAGIC):
        raise ValueError("Not a CIPHER backup file.")
    rest = data[len(_BACKUP_MAGIC):]
    try:
        raw = _fernet(passphrase, rest[:16]).decrypt(rest[16:])
    except InvalidToken:
        raise ValueError("Wrong passphrase.") from None
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    return _untar(raw, DATA_DIR)
