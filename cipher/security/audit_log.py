from __future__ import annotations

import hashlib
import json
from datetime import date, datetime, timezone
from pathlib import Path

from ..config import AUDIT_DIR, AUDIT_LOG_PATH

_GENESIS = "0" * 64

_PREFIX = "audit-"
_SUFFIX = ".jsonl"


listeners: list = []


def _canonical(obj: dict) -> bytes:
    return json.dumps(obj, sort_keys=True, separators=(",", ":")).encode("utf-8")


def _hash_entry(entry: dict) -> str:
    body = {k: v for k, v in entry.items() if k != "hash"}
    return hashlib.sha256(_canonical(body)).hexdigest()


def _read(path: Path) -> list[dict]:
    if not path.exists():
        return []
    out = []
    with path.open("r", encoding="utf-8") as fh:
        for line in fh:
            line = line.strip()
            if line:
                out.append(json.loads(line))
    return out


class AuditLog:

    def __init__(self, legacy: Path = AUDIT_LOG_PATH, directory: Path = AUDIT_DIR) -> None:
        self.legacy = Path(legacy)
        self.dir = Path(directory)
        self.dir.mkdir(parents=True, exist_ok=True)
        self._last_hash: str | None = None
        self._next_seq: int | None = None


    def path_for(self, day: date | None = None) -> Path:
        day = day or datetime.now().date()
        return self.dir / f"{_PREFIX}{day.isoformat()}{_SUFFIX}"

    @property
    def path(self) -> Path:
        return self.path_for()

    def segments(self) -> list[Path]:
        days = sorted(p for p in self.dir.glob(f"{_PREFIX}*{_SUFFIX}") if p.is_file())
        return ([self.legacy] if self.legacy.exists() else []) + days

    def days(self) -> list[str]:
        return [p.stem[len(_PREFIX):] for p in self.segments() if p != self.legacy]


    def _tail(self) -> tuple[str, int]:
        if self._last_hash is None or self._next_seq is None:
            last, count = _GENESIS, 0
            for seg in self.segments():
                for entry in _read(seg):
                    last = entry["hash"]
                    count += 1
            self._last_hash, self._next_seq = last, count + 1
        return self._last_hash, self._next_seq


    def record(self, actor: str, action: str, detail: str, decision: str) -> dict:
        prev_hash, seq = self._tail()
        entry = {
            "seq": seq,
            "ts": datetime.now(timezone.utc).isoformat(),
            "actor": actor,
            "action": action,
            "detail": detail,
            "decision": decision,
            "prev_hash": prev_hash,
        }
        entry["hash"] = _hash_entry(entry)
        target = self.path
        target.parent.mkdir(parents=True, exist_ok=True)
        with target.open("a", encoding="utf-8") as fh:
            fh.write(json.dumps(entry, ensure_ascii=False) + "\n")
        self._last_hash, self._next_seq = entry["hash"], seq + 1
        for fn in listeners:
            try:
                fn(entry)
            except Exception:
                pass
        return entry


    def entries(self, day: str | None = None) -> list[dict]:
        if day is not None:
            return _read(self.path_for(date.fromisoformat(day)))
        out: list[dict] = []
        for seg in self.segments():
            out.extend(_read(seg))
        return out

    def verify(self) -> tuple[bool, str]:
        prev = _GENESIS
        i = 0
        for seg in self.segments():
            for entry in _read(seg):
                i += 1
                where = f"entry #{i} ({seg.name})"
                if entry.get("prev_hash") != prev:
                    return False, f"broken link at {where}: prev_hash mismatch"
                if _hash_entry(entry) != entry.get("hash"):
                    return False, f"tampered contents at {where}: hash mismatch"
                prev = entry["hash"]
        return True, "audit chain intact"
