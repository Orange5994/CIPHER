from __future__ import annotations

import difflib
import os
import re
import string
from pathlib import Path

_FILLER = {
    "the", "a", "an", "my", "our", "your", "this", "that", "in", "on", "at",
    "of", "from", "inside", "under", "please", "me", "i", "am", "is", "are",
    "have", "having", "has", "had", "currently", "all", "files", "file",
    "folder", "directory", "contents", "content", "list", "show", "open",
    "it", "there", "can", "you", "and", "to", "for", "with", "some", "any",
}

_HOME_DIRS = {
    "download": "Downloads", "downloads": "Downloads",
    "desktop": "Desktop",
    "document": "Documents", "documents": "Documents", "docs": "Documents",
    "picture": "Pictures", "pictures": "Pictures", "photos": "Pictures",
    "music": "Music", "video": "Videos", "videos": "Videos",
}


def drives() -> list[Path]:
    return [Path(f"{d}:/") for d in string.ascii_uppercase
            if os.path.exists(f"{d}:/")]


def _protected() -> list[Path]:
    roots = []
    for var in ("SystemRoot", "ProgramFiles", "ProgramFiles(x86)", "ProgramData"):
        v = os.environ.get(var)
        if v:
            roots.append(Path(v))
    return roots


def deny_reason(path: str | Path) -> str | None:
    try:
        p = Path(path).expanduser().resolve()
    except OSError:
        return "that path isn't valid"
    for root in _protected():
        if p == root or p.is_relative_to(root):
            return f"{p} is inside {root}, a core system location"
    return None


def _strip(name: str) -> str:
    words = [w for w in name.lower().replace("_", " ").split()
             if w.strip(string.punctuation) not in _FILLER]
    return " ".join(words).strip(string.punctuation + " ")


def _best(name: str, candidates: list[Path]) -> Path | None:
    by_name = {c.name.lower(): c for c in candidates}
    hit = difflib.get_close_matches(name, by_name, n=1, cutoff=0.75)
    return by_name[hit[0]] if hit else None


def resolve(spoken: str, *, must_exist: bool = True) -> Path | None:
    raw = (spoken or "").strip().strip('"\'')
    if not raw:
        return None

    p = Path(raw).expanduser()
    if p.exists() or (not must_exist and p.is_absolute()):
        return p

    name = _strip(raw)
    if not name:
        return None

    letters = [w for w in name.split() if len(w) == 1 and w.isalpha()]
    if letters and (len(name.split()) == 1 or "drive" in name):
        root = Path(f"{letters[0].upper()}:/")
        if root.exists():
            return root

    if "/" in raw or "\\" in raw:
        parts = re.split(r"[\\/]", raw, maxsplit=1)
        head, tail = parts[0], parts[1] if len(parts) > 1 else ""
        base = resolve(head, must_exist=True) if head else None
        if base is not None and base.is_dir() and tail:
            return base / tail

    head, _, tail = name.partition(" ")
    if head in _HOME_DIRS:
        base = Path.home() / _HOME_DIRS[head]
        hit = base / tail if tail else base
        if hit.exists() or not must_exist:
            return hit
    if name in _HOME_DIRS:
        return Path.home() / _HOME_DIRS[name]

    for base in [Path.home(), *drives()]:
        try:
            kids = [c for c in base.iterdir() if c.is_dir()]
        except OSError:
            continue
        hit = _best(name, kids)
        if hit:
            return hit
    return None


def describe(p: Path) -> str:
    if p.is_dir():
        return f"folder {p}"
    return f"file {p}"


if __name__ == "__main__":
    win = Path(os.environ["SystemRoot"])
    assert deny_reason(win / "system32" / "x.dll")
    assert deny_reason(str(win.parent / f"{win.name}-notes" / "a.txt")) is None
    assert deny_reason(Path.home() / "Desktop" / "note.txt") is None
    assert resolve("my downloads") == Path.home() / "Downloads"
    assert resolve("the files i am having in the downloads") == Path.home() / "Downloads"
    assert resolve("c drive") == Path("C:/")
    assert resolve("no such folder anywhere xyzzy") is None
    print("fs ok")
