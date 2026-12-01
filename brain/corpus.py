"""Build a training corpus for the language model.

Track A ("better language") needs real prose, and a lot more of it than the
repo's own source code. This assembles a single .txt from local files you point
it at - a folder of books, notes, PDFs - and normalises it into something the
character-level tokenizer can chew on.

Nothing here is required at CIPHER runtime. It is a build-time tool: the corpus is
written to disk once and `train.py --data` reads it locally from then on.

Usage:
  python brain/corpus.py --src "C:/books" --out brain/data/corpus.txt
  python brain/corpus.py --fetch gutenberg --out brain/data/corpus.txt

`--fetch gutenberg` is the one thing here that touches the network, it is opt-in
and never runs unless you ask for it. It downloads public-domain books from
Project Gutenberg once, so you have a real 5-10 MB corpus to train on.
"""

from __future__ import annotations

import argparse
import re
import sys
import unicodedata
from pathlib import Path

TEXT_EXTS = {".txt", ".md", ".markdown", ".rst", ".text"}

# Public-domain books (Project Gutenberg ids). Chosen for volume and for being
# ordinary narrative English - which is what makes the model's output read like
# prose rather than like source code.
GUTENBERG = [
    (1342, "Pride and Prejudice - Austen"),
    (2701, "Moby Dick - Melville"),
    (1400, "Great Expectations - Dickens"),
    (98,   "A Tale of Two Cities - Dickens"),
    (84,   "Frankenstein - Shelley"),
    (2600, "War and Peace - Tolstoy"),
    (145,  "Middlemarch - Eliot"),
    (768,  "Wuthering Heights - Bronte"),
    (1260, "Jane Eyre - Bronte"),
    (174,  "The Picture of Dorian Gray - Wilde"),
    (76,   "Huckleberry Finn - Twain"),
    (5200, "Metamorphosis - Kafka"),
]

# Gutenberg wraps each book in a licence header/footer. Keeping it would teach
# the model to emit boilerplate, so we cut between these markers.
_START = re.compile(r"\*\*\*\s*START OF TH(?:E|IS) PROJECT GUTENBERG EBOOK.*?\*\*\*",
                    re.I | re.S)
_END = re.compile(r"\*\*\*\s*END OF TH(?:E|IS) PROJECT GUTENBERG EBOOK.*?\*\*\*",
                  re.I | re.S)


def strip_gutenberg_boilerplate(text: str) -> str:
    m = _START.search(text)
    if m:
        text = text[m.end():]
    m = _END.search(text)
    if m:
        text = text[:m.start()]
    return text


def normalise(text: str) -> str:
    """Fold the long tail of exotic characters into ASCII-ish text.

    A character-level model spends one vocabulary slot on every distinct
    character it sees. Left alone, a handful of stray glyphs bloat the vocab and
    waste capacity, so we map the common typographic ones and drop the rest.
    """
    text = unicodedata.normalize("NFKC", text)
    for a, b in (("\u2018", "'"), ("\u2019", "'"), ("\u201c", '"'), ("\u201d", '"'),
                 ("\u2013", "-"), ("\u2014", " - "), ("\u2026", "..."),
                 ("\u00a0", " "), ("\ufeff", "")):
        text = text.replace(a, b)
    text = text.replace("\r\n", "\n").replace("\r", "\n")
    text = re.sub(r"[ \t]+", " ", text)
    text = re.sub(r" *\n *", "\n", text)
    text = re.sub(r"\n{3,}", "\n\n", text)          # at most one blank line
    # Drop anything still outside printable ASCII + newline.
    text = "".join(c for c in text if c == "\n" or 32 <= ord(c) < 127)
    return text.strip()


def read_local(src: Path) -> list[tuple[str, str]]:
    """Return [(name, text)] for every readable text/PDF file under `src`."""
    files = [src] if src.is_file() else sorted(
        p for p in src.rglob("*") if p.is_file())
    out: list[tuple[str, str]] = []
    for f in files:
        ext = f.suffix.lower()
        if ext in TEXT_EXTS:
            try:
                out.append((f.name, f.read_text(encoding="utf-8", errors="ignore")))
            except OSError as e:
                print(f"  skip {f.name}: {e}")
        elif ext == ".pdf":
            try:
                from pypdf import PdfReader           # lazy: only needed for PDFs
                pages = [(pg.extract_text() or "") for pg in PdfReader(str(f)).pages]
                out.append((f.name, "\n".join(pages)))
            except Exception as e:
                print(f"  skip {f.name}: {e}")
    return out


def fetch_gutenberg(limit_mb: float) -> list[tuple[str, str]]:
    """Download public-domain books until we have roughly `limit_mb` of text."""
    from urllib.request import Request, urlopen        # lazy: opt-in path only

    out: list[tuple[str, str]] = []
    total = 0
    for book_id, title in GUTENBERG:
        if total >= limit_mb * 1_000_000:
            break
        url = f"https://www.gutenberg.org/files/{book_id}/{book_id}-0.txt"
        alt = f"https://www.gutenberg.org/cache/epub/{book_id}/pg{book_id}.txt"
        text = None
        for u in (url, alt):
            try:
                req = Request(u, headers={"User-Agent": "cipher-brain-corpus/1.0"})
                with urlopen(req, timeout=30) as r:
                    text = r.read().decode("utf-8", errors="ignore")
                break
            except Exception:
                continue
        if not text:
            print(f"  could not fetch {title}")
            continue
        text = strip_gutenberg_boilerplate(text)
        total += len(text)
        out.append((title, text))
        print(f"  got {title} ({len(text):,} chars, {total/1e6:.1f} MB total)")
    return out


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--src", help="file or folder of local .txt/.md/.pdf to use")
    ap.add_argument("--fetch", choices=["gutenberg"],
                    help="opt-in: download public-domain books (needs network)")
    ap.add_argument("--limit_mb", type=float, default=10.0,
                    help="stop fetching once the corpus is about this big")
    ap.add_argument("--out", default="brain/data/corpus.txt")
    args = ap.parse_args()

    if not args.src and not args.fetch:
        ap.error("give --src <folder> or --fetch gutenberg")

    docs: list[tuple[str, str]] = []
    if args.src:
        src = Path(args.src)
        if not src.exists():
            sys.exit(f"No such path: {src}")
        print(f"Reading local text from {src} ...")
        docs += read_local(src)
    if args.fetch == "gutenberg":
        print("Fetching public-domain books from Project Gutenberg ...")
        docs += fetch_gutenberg(args.limit_mb)

    if not docs:
        sys.exit("No usable text found.")

    cleaned = []
    for name, raw in docs:
        t = normalise(raw)
        if len(t) < 500:
            print(f"  skip {name}: too short after cleaning")
            continue
        cleaned.append(t)
        print(f"  {name}: {len(t):,} chars")

    text = "\n\n".join(cleaned)
    out = Path(args.out)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(text, encoding="utf-8")
    print(f"\nCorpus: {len(text):,} characters ({len(text)/1e6:.1f} MB), "
          f"{len(set(text))} distinct characters")
    print(f"Written to {out}")


if __name__ == "__main__":
    main()
