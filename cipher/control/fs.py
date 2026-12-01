"""Turn what the owner *said* into a real path, and say what may be written.

Two jobs, both small, both previously missing entirely:

1. `resolve()` - "my downloads", "the business folder", "d drive" -> a Path.
   Before this, `list_dir` did `Path("downloads")` raw, so every spoken folder
   name resolved to nothing. That is why CIPHER appeared unable to reach any
   drive: nothing was blocking it, it simply never built a valid path.
2. `deny_reason()` - the OS denylist. The owner asked for every drive except
   core system files; this is the "except".
"""

from __future__ import annotations

import difflib
import os
import re
import string
from pathlib import Path

# Words people say around a folder name that are never part of it.
_FILLER = {
    "the", "a", "an", "my", "our", "your", "this", "that", "in", "on", "at",
    "of", "from", "inside", "under", "please", "me", "i", "am", "is", "are",
    "have", "having", "has", "had", "currently", "all", "files", "file",
    "folder", "directory", "contents", "content", "list", "show", "open",
    "it", "there", "can", "you", "and", "to", "for", "with", "some", "any",
}

# Spoken name -> the folder under the owner's home.
_HOME_DIRS = {
    "download": "Downloads", "downloads": "Downloads",
    "desktop": "Desktop",
    "document": "Documents", "documents": "Documents", "docs": "Documents",
    "picture": "Pictures", "pictures": "Pictures", "photos": "Pictures",
    "music": "Music", "video": "Videos", "videos": "Videos",
}


def drives() -> list[Path]:
    """Every drive root that currently exists. Cheap: 26 stat calls."""
    return [Path(f"{d}:/") for d in string.ascii_uppercase
            if os.path.exists(f"{d}:/")]


def _protected() -> list[Path]:
    """Core OS locations. Read-only to CIPHER, never writable."""
    roots = []
    for var in ("SystemRoot", "ProgramFiles", "ProgramFiles(x86)", "ProgramData"):
        v = os.environ.get(var)
        if v:
            roots.append(Path(v))
    return roots


def deny_reason(path: str | Path) -> str | None:
    """Why `path` must not be written to, or None if it's fair game.

    Read is unrestricted by design - the owner asked to reach everything.
    Writing into the OS is what is not recoverable, so that is what is refused.
    """
    try:
        p = Path(path).expanduser().resolve()
    except OSError:
        return "that path isn't valid"
    for root in _protected():
        # is_relative_to: a plain string prefix test would let
        # "C:/Windows-notes" masquerade as being inside C:/Windows.
        if p == root or p.is_relative_to(root):
            return f"{p} is inside {root}, a core system location"
    return None


def _strip(name: str) -> str:
    words = [w for w in name.lower().replace("_", " ").split()
             if w.strip(string.punctuation) not in _FILLER]
    return " ".join(words).strip(string.punctuation + " ")


def _best(name: str, candidates: list[Path]) -> Path | None:
    """Closest directory-name match, or None if nothing is close enough."""
    by_name = {c.name.lower(): c for c in candidates}
    hit = difflib.get_close_matches(name, by_name, n=1, cutoff=0.75)
    return by_name[hit[0]] if hit else None


def resolve(spoken: str, *, must_exist: bool = True) -> Path | None:
    """Best-effort Path for a spoken name. None when nothing plausible exists.

    `must_exist=False` is for write targets, where the file is the point of
    the exercise and does not exist yet.
    """
    raw = (spoken or "").strip().strip('"\'')
    if not raw:
        return None

    # 1) Already a usable path.
    p = Path(raw).expanduser()
    if p.exists() or (not must_exist and p.is_absolute()):
        return p

    name = _strip(raw)
    if not name:
        return None

    # 2) "d", "d drive", "drive d".
    letters = [w for w in name.split() if len(w) == 1 and w.isalpha()]
    if letters and (len(name.split()) == 1 or "drive" in name):
        root = Path(f"{letters[0].upper()}:/")
        if root.exists():
            return root

    # 3) A relative path whose FIRST segment is a spoken name:
    #    "downloads/report.txt", "business folder\\notes.md". Resolve the head
    #    and keep the rest verbatim - this is the common shape for a write
    #    target, which by definition does not exist yet.
    if "/" in raw or "\\" in raw:
        parts = re.split(r"[\\/]", raw, maxsplit=1)
        head, tail = parts[0], parts[1] if len(parts) > 1 else ""
        base = resolve(head, must_exist=True) if head else None
        if base is not None and base.is_dir() and tail:
            return base / tail

    # 4) A known home folder, possibly with a spoken tail ("downloads report").
    head, _, tail = name.partition(" ")
    if head in _HOME_DIRS:
        base = Path.home() / _HOME_DIRS[head]
        hit = base / tail if tail else base
        if hit.exists() or not must_exist:
            return hit
    if name in _HOME_DIRS:
        return Path.home() / _HOME_DIRS[name]

    # 5) A named folder: look one level down from home and each drive root.
    #    ponytail: one level only. Deepen to a walk if "find my X" starts
    #    missing things that are two levels in.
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
    """One-line summary used in confirmation prompts and replies."""
    if p.is_dir():
        return f"folder {p}"
    return f"file {p}"


if __name__ == "__main__":  # smallest check that fails if the logic breaks
    win = Path(os.environ["SystemRoot"])
    assert deny_reason(win / "system32" / "x.dll")
    assert deny_reason(str(win.parent / f"{win.name}-notes" / "a.txt")) is None
    assert deny_reason(Path.home() / "Desktop" / "note.txt") is None
    assert resolve("my downloads") == Path.home() / "Downloads"
    assert resolve("the files i am having in the downloads") == Path.home() / "Downloads"
    assert resolve("c drive") == Path("C:/")
    assert resolve("no such folder anywhere xyzzy") is None
    print("fs ok")
