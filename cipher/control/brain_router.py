"""Turn a *learned* intent into the same guarded Task the rules produce.

The regex router in router.py handles the phrasings we anticipated. This module
handles the ones we didn't: the trained model in brain/ reads free-form text and
emits one intent from a closed list, and everything below simply builds the
matching Task.

The security properties are unchanged, by construction:

  * the model's output is validated against the intent schema before it is
    looked at here - an intent that isn't in the table is dropped;
  * the Task carries the same Action name, detail and Risk as the rule-based
    path, so the guard still confirms, still demands the PIN for HIGH, and still
    logs. The model chooses *which* action to propose; it never authorizes one;
  * low-confidence predictions are refused rather than guessed at;
  * the detail string is tagged so the audit log records that this task came
    from the model rather than from a rule.

Nothing here is reachable from ingested document text - the brain is only ever
fed live commands, which keeps "knowledge is not commands" intact.
"""

from __future__ import annotations

import re
from difflib import SequenceMatcher
from pathlib import Path

from ..security.permissions import Action, Risk
from . import actions
from .router import (IMAGE_EXTS, Task, _analyze_data, _checkup,
                     _describe_image, _listening, _port_scan,
                     _RESTARTABLE, _SCAN_STOPWORDS)

# How sure the model must be before we even offer the action to the guard.
# This is scored on the action decision alone (see Prediction.action_confidence),
# because a mean over the whole completion is dominated by the slot and sits
# near 1.0 even when the chosen action is wrong.
#
# Destructive actions are held to a higher bar: a wrong guess there costs more,
# and the PIN prompt is a backstop, not an excuse to be sloppy.
MIN_CONFIDENCE = 0.60
MIN_CONFIDENCE_HIGH = 0.90


# A generated slot is free-form text, and a small model can degenerate - a bare
# "scan" with no target once produced 250 characters of repeated nonsense. The
# guard would still have prompted, but an action should never be built out of
# obvious garbage in the first place, so slots are sanity-checked here.
MAX_SLOT = 200
# Hosts and IPs only. port_scan is scope-gated and destructive-tier, so its
# target is validated in shape as well as in length.
TARGET_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._:-]{0,99}$")


# Intents whose slot is COPIED out of the command rather than chosen from a
# closed set. For these the model is doing transcription, not classification, so
# the value it emits must actually occur in what the owner said. This turns a
# mis-copy into a refusal instead of an action against the wrong thing - it is
# the difference between "scan 8.8.8.8" being declined and it silently becoming
# a scan of "8.8.8". (set_volume/window/set_brightness are excluded: their
# values are normalised, e.g. "louder" -> "up".)
COPY_SLOTS = {"analyze_data", "identify_object", "learn_document", "ask_library",
              "list_dir", "open_app", "open_url", "make_folder",
              "quarantine", "port_scan"}


def _recover_span(text: str, arg: str, min_ratio: float,
                  token_only: bool = False) -> str | None:
    """Return the span of `text` the model meant, or None if nothing matches.

    An exact copy is returned unchanged. A near-miss is *repaired*: the model
    drops repeated letters ("BUSINNESS" -> "busines"), and rejecting those
    outright made real commands fail on the owner's own paths. So we align the
    emitted value back onto the command and use the ORIGINAL characters - the
    value still comes verbatim from what was said, it is simply no longer the
    model's slightly-corrupted rendering of it.

    Below `min_ratio` there is no confident alignment and we refuse, which is
    what keeps a garbled decode from being "repaired" into the wrong target.
    """
    norm = " ".join(text.split())
    needle = " ".join(arg.split())
    toks = norm.split(" ")

    # `token_only` is for values that are a single word by definition - a host,
    # an IP, a path. Without it a TRUNCATED copy is still a substring and slips
    # through untouched: "8.8.8" really is inside "scan 8.8.8.8", so accepting
    # substrings would hand the scanner a target the owner never named. Matching
    # whole tokens instead recovers "8.8.8.8".
    if not token_only and needle.lower() in norm.lower():
        i = norm.lower().index(needle.lower())
        return norm[i:i + len(needle)]

    best, best_ratio = None, 0.0
    for i in range(len(toks)):
        for j in range(i + 1, (i + 2) if token_only else (len(toks) + 1)):
            cand = " ".join(toks[i:j]).strip(".,!?;")
            if not cand:
                continue
            # Only compare spans of a broadly similar length.
            if abs(len(cand) - len(needle)) > max(8, len(needle) * 0.6):
                continue
            ratio = SequenceMatcher(None, cand.lower(), needle.lower()).ratio()
            if ratio > best_ratio:
                best, best_ratio = cand, ratio
    return best if best_ratio >= min_ratio else None


def _plausible(arg: str) -> bool:
    """Reject slots that no human would have said."""
    if not arg or len(arg) > MAX_SLOT:
        return False
    # Degenerate repetition: a runaway decode reuses a tiny set of characters
    # over a long span, which real paths and sentences never do.
    if len(arg) > 24 and len(set(arg)) <= 4:
        return False
    return True


# Relative brightness carries no percentage: "turn the brightness down". The
# display API only accepts an absolute level, so these mirror the constants the
# regex router already uses (router.py) rather than inventing a second set.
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
    """Open a file/app or a web address.

    The model's own choice is respected - it saw the whole sentence. The only
    override is the unambiguous one: a value carrying an explicit web scheme is
    a URL no matter which label came back, because handing "https://..." to the
    app launcher would be plainly wrong.
    """
    low = target.lower()
    if name == "open_url" or low.startswith(("http://", "https://", "www.")):
        if actions.web_address(target) is None:
            return None             # a sentence, not a site: let the planner read it
        return Task(Action("open_url", f"Open {target} in the browser", Risk.MEDIUM),
                    lambda u=target: actions.open_url(u))
    return Task(Action("open_app", f"Open '{target}'", Risk.MEDIUM),
                lambda a=target: actions.open_app(a))


def build(name: str, arg: str | None) -> Task | None:
    """Construct the Task for one validated intent, or None if it can't be."""
    if arg is not None and not _plausible(arg):
        return None
    # --- LOW: read-only -----------------------------------------------------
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
        # An image slipped into the dataset slot is an image; route it honestly.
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

    # --- MEDIUM: changes ----------------------------------------------------
    if name == "type_text":
        # Dictation is deliberately NOT available through the learned router.
        # Every other slot can be sanity-checked or recovered, but typed text is
        # unbounded prose whose whole value is being exact, and this model drops
        # repeated letters ("hello" -> "helo"). router.py handles the dictation
        # verbs with a regex that keeps the remainder of the line verbatim.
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

    # --- HIGH: destructive / scope-gated ------------------------------------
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
            return None                 # "scan my network" isn't a target
        # target= makes the controller run the scope gate before any prompt.
        return Task(Action("port_scan", f"Port-scan {arg} (authorized targets only)",
                           Risk.HIGH, target=arg),
                    lambda t=arg: _port_scan(t))

    # "unknown", or a slot-less intent that arrived with a slot: decline.
    return None


# Conversation the brain must never claim. A small model's confidence is no
# signal here ("how was your day" was get_date at 0.96), so this is decided by
# grammar before the model is even asked.
_SMALL_TALK = re.compile(
    r"\bhow\s+(?:was|is|are|'s|s)\s+(?:your|you|things|it)\b"
    r"|\bhow\s+(?:you|your)\b"
    r"|\bwhat\s+do\s+you\s+think\b"
    r"|\bdo\s+you\s+ever\b"
    # Retrospective second-person questions ("did you have a good time" was
    # being claimed as get_time). Every real command is either imperative
    # ("open chrome") or asks about current state ("what's the date"); none
    # ask CIPHER what it did or has done.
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

# Creating something has to be ASKED for. Without one of these the brain has
# inferred make_folder from the mere presence of "folder" in a sentence.
_CREATE_VERB = re.compile(
    r"\b(?:create|make|new|mkdir|add|set\s+up)\b",
    re.IGNORECASE,
)

# A HARD storage word. "space" on its own is not one: "give me a bit of space"
# was claimed as disk_usage, and because that action is LOW it would have run
# silently. The regex router owns every ordinary capacity question, so the only
# thing lost by insisting on a real storage noun here is the brain guessing.
_STORAGE_NOUN = re.compile(
    r"\b(?:disk|storage|drive|ssd|hard\s*drive|gb|gigabytes?|c:)\b",
    re.IGNORECASE,
)

# Markers that make an utterance a REQUEST rather than a statement. Used to
# gate the two zero-slot informational intents (see parse()).
_ASKS_FOR = re.compile(
    r"\bwhat|\bwhen\b|\bwhich\b|\bhow\b"
    r"|\b(?:tell|give|show|remind|say)\b"
    r"|\bdo\s+you\s+know\b|\bany\s+idea\b|\bgot\s+the\b"
    r"|\bcurrent\b|\bright\s+now\b|\?",
    re.IGNORECASE,
)


def parse(text: str, out_dir: str | Path | None = None) -> Task | None:
    """Ask the trained brain for an intent and build its Task.

    Returns None - never raises - if the brain isn't trained, isn't loadable,
    isn't confident, or proposes something we can't build. Every one of those
    falls back to the caller's existing behaviour.
    """
    if _SMALL_TALK.search(text):
        return None
    try:
        import sys
        from ..config import PROJECT_ROOT
        brain_pkg = str(PROJECT_ROOT / "brain")
        if brain_pkg not in sys.path:
            sys.path.insert(0, brain_pkg)
        from intent_infer import get_brain          # lazy: pulls torch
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

    # The model may choose the action; it may not invent the value. Anything it
    # emits for a copy-slot is aligned back onto the command, and a destructive
    # action has to align near-perfectly before we will act on it.
    arg = pred.arg
    if pred.name in COPY_SLOTS and arg:
        strict = pred.name in {"port_scan", "quarantine"}
        # Single-token values (paths, hosts) are aligned token-wise; free text
        # (a library question, an app name like "vs code") may span words.
        token_only = " " not in arg.strip()
        arg = _recover_span(text, arg, 0.92 if strict else 0.80, token_only)
        if arg is None:
            return None

    task = build(pred.name, arg)
    if task is None:
        return None

    # An owner who used a launch verb meant to open something, and a missing
    # app is reported by the action itself ("I couldn't find an app called
    # ...") - exactly as the regex router already behaves, which is why this
    # must not gate on resolution in that case. With NO launch verb anywhere in
    # the utterance, a slot that resolves to nothing launchable means the brain
    # invented the whole intent, so refuse and let conversation have it.
    if task.action.name == "open_app" and not _LAUNCH_VERB.search(text):
        if actions._resolve_app(arg or "")[0] is None:
            return None

    # Same principle for make_folder, and it matters more because the action is
    # MEDIUM: "i think i have that folder in another race" was claimed as
    # make_folder at 1.00 on 2026-09-17 and put a confirmation prompt in the
    # middle of a sentence about a folder the owner already had. The regex
    # router demands create/make/new before it will build this Task; the brain
    # must clear the same bar rather than inferring the intent from "folder".
    if task.action.name == "make_folder" and not _CREATE_VERB.search(text):
        return None

    # get_date and get_time carry no slot, so there is nothing to validate the
    # way an app name can be - and here confidence gives NO signal whatsoever:
    # "i finished on time" is get_time at 1.000, identical to a real question.
    # What separates them is grammar. A genuine request always asks ("got the
    # time", "any idea what time it is", "remind me what day it is"), while the
    # false positives are flat declaratives ("maybe some day", "one of these
    # days", "i finished on time"). Bare "time"/"date"/"today" never reach here
    # - the regex router already claims those.
    if task.action.name in ("get_date", "get_time") and not _ASKS_FOR.search(text):
        return None

    # Power is HIGH, so claiming narration means a PIN prompt mid-small-talk.
    # Same bar as the regex router: whatever follows "restart"/"reboot" must be
    # the machine. The retrained brain (2026-10-07) claimed "i had to restart
    # my day" as power_restart - only the confidence floor stood in the way.
    if task.action.name == "power_restart":
        m = _RESTART_OBJ.search(text.lower())
        if not m or (m.group(1) or "") not in _RESTARTABLE:
            return None

    # disk_usage is the third zero-slot intent and needs its own test, because
    # "give me a bit of space" passes _ASKS_FOR on "give" while being an idiom
    # about personal space.
    if task.action.name == "disk_usage" and not _STORAGE_NOUN.search(text):
        return None

    floor = MIN_CONFIDENCE_HIGH if task.action.risk is Risk.HIGH else MIN_CONFIDENCE
    if pred.action_confidence < floor:
        return None

    # Tag it so the audit log distinguishes a learned task from a rule-based one.
    task.action.detail = f"{task.action.detail} [brain {pred.action_confidence:.2f}]"
    return task
