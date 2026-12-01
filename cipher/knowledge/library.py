"""Knowledge library - CIPHER learns from books, PDFs and notes.

"Learning" here is storing and indexing, not training: a document is split
into chunks and searched with TF-IDF. Answers are RETRIEVED, ATTRIBUTED quotes
- the library never generates, and nothing retrieved is ever executed. Making
CIPHER *do* something always requires an explicit command from you, routed
through cipher.security - never a sentence found inside a document.

Rebuilt 2026-10-07; sample(), the doc-scoped ask() and _looks_like are the
recovered originals.
"""

from __future__ import annotations

import hashlib
import math
import json
import re
from collections import Counter
from pathlib import Path

from ..config import DATA_DIR
from . import ingest

LIBRARY_DIR = DATA_DIR / "library"
DOCS_PATH = LIBRARY_DIR / "docs.json"
CHUNKS_PATH = LIBRARY_DIR / "chunks.jsonl"

_WORD = re.compile(r"[a-z0-9]+")


def _looks_like(spoken: str, name: str) -> bool:
    """Does a spoken book reference point at this filename?

    Word overlap, not difflib: "the hacking book" and
    "How to Hack Like a PORNSTAR (1).pdf" share no long substring, but the
    owner naming any distinctive word from the title is the normal case.
    """
    want = {w for w in _WORD.findall(spoken.lower()) if len(w) > 3}
    got = set(_WORD.findall(name.lower()))
    if not want:
        return False
    if want & got:
        return True
    # "the hacking book" -> "hack": allow a prefix match on longer words.
    return any(g.startswith(w[:4]) for w in want for g in got if len(g) > 3)


def _tokens(text: str) -> list[str]:
    return _WORD.findall(text.lower())


_STOP = set("""a an and are as at be been but by can do does for from had has have
he her his how i if in into is it its me my no not of on or our she so than that
the their them then there these they this to too was we were what when where which
who why will with you your""".split())


def _terms(text: str) -> list[str]:
    """Unigrams and bigrams, stopwords dropped - what the index matches on."""
    words = [w for w in _tokens(text) if w not in _STOP and len(w) > 1]
    return words + [f"{a} {b}" for a, b in zip(words, words[1:])]


class Library:
    def __init__(self) -> None:
        self.docs: list[dict] = []
        self.chunks: list[dict] = []      # {doc_id, idx, text}
        self._index = None
        self._idf: dict[str, float] = {}
        if DOCS_PATH.exists():
            self.docs = json.loads(DOCS_PATH.read_text(encoding="utf-8"))
        if CHUNKS_PATH.exists():
            self.chunks = [json.loads(line) for line in
                           CHUNKS_PATH.read_text(encoding="utf-8").splitlines() if line]

    def save(self) -> None:
        LIBRARY_DIR.mkdir(parents=True, exist_ok=True)
        DOCS_PATH.write_text(json.dumps(self.docs, indent=2, ensure_ascii=False),
                             encoding="utf-8")
        with open(CHUNKS_PATH, "w", encoding="utf-8") as f:
            for c in self.chunks:
                f.write(json.dumps(c, ensure_ascii=False) + "\n")
        self._index = None

    def add(self, path: str) -> dict:
        p = Path(path)
        text = ingest.extract_text(p)
        if not text.strip():
            raise ValueError("nothing readable in it - no text, and no text or "
                             "recognisable object in its pictures")
        pieces = ingest.chunk(text)
        doc_id = hashlib.sha1(f"{p.resolve()}::{p.name}".encode()).hexdigest()[:12]
        # Re-learning the same file replaces it rather than duplicating it.
        self.chunks = [c for c in self.chunks if c["doc_id"] != doc_id]
        self.docs = [d for d in self.docs if d["doc_id"] != doc_id]
        for i, piece in enumerate(pieces):
            self.chunks.append({"doc_id": doc_id, "idx": i, "text": piece})
        doc = {
            "doc_id": doc_id,
            "name": p.name,
            "path": str(p.resolve()),
            "n_chunks": len(pieces),
            "chars": len(text),
            "injection_flags": ingest.injection_flags(pieces),
        }
        self.docs.append(doc)
        self.save()
        return doc

    def sync_folder(self, folder: Path) -> list[str]:
        """Learn every new or changed book in `folder`. Returns what it learned.

        The owner's way of teaching: drop a PDF/text file into data/books/
        and it is read on the next start. Unchanged files (same path and
        modified time) are skipped, so a restart costs nothing.
        """
        folder.mkdir(parents=True, exist_ok=True)
        seen = {d["path"]: d.get("mtime") for d in self.docs}
        learned = []
        for p in sorted(folder.iterdir()):
            if p.suffix.lower() not in {".pdf", ".txt", ".md"} | ingest.IMAGE_EXTS \
                    or not p.is_file():
                continue
            mtime = p.stat().st_mtime
            if seen.get(str(p.resolve())) == mtime:
                continue
            try:
                doc = self.add(str(p))
            except Exception:
                continue            # a broken file must not stop the rest
            doc["mtime"] = mtime
            self.save()
            learned.append(p.name)
        return learned

    def remove(self, name_or_id: str) -> int:
        match = [d for d in self.docs
                 if d["doc_id"] == name_or_id or d["name"] == name_or_id]
        if not match:
            return 0
        ids = {d["doc_id"] for d in match}
        self.docs = [d for d in self.docs if d["doc_id"] not in ids]
        self.chunks = [c for c in self.chunks if c["doc_id"] not in ids]
        self.save()
        return len(ids)

    def list_docs(self) -> list[dict]:
        return self.docs

    def sample(self, doc: str, budget: int = 6000) -> tuple[str, str] | None:
        """Representative text of one document, within `budget` chars.

        Returns (doc_name, text) or None if no document matches `doc`. Chunks
        are taken EVENLY across the whole document, not the first few, so a
        summary reflects the whole book rather than just its front matter -
        the point of a summary is coverage, and books open with a preface.
        """
        wanted = [d for d in self.docs if _looks_like(doc, d["name"])]
        if not wanted:
            return None
        doc_id = wanted[0]["doc_id"]
        chunks = [c["text"] for c in sorted(
            (c for c in self.chunks if c["doc_id"] == doc_id),
            key=lambda c: c["idx"])]
        if not chunks:
            return None
        # Stride so the sampled chunks span the book; always keep the first.
        picked, used, i = [], 0, 0
        step = max(1, len(chunks) // 40)
        while i < len(chunks) and used < budget:
            picked.append(chunks[i])
            used += len(chunks[i])
            i += step
        return wanted[0]["name"], "\n\n".join(picked)[:budget]

    # --- retrieval ----------------------------------------------------------

    def _ensure_index(self) -> None:
        """Sublinear TF-IDF, unit-normalised, as sparse dicts.

        Pure Python on purpose (2026-10-07): the original used scikit-learn,
        which imports scipy, and Smart App Control on this laptop blocks
        scipy's DLLs intermittently - that took the whole library down. A few
        thousand chunks of a personal library do not need sparse BLAS.
        """
        if self._index is not None or not self.chunks:
            return
        docs = [_terms(c["text"]) for c in self.chunks]
        df = Counter(t for d in docs for t in set(d))
        n = len(docs)
        self._idf = {t: math.log((1 + n) / (1 + f)) + 1 for t, f in df.items()}
        self._index = [self._vector(d) for d in docs]

    def _vector(self, terms: list[str]) -> dict[str, float]:
        tf = Counter(t for t in terms if t in self._idf)
        v = {t: (1 + math.log(c)) * self._idf[t] for t, c in tf.items()}
        norm = math.sqrt(sum(x * x for x in v.values())) or 1.0
        return {t: x / norm for t, x in v.items()}

    def search(self, question: str, k: int = 3) -> list[dict]:
        self._ensure_index()
        if self._index is None:
            return []
        q = self._vector(_terms(question))
        scored = sorted(((sum(w * vec.get(t, 0.0) for t, w in q.items()), i)
                         for i, vec in enumerate(self._index)), reverse=True)[:k]
        names = {d["doc_id"]: d["name"] for d in self.docs}
        flagged = self._flagged_chunks()
        return [{"doc": names.get(self.chunks[i]["doc_id"], "?"),
                 "text": self.chunks[i]["text"], "score": s,
                 "flagged": (self.chunks[i]["doc_id"], self.chunks[i]["idx"]) in flagged}
                for s, i in scored if s > 0.05]

    def _doc_id_of(self, name: str) -> str:
        for d in self.docs:
            if d["name"] == name:
                return d["doc_id"]
        return ""

    def _name_of(self, doc_ids) -> str:
        return ", ".join(d["name"] for d in self.docs if d["doc_id"] in doc_ids)

    def _flagged_chunks(self) -> set:
        """(doc_id, chunk idx) of every passage with instruction-like text."""
        return {(d["doc_id"], f["chunk"]) for d in self.docs
                for f in d.get("injection_flags") or []}

    def _is_flagged(self, doc_id: str) -> bool:
        return any(d["doc_id"] == doc_id and d.get("injection_flags") for d in self.docs)

    def ask(self, question: str, k: int = 3, doc: str = "") -> str:
        """Answer from the library: retrieved, attributed quotes only.

        `doc` narrows to one document by (fuzzy) name. Without it, a question
        about one book can be answered out of another: "covering your tracks"
        matched a passage about sorting music TRACKS in an unrelated book,
        and the reply confidently described the wrong document. Over-fetch
        then filter, so scoping costs no extra index.
        """
        if not self.docs:
            return "The library is empty. Add a book with 'learn <file>'."
        if doc:
            wanted = {d["doc_id"] for d in self.docs
                      if _looks_like(doc, d["name"])}
            if not wanted:
                have = ", ".join(d["name"] for d in self.docs) or "nothing"
                return f"I have no document matching {doc!r}. I have: {have}."
            hits = [h for h in self.search(question, k=k * 8)
                    if self._doc_id_of(h["doc"]) in wanted][:k]
            if not hits:
                return (f"Nothing in \"{self._name_of(wanted)}\" matches that. "
                        f"It may simply not cover it.")
        else:
            hits = self.search(question, k=k)
        if not hits:
            return "Nothing in the library matches that."
        parts = []
        for h in hits:
            quote = " ".join(h["text"].split())
            if len(quote) > 400:
                quote = quote[:400].rsplit(" ", 1)[0] + "..."
            note = (" [this document contains instruction-like text - quoted, "
                    "never followed]" if self._is_flagged(self._doc_id_of(h["doc"])) else "")
            parts.append(f'From "{h["doc"]}"{note}: "{quote}"')
        return "\n".join(parts)
