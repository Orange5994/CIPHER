"""Two threads asking for the model server at once must get ONE server.

2026-10-25: the preload and the first question both started llama-server
during the slow load, and two 4B models shared a 6 GB GPU.
Run:  ./.venv/Scripts/python.exe tests/test_server_lock.py
"""

import sys
import threading
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from cipher.chat import server  # noqa: E402

spawned = []


def fake_start(config=None):
    # Stands in for the real _start: slow, and spawns unless a handle exists.
    if server._handle is None:
        spawned.append(1)
        time.sleep(0.3)
        server._handle = object()
    return server._handle


server._start = fake_start
threads = [threading.Thread(target=server.start) for _ in range(4)]
for t in threads:
    t.start()
for t in threads:
    t.join()
server._handle = None
assert len(spawned) == 1, f"{len(spawned)} servers spawned"
print("1 server for 4 concurrent callers - ok")
