"""The plain-English activity log - what you asked for, what CIPHER did.

This is NOT the audit log. `data/audit/` stays the tamper-evident, hash-chained
record that `python -m cipher log verify` checks; it is written by the guard
and is the thing you would trust in an argument. This file is the readable
running commentary you actually want to skim:

    [16 Sep 2026, 00:42:07] You said: "open chrome"
                            CIPHER: Opened 'chrome'.

Plain text, appended, never rewritten - so it survives a crash and can be read
with anything.

Split per day (2026-09-18), the same way the audit log is: entries go to
`data/activity/activity-<YYYY-MM-DD>.txt` by LOCAL date, and a new file starts
by itself when the day changes. Unlike the audit log there is NO chain here -
these are independent daily notes, so deleting one is harmless and expected.
`data/activity.txt` is the pre-split file and is still read at startup.
"""

from __future__ import annotations

from datetime import datetime
from pathlib import Path

from ..config import DATA_DIR

# The pre-split single file. Kept for reading; never written to again.
LEGACY_PATH = DATA_DIR / "activity.txt"
LOG_DIR = DATA_DIR / "activity"
_INDENT = " " * 24


class ActivityLog:
    """Append-only, human readable. Every method returns the line it wrote,
    so a UI can show exactly what went to disk instead of re-reading it."""

    def __init__(self, log_dir: str | Path | None = None) -> None:
        self.dir = Path(log_dir) if log_dir else LOG_DIR
        self.dir.mkdir(parents=True, exist_ok=True)

    # --- writing ------------------------------------------------------------

    def _today_path(self) -> Path:
        # Recomputed on every write, not cached: so a session left running
        # across midnight rolls into the new day's file by itself - the same
        # boundary the audit log and the on-screen clock use.
        return self.dir / f"activity-{datetime.now():%Y-%m-%d}.txt"

    def _write(self, line: str) -> str:
        try:
            with self._today_path().open("a", encoding="utf-8") as fh:
                fh.write(line + "\n")
        except OSError:
            pass          # a log that cannot be written must not stop the loop
        return line

    @staticmethod
    def _stamp() -> str:
        return datetime.now().strftime("%d %b %Y, %H:%M:%S")

    def heard(self, text: str) -> str:
        """What the owner said."""
        return self._write(f'[{self._stamp()}] You said: "{text}"')

    def did(self, text: str) -> str:
        """What CIPHER answered or carried out."""
        return self._write(f"{_INDENT}CIPHER: {text}")

    def note(self, text: str) -> str:
        """Session markers - started, stopped, permission refused."""
        return self._write(f"[{self._stamp()}] -- {text}")

    # --- reading ------------------------------------------------------------

    def tail(self, lines: int = 300) -> str:
        """The last `lines` lines across all days, for showing history.

        Reads the legacy file first, then every daily file in date order, so
        the split is invisible to a reader - they just see the most recent
        activity regardless of which file it landed in.
        """
        rows: list[str] = []
        files = [LEGACY_PATH] + sorted(self.dir.glob("activity-*.txt"))
        for f in files:
            try:
                rows.extend(f.read_text(encoding="utf-8", errors="replace").splitlines())
            except OSError:
                continue
        return "\n".join(rows[-lines:])
