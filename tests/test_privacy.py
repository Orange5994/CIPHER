"""Nothing leaves this laptop. Checked, not asserted.

Run:  ./.venv/Scripts/python.exe tests/test_privacy.py

A guard is installed on Python's socket layer BEFORE CIPHER is imported. Every
connect and every DNS lookup is inspected; anything that is not this machine
(127.0.0.1 / ::1 / localhost) is recorded and blocked. Then CIPHER is driven
through everything it does - commands, the library, analysis, the news
briefing, scans, the planner/chat path - and the test FAILS if a single
outbound attempt was made. With the chat model installed, the real
llama-server is started and spoken to as well (loopback, so it is allowed).

Rebuilt 2026-10-07 after the original was lost.
"""

import os
import socket
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

# --- the guard --------------------------------------------------------------
attempts: list[str] = []
_LOCAL = {"127.0.0.1", "::1", "localhost", "0.0.0.0", ""}


def _local(host) -> bool:
    h = str(host).strip("[]").lower()
    return h in _LOCAL or h.startswith("127.") or h == socket.gethostname().lower()


_connect, _connect_ex = socket.socket.connect, socket.socket.connect_ex
_getaddrinfo = socket.getaddrinfo


def _check(addr):
    host = addr[0] if isinstance(addr, tuple) else addr
    if not _local(host):
        attempts.append(f"connect {addr}")
        raise ConnectionRefusedError(f"test_privacy blocked outbound {addr}")


socket.socket.connect = lambda self, addr: (_check(addr), _connect(self, addr))[1]
socket.socket.connect_ex = lambda self, addr: (_check(addr), _connect_ex(self, addr))[1]


def _guarded_getaddrinfo(host, *a, **k):
    if not _local(host):
        attempts.append(f"dns {host}")
        raise socket.gaierror(f"test_privacy blocked DNS lookup of {host}")
    return _getaddrinfo(host, *a, **k)


socket.getaddrinfo = _guarded_getaddrinfo

# --- CIPHER, in a throwaway home, with the owner's REAL privacy settings ------
REAL = __import__("json").loads((ROOT / "data" / "config.json").read_text(encoding="utf-8"))
HOME = Path(tempfile.mkdtemp(prefix="cipher-priv-"))
os.environ["CIPHER_HOME"] = str(HOME)
(HOME / "config.json").write_text(__import__("json").dumps(REAL), encoding="utf-8")

import cipher  # noqa: E402
from cipher.config import Config  # noqa: E402
from cipher.control import actions, news  # noqa: E402
from cipher.control.controller import Controller  # noqa: E402

fails = 0


def check(name, ok):
    global fails
    print(("  ok   " if ok else "  FAIL ") + name)
    fails += not ok


print("settings")
cfg = Config.load()
check("airplane_mode is ON", cfg.airplane_mode)
# 2026-11-01: the owner turned web access ON, behind the gateway (web.py). This
# test still proves nothing leaves WITHOUT the owner's say-so: every web action
# is declined below, and every other connect must still be zero.
print(f"  (web access is {'ON - every web request is declined here' if cfg.allow_web else 'OFF'})")
check("Hugging Face is forced offline", os.environ.get("HF_HUB_OFFLINE") == "1")
check("telemetry is disabled", os.environ.get("HF_HUB_DISABLE_TELEMETRY") == "1")
check("the chat server binds to 127.0.0.1 only",
      '"--host", "127.0.0.1"' in (ROOT / "cipher/chat/server.py").read_text(encoding="utf-8"))

print("\ndriving CIPHER")
ctl = Controller(cfg)
# Approve everything EXCEPT going online - the owner saying no must keep it shut.
_WEB = ("world_brief", "web_search", "read_page", "research", "headlines", "web")
yes = lambda p: not any(w in p.lower() for w in _WEB)
no_pin = lambda p: False
doc = HOME / "notes.md"
doc.write_text("Private notes about my project plans.\n")
csv = HOME / "d.csv"
csv.write_text("a,b\n1,2\n3,4\n")
for cmd in ["what time is it", "what's the date", f"list the files in {HOME}",
            "how much disk space is left", f"analyze {csv}", "take a screenshot",
            "scan 8.8.8.8", "scan example.com", "how was your day",
            "what's happening in the world today",
            "search the web for the Kronos terminal"]:
    r = ctl.execute(cmd, yes, no_pin)
    print(f"  {cmd!r:42} -> {r.message[:70]!r}")
print(" ", actions.learn_document(str(doc))[:70])
print(" ", actions.ask_library("project plans")[:70])
if not cfg.allow_web:
    print(" ", news.brief("world")[:70])
    check("news refuses while allow_web is off", news.brief("world").startswith("Web access is off"))
# Something other than the gateway trying to go online is refused at the
# socket, whatever allow_web says.
import urllib.request  # noqa: E402
_hits = len(attempts)
try:
    urllib.request.urlopen("https://example.org", timeout=3)
    check("a non-gateway urlopen is refused", False)
except Exception as e:
    check("a non-gateway urlopen is refused", "gateway" in str(e) or len(attempts) > _hits)
del attempts[_hits:]        # that one was the test's own probe, refused as it should be

try:
    from cipher import chat
    if chat.is_available():
        out = chat.reply("Say hello in five words.", cfg)
        print(f"  local model replied: {out!r}")
        check("the local model answered over loopback", bool(out))
    else:
        print("  (chat model not installed yet - skipped)")
finally:
    from cipher.chat import server
    server.stop()

print()
check(f"ZERO outbound connections or DNS lookups ({len(attempts)} attempted)", not attempts)
for a in attempts:
    print("     ->", a)
print("\nALL PASS - nothing left this laptop" if not fails else f"\n{fails} FAILED")
sys.exit(1 if fails else 0)
