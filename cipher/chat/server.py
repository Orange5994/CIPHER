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
    if not LLAMA_DIR.exists():
        return None
    for name in ("llama-server.exe", "llama-server"):
        hit = next(LLAMA_DIR.rglob(name), None)
        if hit:
            return hit
    return None


def find_model(configured: str = "") -> Path | None:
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
    if TOKEN_PATH.exists():
        tok = TOKEN_PATH.read_text(encoding="utf-8").strip()
        if tok:
            return tok
    tok = secrets.token_hex(16)
    TOKEN_PATH.parent.mkdir(parents=True, exist_ok=True)
    TOKEN_PATH.write_text(tok, encoding="utf-8")
    return tok


_handle: ServerHandle | None = None

_spawned: list[subprocess.Popen] = []
_cleanup_registered = False

_JOB_KILL_ON_CLOSE = 0x2000
_JOB_EXTENDED_LIMIT_INFO = 9
_job = None


def _job_object():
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
        pass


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
           "--n-gpu-layers", "99",
           "--no-webui"]
    if token:
        cmd += ["--api-key", token]

    global _cleanup_registered
    if not _cleanup_registered:
        atexit.register(stop)
        _cleanup_registered = True

    proc = subprocess.Popen(
        cmd, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
        cwd=str(binary.parent),
        creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
    )
    _spawned.append(proc)
    _adopt(proc)

    deadline = time.time() + _STARTUP_TIMEOUT
    while time.time() < deadline:
        if proc.poll() is not None:
            _spawned.remove(proc)
            raise ChatServerError(
                f"llama-server exited immediately (code {proc.returncode}). "
                "Windows Smart App Control may have blocked it.")
        if _healthy(url, token):
            _handle = ServerHandle(url, token, proc, model)
            return _handle
        time.sleep(0.5)

    _kill(proc)
    if proc in _spawned:
        _spawned.remove(proc)
    raise ChatServerError(
        f"llama-server did not become healthy within {_STARTUP_TIMEOUT:.0f}s.")


def stop() -> None:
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
