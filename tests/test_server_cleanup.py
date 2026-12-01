"""The chat server must never outlive CIPHER.

Run:  ./.venv/Scripts/python.exe tests/test_server_cleanup.py

A leaked llama-server holds ~3.4 GB on a 6 GB GPU; two of them turned an 8s
startup into 35s while benchmarking on 2026-09-16. There were three ways to
leak one and they needed different fixes, so all three are checked here.

No model is loaded: the mechanism is exercised with a trivial sleeping process,
which is the part that was wrong. The real thing is verified by using it.
"""

from __future__ import annotations

import subprocess
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from cipher.chat import server  # noqa: E402

ok = bad = 0


def check(label: str, cond: bool) -> None:
    global ok, bad
    if cond:
        ok += 1
        print(f"  ok   {label}")
    else:
        bad += 1
        print(f"  FAIL {label}")


def sleeper() -> subprocess.Popen:
    """A stand-in for llama-server: starts fast, then just sits there."""
    return subprocess.Popen(
        [sys.executable, "-c", "import time; time.sleep(120)"],
        stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
        creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
    )


print("\n1. a process that never became healthy is still killed")
# THE ORIGINAL BUG: `_handle` was only set once /health answered, and stop()
# worked from `_handle` - so a server still loading was invisible to cleanup.
p = sleeper()
server._spawned.append(p)
server._handle = None                       # exactly the mid-startup state
server.stop()
check("stop() kills a process with no ServerHandle", p.poll() is not None)
check("_spawned is emptied", not server._spawned)

print("\n2. cleanup survives being called at odd moments")
# atexit registration itself is ordering, not state, so what is checked here is
# that the flag exists and that stop() is harmless whenever it runs - atexit
# calls it on every exit, including runs that never touched the chat model.
check("the module tracks whether cleanup was registered",
      isinstance(getattr(server, "_cleanup_registered", None), bool))
server.stop()
server.stop()
check("stop() is safe when nothing was ever started, and is idempotent",
      not server._spawned and server._handle is None)

print("\n3. _kill is safe on a process that is already gone")
p = sleeper()
p.kill()
p.wait(timeout=10)
server._kill(p)                              # must not raise
check("killing an already-dead process is a no-op", p.poll() is not None)

print("\n4. the job object exists, so a CRASH cleans up too")
# atexit does not run when CIPHER is killed from Task Manager or crashes. The
# job object is the OS-level backstop: verified for real by force-killing a
# parent holding a live llama-server, which died with it.
job = server._job_object()
if sys.platform == "win32":
    check("a Windows job object was created", job is not None)
    p = sleeper()
    server._adopt(p)
    check("adopting a process does not disturb it", p.poll() is None)
    server._kill(p)
else:
    check("non-Windows: no job object, atexit still covers it", job is None)

print(f"\n  {ok}/{ok + bad} correct, {bad} wrong\n")
sys.exit(1 if bad else 0)
