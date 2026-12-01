"""Tamper-evident activity log, rotated one file per day.

Every entry is chained to the one before it with a SHA-256 hash, the same idea a
blockchain uses. If anyone edits, deletes, or reorders a past entry, the chain
no longer verifies - so you can trust the log is a complete record of what CIPHER
did. The log is append-only JSON Lines (one JSON object per line).

DAILY ROTATION (2026-09-16). Entries are written to `data/audit/audit-<date>.jsonl`
using the LOCAL date, so a new file starts by itself when the day changes. Two
things make that safe rather than a way to lose the chain:

- The chain does NOT restart each day. The first entry of a new day carries the
  last hash of the previous day as its `prev_hash`, so all segments together
  form ONE continuous chain. A day file that is edited or deleted therefore
  still breaks verification, which is the entire point of the log.
- `seq` keeps counting across days, so entry numbers stay unique for the life
  of the install rather than restarting at 1 every midnight.

The pre-rotation `data/audit.log.jsonl` is read as the FIRST segment and is
never written to again, so the 91 entries recorded before rotation existed keep
verifying exactly as they did.

This does NOT stop someone from deleting a whole file; it makes silent *edits*
detectable, and a deleted day is visible as a broken link in the next one.
Encryption at rest (Phase 7) protects confidentiality.
"""

from __future__ import annotations

import hashlib
import json
from datetime import date, datetime, timezone
from pathlib import Path

from ..config import AUDIT_DIR, AUDIT_LOG_PATH

# Genesis value for the very first entry's `prev_hash`.
_GENESIS = "0" * 64

_PREFIX = "audit-"
_SUFFIX = ".jsonl"


# Called with every entry AFTER it is on disk. Read-only watchers (the GUI).
listeners: list = []


def _canonical(obj: dict) -> bytes:
    """Deterministic JSON bytes so the hash is stable across runs/machines."""
    return json.dumps(obj, sort_keys=True, separators=(",", ":")).encode("utf-8")


def _hash_entry(entry: dict) -> str:
    """Hash of the entry's contents excluding its own `hash` field."""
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
    """Append-only, hash-chained, one file per day.

    The public surface is unchanged from the single-file version - `record`,
    `entries`, `verify` - so every caller kept working when rotation landed.
    """

    def __init__(self, legacy: Path = AUDIT_LOG_PATH, directory: Path = AUDIT_DIR) -> None:
        self.legacy = Path(legacy)
        self.dir = Path(directory)
        self.dir.mkdir(parents=True, exist_ok=True)
        # Cached tail of the chain. The old version re-read the ENTIRE log
        # twice on every single write (once for seq, once for prev_hash), which
        # is O(n) per entry and grows forever. Rotation caps how much a rescan
        # costs, but caching removes it from the steady state altogether.
        self._last_hash: str | None = None
        self._next_seq: int | None = None

    # --- where things live --------------------------------------------------

    def path_for(self, day: date | None = None) -> Path:
        """The log file for `day` (default: today, LOCAL date)."""
        day = day or datetime.now().date()
        return self.dir / f"{_PREFIX}{day.isoformat()}{_SUFFIX}"

    @property
    def path(self) -> Path:
        """Today's file - what the next `record()` will append to."""
        return self.path_for()

    def segments(self) -> list[Path]:
        """Every log file, oldest first: the legacy file, then day by day.

        Sorted by filename, which for ISO dates is chronological order.
        """
        days = sorted(p for p in self.dir.glob(f"{_PREFIX}*{_SUFFIX}") if p.is_file())
        return ([self.legacy] if self.legacy.exists() else []) + days

    def days(self) -> list[str]:
        """The dates that have a log file, oldest first."""
        return [p.stem[len(_PREFIX):] for p in self.segments() if p != self.legacy]

    # --- the tail of the chain ----------------------------------------------

    def _tail(self) -> tuple[str, int]:
        """(last hash, next seq) - computed once, then kept in memory."""
        if self._last_hash is None or self._next_seq is None:
            last, count = _GENESIS, 0
            for seg in self.segments():
                for entry in _read(seg):
                    last = entry["hash"]
                    count += 1
            self._last_hash, self._next_seq = last, count + 1
        return self._last_hash, self._next_seq

    # --- writing ------------------------------------------------------------

    def record(self, actor: str, action: str, detail: str, decision: str) -> dict:
        """Append one entry to today's file and return it.

        actor    - who/what triggered it (e.g. "user", "book:manual.pdf").
        action   - short verb ("delete_files", "run_scan", "enroll_pin").
        detail   - human-readable specifics.
        decision - outcome ("allowed", "denied", "confirmed", "blocked_scope").
        """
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
        target = self.path                      # today - rotation is just this
        target.parent.mkdir(parents=True, exist_ok=True)
        with target.open("a", encoding="utf-8") as fh:
            fh.write(json.dumps(entry, ensure_ascii=False) + "\n")
        self._last_hash, self._next_seq = entry["hash"], seq + 1
        for fn in listeners:            # e.g. the GUI's SYSTEM CHANGES pane
            try:
                fn(entry)
            except Exception:
                pass                    # a viewer must never break the record
        return entry

    # --- reading ------------------------------------------------------------

    def entries(self, day: str | None = None) -> list[dict]:
        """Every entry across every day, oldest first.

        `day` ("YYYY-MM-DD") limits it to one file, which is what makes
        "show me yesterday" cheap now that the log is split.
        """
        if day is not None:
            return _read(self.path_for(date.fromisoformat(day)))
        out: list[dict] = []
        for seg in self.segments():
            out.extend(_read(seg))
        return out

    def verify(self) -> tuple[bool, str]:
        """Walk the WHOLE chain, across every day file. Returns (ok, message)."""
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
