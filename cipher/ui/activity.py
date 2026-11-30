from __future__ import annotations

from datetime import datetime
from pathlib import Path

from ..config import DATA_DIR

LEGACY_PATH = DATA_DIR / "activity.txt"
LOG_DIR = DATA_DIR / "activity"
_INDENT = " " * 24


class ActivityLog:

    def __init__(self, log_dir: str | Path | None = None) -> None:
        self.dir = Path(log_dir) if log_dir else LOG_DIR
        self.dir.mkdir(parents=True, exist_ok=True)


    def _today_path(self) -> Path:
        return self.dir / f"activity-{datetime.now():%Y-%m-%d}.txt"

    def _write(self, line: str) -> str:
        try:
            with self._today_path().open("a", encoding="utf-8") as fh:
                fh.write(line + "\n")
        except OSError:
            pass
        return line

    @staticmethod
    def _stamp() -> str:
        return datetime.now().strftime("%d %b %Y, %H:%M:%S")

    def heard(self, text: str) -> str:
        return self._write(f'[{self._stamp()}] You said: "{text}"')

    def did(self, text: str) -> str:
        return self._write(f"{_INDENT}CIPHER: {text}")

    def note(self, text: str) -> str:
        return self._write(f"[{self._stamp()}] -- {text}")


    def tail(self, lines: int = 300) -> str:
        rows: list[str] = []
        files = [LEGACY_PATH] + sorted(self.dir.glob("activity-*.txt"))
        for f in files:
            try:
                rows.extend(f.read_text(encoding="utf-8", errors="replace").splitlines())
            except OSError:
                continue
        return "\n".join(rows[-lines:])
