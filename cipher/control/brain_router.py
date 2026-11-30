from __future__ import annotations

import re
from difflib import SequenceMatcher
from pathlib import Path

from ..security.permissions import Action, Risk
from . import actions
from .router import (IMAGE_EXTS, Task, _analyze_data, _checkup,
                     _describe_image, _listening, _port_scan,
                     _RESTARTABLE, _SCAN_STOPWORDS)

MIN_CONFIDENCE = 0.60
MIN_CONFIDENCE_HIGH = 0.90


MAX_SLOT = 200
TARGET_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._:-]{0,99}$")


COPY_SLOTS = {"analyze_data", "identify_object", "learn_document", "ask_library",
              "list_dir", "open_app", "open_url", "make_folder",
              "quarantine", "port_scan"}


def _recover_span(text: str, arg: str, min_ratio: float,
                  token_only: bool = False) -> str | None:
    norm = " ".join(text.split())
    needle = " ".join(arg.split())
    toks = norm.split(" ")

    if not token_only and needle.lower() in norm.lower():
        i = norm.lower().index(needle.lower())
        return norm[i:i + len(needle)]

    best, best_ratio = None, 0.0
    for i in range(len(toks)):
        for j in range(i + 1, (i + 2) if token_only else (len(toks) + 1)):
            cand = " ".join(toks[i:j]).strip(".,!?;")
            if not cand:
                continue
            if abs(len(cand) - len(needle)) > max(8, len(needle) * 0.6):
                continue
            ratio = SequenceMatcher(None, cand.lower(), needle.lower()).ratio()
            if ratio > best_ratio:
                best, best_ratio = cand, ratio
    return best if best_ratio >= min_ratio else None


def _plausible(arg: str) -> bool:
    if not arg or len(arg) > MAX_SLOT:
        return False
    if len(arg) > 24 and len(set(arg)) <= 4:
        return False
    return True


_BRIGHTNESS_LEVELS = {"up": 90, "down": 30, "max": 100, "min": 10}


def _brightness(arg: str) -> Task | None:
    level = _BRIGHTNESS_LEVELS.get(arg.strip().lower())
    if level is None:
        digits = "".join(c for c in arg if c.isdigit())
        if not digits:
            return None
        level = max(0, min(100, int(digits)))
    return Task(Action("set_brightness", f"Set brightness to {level}%", Risk.MEDIUM),
                lambda lv=level: actions.set_brightness(lv))


def _open(name: str, target: str) -> Task | None:
    low = target.lower()
    if name == "open_url" or low.startswith(("http://", "https://", "www.")):
        if actions.web_address(target) is None:
            return None
        return Task(Action("open_url", f"Open {target} in the browser", Risk.MEDIUM),
                    lambda u=target: actions.open_url(u))
    return Task(Action("open_app", f"Open '{target}'", Risk.MEDIUM),
                lambda a=target: actions.open_app(a))


def build(name: str, arg: str | None) -> Task | None:
    if arg is not None and not _plausible(arg):
        return None
    if name == "get_time":
        return Task(Action("get_time", "Tell the current time", Risk.LOW),
                    actions.get_time)
    if name == "get_date":
        return Task(Action("get_date", "Tell today's date", Risk.LOW),
                    actions.get_date)
    if name == "disk_usage":
        return Task(Action("disk_usage", "Report free disk space", Risk.LOW),
                    actions.disk_usage)
    if name == "screenshot":
        return Task(Action("screenshot", "Take a screenshot", Risk.LOW),
                    actions.screenshot)
    if name == "listening_ports":
        return Task(Action("listening_ports", "List this machine's listening ports",
                           Risk.LOW), lambda: _listening())
    if name == "security_checkup":
        return Task(Action("security_checkup", "Run a local security checkup",
                           Risk.LOW), lambda: _checkup())

    if name == "analyze_data" and arg:
        if Path(arg).suffix.lower() in IMAGE_EXTS:
            return Task(Action("identify_object", f"Identify the object in {arg}",
                               Risk.LOW), lambda p=arg: _describe_image(p))
        return Task(Action("analyze_data", f"Analyze the dataset {arg}", Risk.LOW),
                    lambda p=arg: _analyze_data(p))
    if name == "identify_object" and arg:
        return Task(Action("identify_object", f"Identify the object in {arg}",
                           Risk.LOW), lambda p=arg: _describe_image(p))
    if name == "learn_document" and arg:
        return Task(Action("learn_document", f"Learn from the document {arg}",
                           Risk.LOW), lambda p=arg: actions.learn_document(p))
    if name == "ask_library" and arg:
        return Task(Action("ask_library", f"Answer from the library: {arg}",
                           Risk.LOW), lambda q=arg: actions.ask_library(q))
    if name == "list_dir" and arg:
        return Task(Action("list_dir", f"List the contents of {arg}", Risk.LOW),
                    lambda p=arg: actions.list_dir(p))

    if name == "type_text":
        return None
    if name == "set_volume" and arg in {"up", "down", "mute"}:
        detail = {"up": "Turn the volume up", "down": "Turn the volume down",
                  "mute": "Toggle mute"}[arg]
        return Task(Action("set_volume", detail, Risk.MEDIUM),
                    lambda d=arg: actions.set_volume(d))
    if name == "set_brightness" and arg:
        return _brightness(arg)
    if name == "window" and arg in {"minimize", "maximize", "restore", "minimize_all"}:
        detail = {"minimize": "Minimize the window", "maximize": "Maximize the window",
                  "restore": "Restore the window",
                  "minimize_all": "Show the desktop"}[arg]
        return Task(Action("window", detail, Risk.MEDIUM),
                    lambda m=arg: actions.window(m))
    if name in {"open_app", "open_url"} and arg:
        return _open(name, arg)
    if name == "make_folder" and arg:
        return Task(Action("make_folder", f"Create a folder at {arg}", Risk.MEDIUM),
                    lambda p=arg: actions.make_folder(p))
    if name == "lock_screen":
        return Task(Action("lock_screen", "Lock the screen", Risk.MEDIUM),
                    actions.lock_screen)

    if name == "quarantine" and arg:
        return Task(Action("quarantine", f"Delete (quarantine) {arg}", Risk.HIGH),
                    lambda p=arg: actions.quarantine(p))
    if name == "power_shutdown":
        return Task(Action("power_shutdown", "Shut down the computer", Risk.HIGH),
                    lambda: actions.power("shutdown"))
    if name == "power_restart":
        return Task(Action("power_restart", "Restart the computer", Risk.HIGH),
                    lambda: actions.power("restart"))
    if name == "port_scan" and arg:
        if arg.lower() in _SCAN_STOPWORDS or not TARGET_RE.match(arg):
            return None
        return Task(Action("port_scan", f"Port-scan {arg} (authorized targets only)",
                           Risk.HIGH, target=arg),
                    lambda t=arg: _port_scan(t))

    return None


_SMALL_TALK = re.compile(
    r"\bhow\s+(?:was|is|are|'s|s)\s+(?:your|you|things|it)\b"
    r"|\bhow\s+(?:you|your)\b"
    r"|\bwhat\s+do\s+you\s+think\b"
    r"|\bdo\s+you\s+ever\b"
    r"|\b(?:did|have|had)\s+you\b",
    re.IGNORECASE,
)


_RESTART_OBJ = re.compile(
    r"\b(?:restart|reboot)\b(?:\s+(?:the|my|this)\s+|\s+)?(\w+)?")

_LAUNCH_VERB = re.compile(
    r"\b(?:open|launch|start|run|boot|load)\b"
    r"|\b(?:fire|pull|bring|boot)\s+up\b",
    re.IGNORECASE,
)

_CREATE_VERB = re.compile(
    r"\b(?:create|make|new|mkdir|add|set\s+up)\b",
    re.IGNORECASE,
)

_STORAGE_NOUN = re.compile(
    r"\b(?:disk|storage|drive|ssd|hard\s*drive|gb|gigabytes?|c:)\b",
    re.IGNORECASE,
)

_ASKS_FOR = re.compile(
    r"\bwhat|\bwhen\b|\bwhich\b|\bhow\b"
    r"|\b(?:tell|give|show|remind|say)\b"
    r"|\bdo\s+you\s+know\b|\bany\s+idea\b|\bgot\s+the\b"
    r"|\bcurrent\b|\bright\s+now\b|\?",
    re.IGNORECASE,
)


def parse(text: str, out_dir: str | Path | None = None) -> Task | None:
    if _SMALL_TALK.search(text):
        return None
    try:
        import sys
        from ..config import PROJECT_ROOT
        brain_pkg = str(PROJECT_ROOT / "brain")
        if brain_pkg not in sys.path:
            sys.path.insert(0, brain_pkg)
        from intent_infer import get_brain
    except Exception:
        return None

    brain = get_brain(out_dir) if out_dir else get_brain()
    if brain is None:
        return None
    try:
        pred = brain.predict(text)
    except Exception:
        return None
    if pred is None or pred.name == "unknown":
        return None

    arg = pred.arg
    if pred.name in COPY_SLOTS and arg:
        strict = pred.name in {"port_scan", "quarantine"}
        token_only = " " not in arg.strip()
        arg = _recover_span(text, arg, 0.92 if strict else 0.80, token_only)
        if arg is None:
            return None

    task = build(pred.name, arg)
    if task is None:
        return None

    if task.action.name == "open_app" and not _LAUNCH_VERB.search(text):
        if actions._resolve_app(arg or "")[0] is None:
            return None

    if task.action.name == "make_folder" and not _CREATE_VERB.search(text):
        return None

    if task.action.name in ("get_date", "get_time") and not _ASKS_FOR.search(text):
        return None

    if task.action.name == "power_restart":
        m = _RESTART_OBJ.search(text.lower())
        if not m or (m.group(1) or "") not in _RESTARTABLE:
            return None

    if task.action.name == "disk_usage" and not _STORAGE_NOUN.search(text):
        return None

    floor = MIN_CONFIDENCE_HIGH if task.action.risk is Risk.HIGH else MIN_CONFIDENCE
    if pred.action_confidence < floor:
        return None

    task.action.detail = f"{task.action.detail} [brain {pred.action_confidence:.2f}]"
    return task
