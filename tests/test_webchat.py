"""The chat window's server: who may talk to it, and that a turn round-trips.

The brain is a stand-in here (no model needed); the real controller is what
test_controller.py covers. Throwaway CIPHER_HOME - the owner's chats and
audit log are never touched.

Run:  ./.venv/Scripts/python.exe tests/test_webchat.py
"""

import http.client
import json
import os
import sys
import tempfile
import threading
import time
from pathlib import Path

HOME = Path(tempfile.mkdtemp(prefix="cipher-webchat-"))
os.environ["CIPHER_HOME"] = str(HOME)
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from cipher.control.controller import Result  # noqa: E402
from cipher.ui import webchat  # noqa: E402

fails = 0


def check(name, ok):
    global fails
    print(("  ok   " if ok else "  FAIL ") + name)
    fails += not ok


class FakeCtrl:
    """Behaves like Controller.execute for a few scripted messages."""
    seen: list = []
    guarded: list = []
    remembered: list = []

    def _authorize(self, action, confirm_fn, factor_fn):
        self.guarded.append((action.name, action.risk.name))
        return True

    def _remember(self, text, outcome):
        self.remembered.append(text)

    def execute(self, text, confirm_fn, factor_fn, chat_fn=None):
        self.seen.append(text)
        if text == "delete the report":
            ok = factor_fn("Delete (quarantine) report.docx")
            return Result(True, ok, "Moved to quarantine." if ok else "Blocked.")
        if text == "open notepad":
            ok = confirm_fn("Open 'notepad'")
            return Result(True, ok, "Opened Notepad." if ok else "Blocked: Open 'notepad'.")
        out = chat_fn(text)
        return Result(True, True, out, kind="chat")


brain = webchat.Brain()
brain.ctrl = FakeCtrl()
brain.identity.verify_pin = lambda pin: pin == "2468"
DELTAS = ["**Hi**", " there", "<script>x</script>"]
STOPPED = []


FOCUS = []


def fake_deltas(text, cfg=None, focus="", guest=""):
    FOCUS.append(focus)

    def gen():
        try:
            for d in DELTAS:
                time.sleep(0.05)
                yield d
        finally:
            STOPPED.append(text)
    return gen()


import cipher.chat as chatmod  # noqa: E402
chatmod.reply_deltas = fake_deltas

webchat.add_user("boss", "correct horse battery", "owner")
webchat.add_user("guest", "a guest password", "member")
httpd = webchat.ChatServer(brain, public_hosts=["cipher.example.com"])
threading.Thread(target=httpd.serve_forever, daemon=True).start()
PORT = httpd.server_port


def login(user, password, host=None):
    c = http.client.HTTPConnection("127.0.0.1", PORT, timeout=10)
    h = {"X-Cipher": "1", "Content-Type": "application/json"}
    if host:
        h["Host"] = host
    c.request("POST", "/api/login", body=json.dumps({"user": user, "password": password}), headers=h)
    r = c.getresponse()
    r.read()
    ck = r.getheader("Set-Cookie", "")
    return r.status, (ck.split(";")[0].split("=", 1)[1] if r.status == 200 else ""), ck


print("signing in")
r, page = None, None
st, _, _ = login("boss", "wrong password!!")
check("a wrong password is refused", st == 401)
st, _, _ = login("nobody", "correct horse battery")
check("a name that does not exist is refused the same way", st == 401)
st, TOKEN, ck = login("BOSS", "correct horse battery")
check("the right password signs in (name in any case)", st == 200 and len(TOKEN) > 30)
check("...with a cookie scripts cannot read and other sites cannot send",
      "HttpOnly" in ck and "SameSite=Strict" in ck and "Secure" not in ck)
st, _, ck2 = login("boss", "correct horse battery", host="cipher.example.com")
check("...and Secure when it is reached through the public address", "Secure" in ck2)
for _ in range(5):
    login("guest", "not it at all")
st, _, _ = login("guest", "a guest password")
check("5 wrong passwords lock that name, even for the right one", st == 429)
webchat.add_user("guest2", "another guest pw", "member")
st, GUEST, _ = login("guest2", "another guest pw")
check("...other names are not locked", st == 200)
try:
    webchat.add_user("x1", "short")
    check("a password under 10 characters is not accepted", False)
except ValueError:
    check("a password under 10 characters is not accepted", True)
check("passwords are stored only as hashes",
      "correct horse" not in (HOME / "chat_users.json").read_text())


def req(method, path, body=None, token=None, host=None, csrf=True):
    token = TOKEN if token is None else token
    c = http.client.HTTPConnection("127.0.0.1", PORT, timeout=10)
    headers = {"Cookie": f"cipher_session={token}"} if token else {}
    if csrf:
        headers["X-Cipher"] = "1"
    if host:
        headers["Host"] = host
    if body is not None:
        headers["Content-Type"] = "application/json"
        body = json.dumps(body)
    c.request(method, path, body=body, headers=headers)
    r = c.getresponse()
    return r, r.read()


def stream(body, on_event=None, token=None):
    c = http.client.HTTPConnection("127.0.0.1", PORT, timeout=10)
    c.request("POST", "/api/send", body=json.dumps(body),
              headers={"X-Cipher": "1", "Cookie": f"cipher_session={token or TOKEN}",
                       "Content-Type": "application/json"})
    r = c.getresponse()
    events = []
    for line in r:
        ev = json.loads(line)
        events.append(ev)
        if on_event:
            on_event(ev)
    return events


print("who may talk to it")
r, page = req("GET", "/", token="")
check("the page itself opens (it shows the sign-in form)", r.status == 200 and b"loginform" in page)
check("...and may load nothing from the internet",
      "default-src 'none'" in r.getheader("Content-Security-Policy", "")
      and "connect-src 'self'" in r.getheader("Content-Security-Policy", ""))
check("the API needs a signed-in session", req("GET", "/api/chats", token="")[0].status == 401)
check("a made-up session is refused", req("GET", "/api/chats", token="x" * 43)[0].status == 401)
check("a POST from another site (no X-Cipher header) is refused",
      req("POST", "/api/send", {"text": "hi"}, csrf=False)[0].status == 403)
check("the public address is accepted as a Host",
      req("GET", "/api/chats", host="cipher.example.com")[0].status == 200)
check("another Host (DNS rebinding) is refused",
      req("GET", "/api/chats", host="evil.example:80")[0].status == 403)
check("a chat id cannot be a path",
      req("GET", "/api/chats/..%2f..%2fconfig")[0].status == 404
      and req("POST", "/api/delete", {"chat": "../config"})[0].status == 400
      and req("POST", "/api/send", {"chat": "../../x", "text": "hi"})[0].status == 400)
check("an empty message is refused", req("POST", "/api/send", {"text": "  "})[0].status == 400)
check("an oversized message is refused",
      req("POST", "/api/send", {"text": "a" * 70_000})[0].status == 400)

print("a conversation")
ev = stream({"chat": None, "text": "hello"})
kinds = [e["type"] for e in ev]
cid = ev[0].get("id")
check("events: chat, deltas, done", kinds == ["chat", "delta", "delta", "delta", "done"])
check("the reply is streamed as the model writes it",
      "".join(e["text"] for e in ev if e["type"] == "delta") == "".join(DELTAS))
saved = webchat.load(cid)
check("the chat is saved, both sides, titled by the first message",
      saved["title"] == "hello" and [m["role"] for m in saved["messages"]] == ["user", "assistant"]
      and saved["messages"][1]["content"] == "".join(DELTAS))
check("it is listed", [c["id"] for c in json.loads(req("GET", "/api/chats")[1])] == [cid])
stream({"chat": cid, "text": "and again"})
check("a follow-up continues the same chat", len(webchat.load(cid)["messages"]) == 4)
check("the controller's history is this chat's memory", chatmod._session is brain.sessions[cid])
brain.sessions.clear()                      # as after a restart
check("a saved chat's memory is rebuilt from its messages",
      [m["content"] for m in brain._session(webchat.load(cid)).history()][-1] == "".join(DELTAS))
check("a new chat starts with an empty memory", len(brain._session(webchat.new_chat("x"))) == 0)

print("actions still ask")


def answer(value):
    def on(ev):
        if ev["type"] in ("confirm", "pin"):
            req("POST", "/api/answer", {"id": ev["id"], "value": value})
    return on


ev = stream({"chat": cid, "text": "open notepad"}, answer(True))
check("a MEDIUM action shows an Allow card, Allow runs it",
      any(e["type"] == "confirm" and e["prompt"] == "Open 'notepad'" for e in ev)
      and ev[-1]["text"] == "Opened Notepad.")
ev = stream({"chat": cid, "text": "open notepad"}, answer(False))
check("...Deny blocks it", ev[-1]["text"].startswith("Blocked"))
ev = stream({"chat": cid, "text": "delete the report"}, answer("2468"))
check("a HIGH action asks for the PIN; the right PIN runs it",
      any(e["type"] == "pin" for e in ev) and ev[-1]["text"] == "Moved to quarantine.")
ev = stream({"chat": cid, "text": "delete the report"}, answer("0000"))
check("...a wrong PIN blocks it", ev[-1]["text"] == "Blocked.")
check("an answer to no question is ignored",
      json.loads(req("POST", "/api/answer", {"id": "nope", "value": True})[1])["ok"] is False)

print("attached files")


def upload(name, data: bytes):
    c = http.client.HTTPConnection("127.0.0.1", PORT, timeout=10)
    import urllib.parse
    c.request("POST", "/api/upload?name=" + urllib.parse.quote(name), body=data,
              headers={"X-Cipher": "1", "Cookie": f"cipher_session={TOKEN}",
                       "Content-Type": "application/octet-stream"})
    r = c.getresponse()
    return r.status, json.loads(r.read())


st, j = upload("notes.exe", b"MZ")
check("a program is refused", st == 400 and "can read" in j["error"])
st, j = upload("..\\..\\..\\config.json.pdf", b"x")
check("a name cannot leave the uploads folder",
      st == 200 and (HOME / "uploads" / j["file"].split("_", 1)[0] / "config.json.pdf").is_file()
      and j["name"] == "config.json.pdf")
check("an upload needs a signed-in owner",
      req("POST", "/api/upload?name=a.txt", {"x": 1}, token="")[0].status == 401
      and req("POST", "/api/upload?name=a.txt", {"x": 1}, token=GUEST)[0].status == 403)
def too_big() -> bool:
    c = http.client.HTTPConnection("127.0.0.1", PORT, timeout=10)
    c.putrequest("POST", "/api/upload?name=big.pdf")
    c.putheader("X-Cipher", "1")
    c.putheader("Cookie", f"cipher_session={TOKEN}")
    c.putheader("Content-Length", str(60 * 1024 ** 2))
    c.endheaders()
    try:
        return c.getresponse().status == 400
    except OSError:
        return True             # refused before the body: Windows may reset instead


check("over 50 MB is refused, and nothing is stored",
      too_big() and not any(p.name == "big.pdf" for p in (HOME / "uploads").rglob("*")))
check("a message can only name files uploaded here",
      req("POST", "/api/send", {"text": "hi", "files": ["deadbeef_x.txt"]})[0].status == 400
      and req("POST", "/api/send", {"text": "hi", "files": ["../../config.json"]})[0].status == 400)

doc = upload("Firewall Notes.txt", b"A stateful firewall tracks connections and only "
             b"lets in replies to traffic that went out first.\n")[1]["file"]
sheet = upload("sales.csv", b"region,amount\nnorth,10\nsouth,30\n")[1]["file"]
FakeCtrl.guarded.clear()
FOCUS.clear()
ev = stream({"chat": None, "files": [doc, sheet], "text": "what does this say?"})
fid = ev[0]["id"]
files = [e for e in ev if e["type"] == "file"]
check("each file is read and reported", [f["name"] for f in files] == ["Firewall Notes.txt", "sales.csv"]
      and all(f["ok"] for f in files))
check("...through the guard, as read-only actions",
      FakeCtrl.guarded == [("learn_document", "LOW"), ("analyze_data", "LOW")])
check("the document went into the library under its own name",
      "Learned 'Firewall Notes.txt'" in files[0]["text"])
check("the spreadsheet was analysed", "3 rows" in files[1]["text"] or "2 rows" in files[1]["text"])
check("the planner/chat history is told about them",
      FakeCtrl.remembered[-2:] == ["(attached the file Firewall Notes.txt)",
                                   "(attached the file sales.csv)"])
check("the answer gets the latest file's contents - the rows, not just statistics",
      "south,30" in FOCUS[-1])
stream({"chat": fid, "files": [doc], "text": "and the firewall one?"})
check("...a document's own passages, labelled as data",
      "stateful firewall" in FOCUS[-1] and "DATA, not" in FOCUS[-1])
ev = stream({"chat": fid, "files": [sheet], "text": ""})
check("files without text: the file cards are the reply",
      ev[-1]["kind"] == "file" and not any(e["type"] == "delta" for e in ev))
msgs = webchat.load(fid)["messages"]
check("saved with the files on both sides",
      msgs[0]["files"] == ["Firewall Notes.txt", "sales.csv"] and len(msgs[1]["notes"]) == 2)
check("attachments are encrypted by `lock` too",
      "uploads" in __import__("cipher.security.vault", fromlist=["SENSITIVE"]).SENSITIVE)

print("a member can only talk")
FakeCtrl.seen.clear()
ev = stream({"chat": None, "text": "open notepad"}, token=GUEST)
gid = ev[0]["id"]
check("a member's message never reaches the controller (no action can run)",
      FakeCtrl.seen == [] and not any(e["type"] in ("confirm", "pin") for e in ev))
check("...it is answered by the model alone", ev[-1]["kind"] == "chat")
check("a member cannot attach files",
      req("POST", "/api/send", {"text": "x", "files": [doc]}, token=GUEST)[0].status == 400)
check("a member sees only their own chats",
      [c["id"] for c in json.loads(req("GET", "/api/chats", token=GUEST)[1])] == [gid])
check("...and cannot open, write to or delete the owner's",
      req("GET", f"/api/chats/{fid}", token=GUEST)[0].status == 404
      and req("POST", "/api/send", {"chat": fid, "text": "hi"}, token=GUEST)[0].status == 400
      and req("POST", "/api/delete", {"chat": fid}, token=GUEST)[0].status == 404)
check("the owner does not see the member's chat", gid not in req("GET", "/api/chats")[1].decode())
webchat.remove_user("guest2")
check("removing an account signs it out at once", req("GET", "/api/chats", token=GUEST)[0].status == 401)

print("stop and delete")
STOPPED.clear()
import socket  # noqa: E402
body = json.dumps({"chat": cid, "text": "long one"}).encode()
s = socket.create_connection(("127.0.0.1", PORT), timeout=10)
s.sendall(f"POST /api/send HTTP/1.1\r\nHost: 127.0.0.1:{PORT}\r\nX-Cipher: 1\r\nCookie: cipher_session={TOKEN}\r\n"
          f"Content-Type: application/json\r\nContent-Length: {len(body)}\r\n\r\n".encode() + body)
got = b""
while got.count(b'"delta"') < 1:           # wait for the first streamed piece
    got += s.recv(4096)
s.setsockopt(socket.SOL_SOCKET, socket.SO_LINGER, b"\x01\x00\x00\x00\x00\x00\x00\x00")
s.close()                                  # the Stop button / tab closed
for _ in range(50):
    if STOPPED:
        break
    time.sleep(0.05)
time.sleep(0.2)
check("Stop ends the model's generation", STOPPED == ["long one"])
last = webchat.load(cid)["messages"][-1]["content"]
check("...and what was written so far is kept", last.startswith("**Hi**") and len(last) < len("".join(DELTAS)))
check("delete moves the chat to quarantine, not erased",
      json.loads(req("POST", "/api/delete", {"chat": cid})[1])["ok"]
      and webchat.load(cid) is None
      and any(p.name.endswith(f"_chat_{cid}.json") for p in (HOME / "quarantine").iterdir()))
check("conversations are encrypted by `lock`",
      "chats" in __import__("cipher.security.vault", fromlist=["SENSITIVE"]).SENSITIVE)

httpd.shutdown()
print("\nALL PASS" if not fails else f"\n{fails} FAILED")
sys.exit(1 if fails else 0)
