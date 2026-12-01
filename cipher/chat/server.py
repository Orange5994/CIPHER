"""The local model server: llama.cpp's llama-server, on 127.0.0.1 only.

`llama-cpp-python` has no official wheel for Python 3.14 (the runtime venv), and
building it needs a CUDA toolchain. The prebuilt llama.cpp release is one
download that already has CUDA, so CIPHER runs its own copy of
`llama-server.exe` and talks to it over 127.0.0.1.

Privacy properties:
  * bound to 127.0.0.1 on a random free port - unreachable from the network;
  * a random bearer token (data/chat_token) so other local processes cannot
    drive it (config.chat_local_token);
  * started and stopped by CIPHER itself, and placed in a Job Object so it
    cannot outlive CIPHER even on a crash.

Rebuilt 2026-10-07; the process-lifecycle code is the recovered original.
"""

from __future__ import annotations

import atexit
import os
import secrets
import socket
import subprocess
import threading
import time
import urllib.error
import urllib.request
from dataclasses import dataclass
from pathlib import Path

from ..config import DATA_DIR, PROJECT_ROOT

LLAMA_DIR = PROJECT_ROOT / "runtime" / "llama"
MODELS_DIR = PROJECT_ROOT / "models"
TOKEN_PATH = DATA_DIR / "chat_token"

# Loading a 2.7 GB model onto the GPU takes ~9s here, more when the disk is
# cold. This is only paid once per CIPHER run.
_STARTUP_TIMEOUT = 90.0


class ChatServerError(RuntimeError):
    pass


@dataclass
class ServerHandle:
    url: str
    token: str
    proc: subprocess.Popen | None
    model: Path


def find_binary() -> Path | None:
    """Locate llama-server.exe inside runtime/llama (layout varies by release)."""
    if not LLAMA_DIR.exists():
        return None
    for name in ("llama-server.exe", "llama-server"):
        hit = next(LLAMA_DIR.rglob(name), None)
        if hit:
            return hit
    return None


def find_model(configured: str = "") -> Path | None:
    """The configured .gguf, or the largest one in models/ (the main model)."""
    if configured:
        p = Path(configured)
        return p if p.is_file() else None
    if not MODELS_DIR.exists():
        return None
    ggufs = [p for p in MODELS_DIR.glob("*.gguf") if p.is_file()]
    return max(ggufs, key=lambda p: p.stat().st_size) if ggufs else None


def is_installed(config=None) -> bool:
    return find_binary() is not None and find_model(
        getattr(config, "chat_model_path", "") if config else "") is not None


def _free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def _load_token() -> str:
    """One random token per install, readable only by this user's processes."""
    if TOKEN_PATH.exists():
        tok = TOKEN_PATH.read_text(encoding="utf-8").strip()
        if tok:
            return tok
    tok = secrets.token_hex(16)
    TOKEN_PATH.parent.mkdir(parents=True, exist_ok=True)
    TOKEN_PATH.write_text(tok, encoding="utf-8")
    return tok


_handle: ServerHandle | None = None

# Every llama-server WE spawned, healthy or not. `_handle` is only set once the
# server answers /health, which left a window of ~9s where a process existed
# that nothing had a reference to - exit during it and 3.4 GB of GPU stayed
# allocated with no parent. Tracking the Popen the instant it exists closes that.
_spawned: list[subprocess.Popen] = []
_cleanup_registered = False

# JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE
_JOB_KILL_ON_CLOSE = 0x2000
_JOB_EXTENDED_LIMIT_INFO = 9
_job = None


def _job_object():
    """A Windows Job Object that kills its children when this process dies.

    atexit only runs on an ORDERLY exit. It does not run when CIPHER is killed
    from Task Manager, when Python crashes, or when the window is force-closed -
    and on Windows the child simply keeps running, holding the GPU. A job object
    is the OS-level version of the same intent: the handle is held open for the
    life of this process, and when it closes for ANY reason Windows terminates
    everything in the job.

    Returns None on non-Windows or if anything goes wrong; the caller still has
    the atexit path, so failing here degrades rather than breaks.
    """
    global _job
    if _job is not None or os.name != "nt":
        return _job
    try:
        import ctypes
        from ctypes import wintypes

        k32 = ctypes.WinDLL("kernel32", use_last_error=True)

        class _BasicLimits(ctypes.Structure):
            _fields_ = [
                ("PerProcessUserTimeLimit", ctypes.c_int64),
                ("PerJobUserTimeLimit", ctypes.c_int64),
                ("LimitFlags", wintypes.DWORD),
                ("MinimumWorkingSetSize", ctypes.c_size_t),
                ("MaximumWorkingSetSize", ctypes.c_size_t),
                ("ActiveProcessLimit", wintypes.DWORD),
                ("Affinity", ctypes.c_void_p),
                ("PriorityClass", wintypes.DWORD),
                ("SchedulingClass", wintypes.DWORD),
            ]

        class _IoCounters(ctypes.Structure):
            _fields_ = [(n, ctypes.c_uint64) for n in
                        ("ReadOperationCount", "WriteOperationCount",
                         "OtherOperationCount", "ReadTransferCount",
                         "WriteTransferCount", "OtherTransferCount")]

        class _ExtendedLimits(ctypes.Structure):
            _fields_ = [
                ("BasicLimitInformation", _BasicLimits),
                ("IoInfo", _IoCounters),
                ("ProcessMemoryLimit", ctypes.c_size_t),
                ("JobMemoryLimit", ctypes.c_size_t),
                ("PeakProcessMemoryUsed", ctypes.c_size_t),
                ("PeakJobMemoryUsed", ctypes.c_size_t),
            ]

        k32.CreateJobObjectW.restype = wintypes.HANDLE
        handle = k32.CreateJobObjectW(None, None)
        if not handle:
            return None
        info = _ExtendedLimits()
        info.BasicLimitInformation.LimitFlags = _JOB_KILL_ON_CLOSE
        if not k32.SetInformationJobObject(
                handle, _JOB_EXTENDED_LIMIT_INFO,
                ctypes.byref(info), ctypes.sizeof(info)):
            k32.CloseHandle(handle)
            return None
        _job = handle
    except Exception:
        _job = None
    return _job


def _adopt(proc: subprocess.Popen) -> None:
    """Put `proc` under the job object so it cannot outlive CIPHER."""
    # The model server is a windowless child: Windows throttles it like any
    # background process (planner 0.63 s -> 0.45 s once opted out, measured).
    from .. import _full_speed
    try:
        _full_speed(int(proc._handle))
    except Exception:
        pass
    job = _job_object()
    if job is None:
        return
    try:
        import ctypes
        k32 = ctypes.WinDLL("kernel32", use_last_error=True)
        k32.AssignProcessToJobObject(job, int(proc._handle))
    except Exception:
        pass            # the atexit path still covers an orderly exit


def _kill(proc: subprocess.Popen) -> None:
    if proc is None or proc.poll() is not None:
        return
    proc.terminate()
    try:
        proc.wait(timeout=10)
    except subprocess.TimeoutExpired:
        proc.kill()
        try:
            proc.wait(timeout=5)
        except subprocess.TimeoutExpired:
            pass


def _healthy(url: str, token: str, timeout: float = 2.0) -> bool:
    req = urllib.request.Request(f"{url}/health",
                                 headers={"Authorization": f"Bearer {token}"})
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            return r.status == 200
    except (urllib.error.URLError, OSError):
        return False


_start_lock = threading.Lock()


def start(config=None) -> ServerHandle:
    """Start llama-server once per CIPHER run and return its handle.

    Locked: on 2026-10-25 the background preload and the owner's first
    question both called this during the slow load, and each spawned a server
    (01:14:01 and 01:14:18). Two 4B models on a 6 GB GPU made every reply slow.
    The second caller now waits for the first one's server.
    """
    with _start_lock:
        return _start(config)


def _start(config=None) -> ServerHandle:
    global _handle
    if _handle is not None and _handle.proc is not None and _handle.proc.poll() is None:
        return _handle
    cfg = config
    binary = find_binary()
    model = find_model(getattr(cfg, "chat_model_path", "") if cfg else "")
    if binary is None or model is None:
        raise ChatServerError("llama-server or the .gguf model is not installed.")

    port = _free_port()
    url = f"http://127.0.0.1:{port}"
    token = _load_token() if getattr(cfg, "chat_local_token", True) else ""
    cmd = [str(binary), "-m", str(model),
           "--host", "127.0.0.1", "--port", str(port),
           "--ctx-size", str(getattr(cfg, "chat_ctx", 4096)),
           "--n-gpu-layers", "99",         # full offload; 2.7 GB fits 6 GB easily
           "--no-webui"]
    if token:
        cmd += ["--api-key", token]

    # Register the cleanup BEFORE anything is spawned. It used to be registered
    # only once the server answered /health, so a CIPHER that exited during the
    # ~9s load left llama-server running - 3.4 GB on a 6 GB GPU, with no parent.
    # Two orphans made an 8s startup take 35s.
    global _cleanup_registered
    if not _cleanup_registered:
        atexit.register(stop)
        _cleanup_registered = True

    # Keep the model server's own chatter out of CIPHER's console.
    proc = subprocess.Popen(
        cmd, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
        cwd=str(binary.parent),
        creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
    )
    # Tracked and adopted IMMEDIATELY - before the health wait, before anything
    # can raise. From here on there is no path that loses this process.
    _spawned.append(proc)
    _adopt(proc)

    deadline = time.time() + _STARTUP_TIMEOUT
    while time.time() < deadline:
        if proc.poll() is not None:
            _spawned.remove(proc)
            raise ChatServerError(
                f"llama-server exited immediately (code {proc.returncode}). "
                "If Windows Smart App Control blocked it, see the README.")
        if _healthy(url, token):
            _handle = ServerHandle(url, token, proc, model)
            return _handle
        time.sleep(0.5)

    _kill(proc)                     # was terminate() with no wait or kill
    if proc in _spawned:
        _spawned.remove(proc)
    raise ChatServerError(
        f"llama-server did not become healthy within {_STARTUP_TIMEOUT:.0f}s.")


def stop() -> None:
    """Shut the server down. Registered with atexit before anything is spawned.

    Works from `_spawned` rather than `_handle`, because a process that never
    became healthy has no handle and was exactly what used to be left behind.
    """
    global _handle
    _handle = None
    for proc in list(_spawned):
        try:
            _kill(proc)
        except Exception:
            pass
        finally:
            if proc in _spawned:
                _spawned.remove(proc)
