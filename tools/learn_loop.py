"""For each downloaded text: clean it, have CIPHER learn it, delete it.
Usage (CIPHER's venv): learn_loop.py <downloads_dir>"""
import re
import sys
from pathlib import Path

sys.path.insert(0, r"R:\Learning\Projects\CIPHER")
from cipher.control import actions  # noqa: E402

JUNK = re.compile(r"^(-|\d+|Core|Supplemental|Related occupations|Go|Yes, let.*|No, stay here"
                  r"|.*Save Table:.*|.*displayed \(Show.*|Importance.*|.*keyword.*"
                  r"|No quick matches found|You will be leaving O\*NET.*|Bright Outlook)$")


def clean(text: str) -> str:
    keep = []
    for line in text.splitlines():
        s = " ".join(line.split())
        if s and not JUNK.match(s.lstrip("- ").strip() or "-"):
            keep.append(s)
    return "\n".join(keep) + "\n"


folder = Path(sys.argv[1])
for p in sorted(folder.glob("*.md")):
    before = p.stat().st_size
    p.write_text(clean(p.read_text(encoding="utf-8")), encoding="utf-8")
    msg = actions.learn_document(str(p))
    print(f"{p.name}: {before // 1024} KB -> {p.stat().st_size // 1024} KB | {msg}")
    p.unlink()                     # learned into the library; the file is not needed
print("left in folder:", len(list(folder.glob("*.md"))))
