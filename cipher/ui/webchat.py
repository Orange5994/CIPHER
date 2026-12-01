"""The chat window: CIPHER's brain behind a ChatGPT-style page (2026-11-30).

    browser (webchat.html) --HTTP, 127.0.0.1 only--> this server
        -> control/controller.execute(text)      the SAME brain as voice/`do`:
             router -> planner -> intent brain -> chat (streamed token by token)
             every action -> scope gate -> permission guard -> audit log
        <- NDJSON events: chat | reading | file | delta | confirm | pin | done

Attached files (2026-11-30) are uploaded first (POST /api/upload, saved in
data/uploads/), then named in the message. Documents and pictures are learned
into the library, spreadsheets analysed - both as LOW actions through the
guard - and the file's own passages go to the model while you ask about it.

Nothing new can act: the page only sends text, and anything that acts still
goes through the guard. A MEDIUM action shows an Allow/Deny card in the page,
a HIGH one asks for the PIN there (checked here, against identity.json) - the
same questions the desktop window asks in pop-ups.

Who gets in (2026-12-01): a NAME AND PASSWORD, nothing else. Accounts are
made on this laptop only (`python -m cipher chatbot-user add`), stored as
salted scrypt hashes in data/chat_users.json - the PIN's scheme. Two roles:
  owner   everything above: actions (still through the guard), your library,
          your files, attachments.
  member  conversation only. Never reaches the controller, so no action can
          run however the page is tampered with; no library, no files, no
          attachments; the model is told it knows nothing about the owner.
Each person sees only their own chats. 5 wrong passwords lock that name for
15 minutes. Every sign-in, good or bad, goes into the audit log.

Kept to this machine:
  * bound to 127.0.0.1 only - never the network. Going live means putting a
    tunnel in front of it (see README), and its address must be listed with
    --public-host, or the Host check refuses it (DNS rebinding);
  * the sign-in cookie is HttpOnly + SameSite=Strict (+ Secure over https),
    and every POST must carry an X-Cipher header and a matching Origin, so
    other sites cannot act through a signed-in browser;
  * the page loads nothing from the internet (Content-Security-Policy);
  * conversations are saved in data/chats/, which `lock` encrypts at rest.
"""

from __future__ import annotations

import http.server
import json
import re
import secrets
import shutil
import threading
import time
from datetime import datetime
from pathlib import Path

from ..config import DATA_DIR, Config

USERS_PATH = DATA_DIR / "chat_users.json"
MIN_PASSWORD = 10
ROLES = ("owner", "member")
SESSION_S = 12 * 3600        # sign in again after 12 hours
LOCK_AFTER, LOCK_S = 5, 900  # wrong passwords per name -> 15 minutes locked
_NAME = re.compile(r"^[a-z0-9][a-z0-9_.-]{1,31}$")

CHATS_DIR = DATA_DIR / "chats"
UPLOADS_DIR = DATA_DIR / "uploads"
PAGE = Path(__file__).with_name("webchat.html")
_ID = re.compile(r"^[0-9a-f]{12}$")
MAX_BODY = 64_000           # a message, not an upload
MAX_FILE = 50 * 1024 ** 2   # an attached file
MAX_FILES = 5               # per message
DOC_EXTS = {".pdf", ".txt", ".md", ".markdown", ".rst", ".text",
            ".png", ".jpg", ".jpeg", ".bmp", ".gif", ".tif", ".tiff", ".webp"}
DATA_EXTS = {".csv", ".xlsx", ".xls"}
_STORED = re.compile(r"^[0-9a-f]{8}_[^/\\:*?\"<>|]{1,90}$")
ASK_TIMEOUT = 300.0         # how long a confirm / PIN card waits for an answer
CSP = ("default-src 'none'; script-src 'unsafe-inline'; style-src 'unsafe-inline'; "
       "connect-src 'self'; img-src 'self' data:; base-uri 'none'; form-action 'none'; "
       "frame-ancestors 'none'")


# --- accounts ---------------------------------------------------------------------

def _users() -> dict:
    return json.loads(USERS_PATH.read_text(encoding="utf-8")) if USERS_PATH.exists() else {}


def _save_users(users: dict) -> None:
    USERS_PATH.parent.mkdir(parents=True, exist_ok=True)
    tmp = USERS_PATH.with_suffix(".tmp")
    tmp.write_text(json.dumps(users, indent=1), encoding="utf-8")
    tmp.replace(USERS_PATH)


def add_user(name: str, password: str, role: str = "member") -> None:
    """Create or reset an account. The password itself is never stored."""
    import os
    from ..security.identity import _best_kdf, _derive
    name = name.strip().lower()
    if not _NAME.match(name):
        raise ValueError("names are 2-32 letters, digits, '.', '_' or '-'")
    if role not in ROLES:
        raise ValueError(f"role must be one of {ROLES}")
    if len(password) < MIN_PASSWORD:
        raise ValueError(f"passwords need at least {MIN_PASSWORD} characters")
    if password.lower() in (name, "password12", "1234567890", "qwertyuiop"):
        raise ValueError("pick a password nobody would guess")
    salt, kdf = os.urandom(16), _best_kdf()
    users = _users()
    users[name] = {"kdf": kdf, "salt": salt.hex(), "hash": _derive(password, salt, kdf).hex(),
                   "role": role, "created": time.time()}
    _save_users(users)


def remove_user(name: str) -> bool:
    users = _users()
    if users.pop(name.strip().lower(), None) is None:
        return False
    _save_users(users)
    return True


def check_password(name: str, password: str) -> str | None:
    """The account's role if the password is right, else None. Takes the same
    time for a name that does not exist, so it cannot be used to find names."""
    import hmac
    from ..security.identity import _derive
    rec = _users().get((name or "").strip().lower())
    salt = bytes.fromhex(rec["salt"]) if rec else bytes(16)
    got = _derive(password or "", salt, rec["kdf"] if rec else "scrypt")
    if rec and hmac.compare_digest(got, bytes.fromhex(rec["hash"])):
        return rec["role"]
    return None


class _Gate:
    """Wrong passwords: LOCK_AFTER within LOCK_S locks that name for LOCK_S.
    Per NAME, not per address - behind a tunnel every visitor is 127.0.0.1."""

    def __init__(self) -> None:
        self.fails: dict[str, list[float]] = {}
        self.lock = threading.Lock()

    def wait(self, name: str) -> float:
        with self.lock:
            now = time.time()
            recent = [t for t in self.fails.get(name, []) if now - t < LOCK_S]
            self.fails[name] = recent
            return LOCK_S - (now - recent[0]) if len(recent) >= LOCK_AFTER else 0.0

    def failed(self, name: str) -> None:
        with self.lock:
            self.fails.setdefault(name, []).append(time.time())

    def cleared(self, name: str) -> None:
        with self.lock:
            self.fails.pop(name, None)


# --- saved conversations -------------------------------------------------------

def _path(chat_id: str) -> Path:
    if not _ID.match(chat_id or ""):
        raise ValueError("bad chat id")         # never a path from the request
    return CHATS_DIR / f"{chat_id}.json"


def load(chat_id: str) -> dict | None:
    p = _path(chat_id)
    return json.loads(p.read_text(encoding="utf-8")) if p.exists() else None


def save(chat: dict) -> None:
    CHATS_DIR.mkdir(parents=True, exist_ok=True)
    p = _path(chat["id"])
    tmp = p.with_suffix(".tmp")
    tmp.write_text(json.dumps(chat, ensure_ascii=False, indent=1), encoding="utf-8")
    tmp.replace(p)


def mine(chat: dict | None, who: dict) -> bool:
    """A chat is its maker's. Chats from before accounts existed are the owner's."""
    if chat is None:
        return False
    return chat.get("user") == who["user"] or (not chat.get("user") and who["role"] == "owner")


def listing(who: dict) -> list[dict]:
    out = []
    for p in CHATS_DIR.glob("*.json") if CHATS_DIR.exists() else []:
        try:
            c = json.loads(p.read_text(encoding="utf-8"))
            if not mine(c, who):
                continue
            out.append({"id": c["id"], "title": c["title"], "updated": c["updated"]})
        except Exception:
            continue                            # a broken file must not hide the rest
    return sorted(out, key=lambda c: c["updated"], reverse=True)


def remove(chat_id: str) -> bool:
    """Delete = quarantine, as everywhere in CIPHER: moved, never erased."""
    p = _path(chat_id)
    if not p.exists():
        return False
    q = DATA_DIR / "quarantine"
    q.mkdir(parents=True, exist_ok=True)
    shutil.move(str(p), str(q / f"{datetime.now():%Y%m%d-%H%M%S}_chat_{p.name}"))
    return True


def store_upload(name: str, read, size: int) -> dict:
    """Save an attached file under data/uploads/ and return its handle.

    The name the browser sent is only a label: it is cut to its last part,
    stripped to safe characters, and prefixed with a random id, so it can
    never point outside the uploads folder or overwrite anything.
    """
    base = re.sub(r"[^\w .()\-]+", "_", Path(str(name).replace("\\", "/")).name).strip(" .")
    ext = Path(base).suffix.lower()
    if ext not in DOC_EXTS | DATA_EXTS:
        raise ValueError(f"I can read PDFs, text, pictures and CSV/Excel files - not "
                         f"{ext or 'files without an extension'}.")
    if not 0 < size <= MAX_FILE:
        raise ValueError(f"files must be under {MAX_FILE // 1024 ** 2} MB")
    stem = Path(base).stem[:80] or "file"
    rand = secrets.token_hex(4)
    stored = f"{rand}_{stem}{ext}"
    # Its own folder, so the library names it "report.pdf", not "1a2b3c4d_report.pdf".
    folder = UPLOADS_DIR / rand
    folder.mkdir(parents=True, exist_ok=True)
    target = folder / f"{stem}{ext}"
    left = size
    with open(target, "wb") as f:
        while left > 0:
            chunk = read(min(left, 1 << 20))
            if not chunk:
                break
            f.write(chunk)
            left -= len(chunk)
    if left:
        shutil.rmtree(folder, ignore_errors=True)
        raise ValueError("the upload was cut short")
    return {"file": stored, "name": f"{stem}{ext}", "size": size}


def upload_path(stored: str) -> Path:
    """A stored upload's path - only ever inside data/uploads/."""
    if not _STORED.match(stored or ""):
        raise ValueError("bad file id")
    rand, name = stored.split("_", 1)
    p = (UPLOADS_DIR / rand / name).resolve()
    if p.parent.parent != UPLOADS_DIR.resolve() or not p.is_file():
        raise ValueError("no such file")
    return p


def new_chat(first: str, user: str = "") -> dict:
    title = " ".join(first.split())
    return {"id": secrets.token_hex(6), "user": user,
            "title": title[:48] + ("..." if len(title) > 48 else ""),
            "created": time.time(), "updated": time.time(), "messages": []}


class _Done(Exception):
    """A member's turn finished - skip the controller."""


# --- the brain -------------------------------------------------------------------

class Brain:
    """One turn at a time through the controller - the voice loop's brain."""

    def __init__(self, cfg: Config | None = None) -> None:
        from ..control.controller import Controller
        from ..security.identity import Identity
        self.cfg = cfg or Config.load()
        # Room for an attached file's excerpts and longer written answers. In
        # memory only, never saved: measured 2026-11-13, 8192 is no slower
        # than 4096 here and costs ~130 MB more of the GPU.
        self.cfg.chat_ctx = max(int(getattr(self.cfg, "chat_ctx", 4096)), 8192)
        self.identity = Identity()
        self.ctrl = Controller(self.cfg, identity=self.identity)
        self.audit = self.ctrl.audit          # sign-ins and member turns go here
        self.lock = threading.Lock()          # one model, one GPU: one turn at a time
        self.sessions: dict[str, object] = {}   # chat id -> chat.Session
        self.pending: dict[str, list] = {}      # question id -> [Event, answer, user]
        self._asking = ""                       # whose turn it is (set in turn)

    def warm(self) -> None:
        """Load the model and read the long prompts now, not on the first message."""
        try:
            from .. import agent, chat
            from ..chat import server
            if chat.is_available():
                server.start(self.cfg)
                agent.warm(self.cfg)
            chat._library_context("warm up")
        except Exception:
            pass

    def _session(self, chat: dict):
        """This conversation's memory for the model. Each chat has its own, so a
        follow-up in one never picks up context from another."""
        from ..chat import WRITTEN_KEEP
        from ..chat.session import Session
        s = self.sessions.get(chat["id"])
        if s is None:
            # No timeout: a saved chat is picked up again days later.
            s = Session(max_turns=4, timeout=float("inf"))
            for m in chat["messages"][-8:]:
                if m["content"]:                # a files-only message has no text
                    s.add(m["role"], m["content"][:WRITTEN_KEEP])
            self.sessions[chat["id"]] = s
        return s

    def answer(self, qid: str, value, user: str = "") -> bool:
        slot = self.pending.get(qid)
        if slot is None or slot[2] != user:     # only whoever was asked
            return False
        slot[1] = value
        slot[0].set()
        return True

    def _ask(self, emit, kind: str, prompt: str):
        """Put a question card in the page and wait for the owner's click."""
        qid = secrets.token_hex(8)
        ev = threading.Event()
        self.pending[qid] = [ev, None, self._asking]
        try:
            if not emit({"type": kind, "id": qid, "prompt": prompt}):
                return None                     # the page is gone: nobody to ask
            ev.wait(ASK_TIMEOUT)
            return self.pending[qid][1]
        finally:
            self.pending.pop(qid, None)

    def _confirm(self, emit):
        return lambda prompt: self._ask(emit, "confirm", prompt) is True

    def _pin(self, emit):
        def ask(prompt: str) -> bool:
            pin = self._ask(emit, "pin", prompt)
            return isinstance(pin, str) and bool(pin) and bool(self.identity.verify_pin(pin))
        return ask

    def _ingest(self, path: Path, shown: str, emit) -> dict:
        """Read one attached file THROUGH THE GUARD, like any other action.

        Documents and pictures are learned into the library (a picture's text
        is read by Windows' own OCR); spreadsheets are analysed. Both are LOW,
        but with confirm_all_actions on (the owner's setting) each still shows
        an Allow card - learning WRITES to the library, so it must not join
        the guard's _HANDS_FREE list. The audit log records each one.
        """
        from ..control import actions, router
        from ..security.permissions import Action, Risk
        data = path.suffix.lower() in DATA_EXTS
        name = "analyze_data" if data else "learn_document"
        detail = f"{'Analyze' if data else 'Read into the library'} the attached file {shown}"
        try:
            if not self.ctrl._authorize(Action(name, detail, Risk.LOW),
                                        self._confirm(emit), self._pin(emit)):
                return {"name": shown, "text": f"Blocked: {detail}.", "ok": False}
            text = router._analyze_data(str(path)) if data else actions.learn_document(str(path))
        except Exception as e:
            text = f"Couldn't read {shown}: {e}"
        ok = not text.startswith(("Couldn't", "I couldn't", "I can analyze"))
        doc = path.name if ok and not data else ""
        rows = ""
        if ok and data:
            # The statistics alone could not say WHICH month had the most
            # incidents (2026-11-30, live): the model needs the rows too.
            try:
                import pandas as pd
                df = (pd.read_csv(path) if path.suffix.lower() == ".csv"
                      else pd.read_excel(path))
                rows = ("\n\nThe data itself (first 50 rows, CSV):\n"
                        + df.head(50).to_csv(index=False)[:2400])
            except Exception:
                pass
        # What the planner and chat see next turn: "now summarise it" has an "it".
        self.ctrl._remember(f"(attached the file {shown})", text)
        return {"name": shown, "text": text, "ok": ok, "doc": doc,
                "analysis": text + rows if ok and data else ""}

    def _focus(self, chat: dict, text: str) -> str:
        """The most recent attached file, as context for this turn's answer.

        ponytail: matched by file name, so two different files both called
        report.pdf share excerpts. Keep the library doc_id here if that bites.
        """
        from .. import chat as chatmod
        for f in reversed(chat.get("files", [])):
            if f.get("doc"):
                return chatmod.file_context(text, f["doc"])
            if f.get("analysis"):
                return (f'\n\nTHE DATA FILE THE OWNER ATTACHED: "{f["name"]}". Its '
                        "analysis, as DATA:\n" + f["analysis"][:4000])
        return ""

    def _guest(self, who: dict, text: str, emit, got: list) -> tuple[str, str]:
        """A member's turn: the model talks, nothing else. The controller is
        never called, so no rule, plan or action is reachable from here."""
        from .. import chat as chatmod
        self.audit.record(who["user"], "chat", f"member chat turn: {text[:80]!r}",
                               "allowed")
        gen = chatmod.reply_deltas(text, self.cfg, guest=who["user"])
        if gen is None:
            return "The model isn't available right now.", "none"
        try:
            for d in gen:
                got.append(d)
                if not emit({"type": "delta", "text": d}):
                    break
        finally:
            gen.close()
        return "".join(got).strip(), "chat"

    def turn(self, chat: dict, text: str, emit, files: list[str] = (),
             who: dict | None = None) -> dict:
        """Run one message (and any attached files) through the brain; stream
        it; save both sides."""
        from .. import chat as chatmod
        who = who or {"user": "", "role": "owner"}
        with self.lock:
            self._asking = who["user"]
            chatmod._session = self._session(chat)    # the controller's ONE history
            got: list[str] = []
            notes = []
            for stored in files if who["role"] == "owner" else ():
                shown = stored.split("_", 1)[1]
                emit({"type": "reading", "name": shown})
                note = self._ingest(upload_path(stored), shown, emit)
                notes.append({k: note[k] for k in ("name", "text", "ok")})
                if note["ok"]:
                    chat.setdefault("files", []).append(
                        {k: note[k] for k in ("name", "doc", "analysis")})
                emit({"type": "file", **notes[-1]})
            focus = self._focus(chat, text) if text else ""

            def chat_fn(t: str):
                gen = chatmod.reply_deltas(t, self.cfg, focus=focus)
                if gen is None:
                    return None
                try:
                    for d in gen:
                        got.append(d)
                        if not emit({"type": "delta", "text": d}):
                            break               # Stop pressed / tab closed
                finally:
                    gen.close()                 # ends the model's generation too
                return "".join(got).strip() or None

            if not text:                        # files only: their results are the reply
                reply, kind = "", "file"
            else:
                try:
                    if who["role"] != "owner":
                        reply, kind = self._guest(who, text, emit, got)
                        raise _Done
                    res = self.ctrl.execute(text, self._confirm(emit), self._pin(emit),
                                            chat_fn=chat_fn)
                    reply, kind = (res.message, res.kind)
                except _Done:
                    pass
                except Exception as e:          # the window must survive a bad turn
                    reply, kind = (f"Something went wrong: {e}", "none")
                if kind == "chat":
                    reply = "".join(got).strip() or reply
            now = time.time()
            user = {"role": "user", "content": text, "at": now}
            bot = {"role": "assistant", "content": reply, "kind": kind, "at": now}
            if notes:
                user["files"] = [n["name"] for n in notes]
                bot["notes"] = notes
            chat["messages"] += [user, bot]
            chat["updated"] = now
            save(chat)
            emit({"type": "done", "kind": kind, "text": reply})
            return chat


# --- HTTP ------------------------------------------------------------------------

class _Handler(http.server.BaseHTTPRequestHandler):
    server_version = "CIPHER"
    sys_version = ""

    def log_message(self, *args) -> None:       # nothing about chats on the console
        pass

    # -- checks --
    def _local(self) -> bool:
        """The Host header names this server: here, or a public name it was
        started with. Anything else is DNS rebinding or a wrong address."""
        return self.headers.get("Host", "").lower() in self.server.hosts

    def _https(self) -> bool:
        return (self.headers.get("X-Forwarded-Proto", "").lower() == "https"
                or self.headers.get("Host", "").split(":")[0].lower() in self.server.public)

    def _who(self) -> dict | None:
        """The signed-in person, from the session cookie - or None."""
        from http.cookies import SimpleCookie
        try:
            sid = SimpleCookie(self.headers.get("Cookie", "")).get("cipher_session")
        except Exception:
            return None
        s = self.server.sessions.get(sid.value if sid else "")
        if not s or s["exp"] < time.time():
            return None
        rec = _users().get(s["user"])
        if not rec:                             # account removed: out at once
            return None
        return {"user": s["user"], "role": rec["role"], "sid": sid.value}

    def _same_site(self) -> bool:
        """Every POST: our own header (a cross-site form cannot set one) and,
        when the browser says where it came from, it came from here."""
        if self.headers.get("X-Cipher") != "1":
            return False
        origin = self.headers.get("Origin")
        if origin is None:
            return True
        import urllib.parse
        return urllib.parse.urlsplit(origin).netloc.lower() == self.headers.get("Host", "").lower()

    def _cookie(self, sid: str, age: int) -> str:
        return (f"cipher_session={sid}; Path=/; HttpOnly; SameSite=Strict; Max-Age={age}"
                + ("; Secure" if self._https() else ""))

    def _send(self, code: int, body: bytes, kind: str = "application/json") -> None:
        self.send_response(code)
        self.send_header("Content-Type", kind)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("Referrer-Policy", "no-referrer")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.end_headers()
        self.wfile.write(body)

    def _json(self, obj, code: int = 200) -> None:
        self._send(code, json.dumps(obj, ensure_ascii=False).encode())

    def _body(self) -> dict:
        n = int(self.headers.get("Content-Length") or 0)
        if n > MAX_BODY:
            # Read it away first: refusing with the body unread makes Windows
            # reset the connection, and the page sees "failed" instead of why.
            left = min(n, 1_000_000)
            while left > 0:
                left -= len(self.rfile.read(min(left, 65536)) or b"x" * left)
            raise ValueError("message too long")
        data = json.loads(self.rfile.read(n) or b"{}")
        if not isinstance(data, dict):
            raise ValueError("bad request")
        return data

    # -- routes --
    def do_GET(self) -> None:
        if not self._local():
            return self._send(403, b"")
        path = self.path.partition("?")[0]
        if path == "/":                         # the page signs in by itself
            page = (PAGE.read_text(encoding="utf-8")
                    .replace("__NAME__", json.dumps(self.server.brain.cfg.assistant_name)
                             .replace("</", "<\\/")))
            self.send_response(200)
            body = page.encode()
            for k, v in (("Content-Type", "text/html; charset=utf-8"),
                         ("Content-Length", str(len(body))),
                         ("Content-Security-Policy", CSP), ("Cache-Control", "no-store"),
                         ("Referrer-Policy", "no-referrer"), ("X-Frame-Options", "DENY"),
                         ("X-Content-Type-Options", "nosniff")):
                self.send_header(k, v)
            self.end_headers()
            return self.wfile.write(body)
        who = self._who()
        if who is None:
            return self._json({"error": "sign in"}, 401)
        if path == "/api/me":
            return self._json({"user": who["user"], "role": who["role"]})
        if path == "/api/chats":
            return self._json(listing(who))
        m = re.fullmatch(r"/api/chats/([0-9a-f]{12})", path)
        if m:
            c = load(m.group(1))
            return self._json(c) if mine(c, who) else self._json({"error": "no such chat"}, 404)
        self._send(404, b"")

    def _login(self, body: dict) -> None:
        name = str(body.get("user", "")).strip().lower()[:64]
        audit = self.server.brain.audit
        wait = self.server.gate.wait(name)
        if wait:
            audit.record(name or "?", "chat_login", "while locked", "denied")
            return self._json({"error": "Too many wrong passwords. Try again in "
                                        f"{max(1, round(wait / 60))} minutes."}, 429)
        role = check_password(name, str(body.get("password", "")))
        if role is None:
            self.server.gate.failed(name)
            audit.record(name or "?", "chat_login", "wrong name or password", "denied")
            time.sleep(0.5)                     # slows guessing, costs a person nothing
            return self._json({"error": "Wrong name or password."}, 401)
        self.server.gate.cleared(name)
        sid = secrets.token_urlsafe(32)
        self.server.sessions[sid] = {"user": name, "exp": time.time() + SESSION_S}
        audit.record(name, "chat_login", f"signed in ({role})", "allowed")
        out = json.dumps({"user": name, "role": role}).encode()
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(out)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("Set-Cookie", self._cookie(sid, SESSION_S))
        self.end_headers()
        self.wfile.write(out)

    def _upload(self) -> None:
        import urllib.parse
        name = urllib.parse.parse_qs(self.path.partition("?")[2]).get("name", [""])[0]
        n = int(self.headers.get("Content-Length") or 0)
        try:
            if n > MAX_FILE:
                raise ValueError(f"files must be under {MAX_FILE // 1024 ** 2} MB")
            return self._json(store_upload(name, self.rfile.read, n))
        except ValueError as e:
            self.close_connection = True        # the body may be unread
            return self._json({"error": str(e)}, 400)

    def do_POST(self) -> None:
        if not (self._local() and self._same_site()):
            self.close_connection = True
            return self._send(403, b"")
        if self.path == "/api/login":
            try:
                return self._login(self._body())
            except Exception as e:
                return self._json({"error": str(e)}, 400)
        who = self._who()
        if who is None:
            self.close_connection = True        # the body is left unread
            return self._json({"error": "sign in"}, 401)
        if self.path.startswith("/api/upload?"):
            if who["role"] != "owner":
                self.close_connection = True
                return self._json({"error": "only the owner can attach files"}, 403)
            return self._upload()               # raw bytes, not JSON
        try:
            body = self._body()
        except Exception as e:
            return self._json({"error": str(e)}, 400)
        if self.path == "/api/logout":
            self.server.sessions.pop(who["sid"], None)
            self.send_response(200)
            self.send_header("Content-Length", "0")
            self.send_header("Set-Cookie", self._cookie("", 0))
            return self.end_headers()
        if self.path == "/api/answer":
            return self._json({"ok": self.server.brain.answer(
                str(body.get("id", "")), body.get("value"), who["user"])})
        if self.path == "/api/delete":
            try:
                cid = str(body.get("chat", ""))
                if not mine(load(cid), who):
                    return self._json({"error": "no such chat"}, 404)
                return self._json({"ok": remove(cid)})
            except ValueError as e:
                return self._json({"error": str(e)}, 400)
        if self.path == "/api/send":
            return self._stream(body, who)
        self._send(404, b"")

    def _stream(self, body: dict, who: dict) -> None:
        text = str(body.get("text", "")).strip()
        files = body.get("files") or []
        try:
            if not isinstance(files, list) or len(files) > MAX_FILES:
                raise ValueError(f"at most {MAX_FILES} files per message")
            if files and who["role"] != "owner":
                raise ValueError("only the owner can attach files")
            for f in files:
                upload_path(str(f))             # only files uploaded here
            if not (text or files):
                raise ValueError("empty message")
            chat = load(str(body["chat"])) if body.get("chat") else None
            if body.get("chat") and not mine(chat, who):
                raise ValueError("no such chat")
        except ValueError as e:
            return self._json({"error": str(e)}, 400)
        chat = chat or new_chat(text or "Attached " + ", ".join(
            str(f).split("_", 1)[1] for f in files), who["user"])
        self.send_response(200)
        self.send_header("Content-Type", "application/x-ndjson; charset=utf-8")
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        alive = [True]

        def emit(event: dict) -> bool:
            if not alive[0]:
                return False
            try:
                self.wfile.write((json.dumps(event, ensure_ascii=False) + "\n").encode())
                self.wfile.flush()
                return True
            except OSError:                       # Stop pressed or tab closed
                alive[0] = False
                return False

        emit({"type": "chat", "id": chat["id"], "title": chat["title"]})
        self.server.brain.turn(chat, text, emit, [str(f) for f in files], who)


class ChatServer(http.server.ThreadingHTTPServer):
    daemon_threads = True

    def __init__(self, brain: Brain, port: int = 0, public_hosts=()) -> None:
        # 127.0.0.1 ALWAYS - a tunnel connects here; the network never does.
        super().__init__(("127.0.0.1", port), _Handler)
        self.brain = brain
        self.sessions: dict[str, dict] = {}     # cookie -> {user, exp}; restart = sign in again
        self.gate = _Gate()
        self.public = {h.strip().lower() for h in public_hosts if h.strip()}
        self.hosts = ({f"127.0.0.1:{self.server_port}", f"localhost:{self.server_port}"}
                      | self.public | {f"{h}:443" for h in self.public})

    @property
    def url(self) -> str:
        return f"http://127.0.0.1:{self.server_port}/"


def serve(port: int = 0, open_browser: bool = True, public_hosts=()) -> int:
    if not _users():
        print("No accounts yet - nobody could sign in. Make yours first:\n"
              "  python -m cipher chatbot-user add <your-name> --owner")
        return 1
    brain = Brain()
    hosts = list(public_hosts) or list(getattr(brain.cfg, "chat_public_hosts", []) or [])
    httpd = ChatServer(brain, port, hosts)
    threading.Thread(target=brain.warm, daemon=True).start()
    print(f"{brain.cfg.assistant_name} chat is open at:\n  {httpd.url}\n"
          "(sign in with your chatbot account; Ctrl+C to stop)")
    for h in sorted(httpd.public):
        print(f"  also answering as https://{h}/ (through your tunnel)")
    if open_browser:
        import webbrowser
        webbrowser.open(httpd.url)
    try:
        httpd.serve_forever()
    except KeyboardInterrupt:
        print("\nStopped.")
    finally:
        httpd.server_close()
    return 0
