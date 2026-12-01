"""Turn a natural command string into a risk-classified, runnable task.

Rule-based for now (fast, predictable, offline). A later phase can put an LLM in
front of this to handle free-form phrasing, but the LLM would still emit one of
these same structured tasks so the guard and risk levels stay in force.

Each matched task carries:
  * a security Action (name, human-readable detail, risk) for the guard, and
  * a `run` callable that performs it and returns a result string.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from pathlib import Path
from typing import Callable

from ..security.permissions import Action, Risk
from . import actions

IMAGE_EXTS = {".jpg", ".jpeg", ".png", ".bmp", ".gif", ".webp", ".tiff"}
DATA_EXTS = {".csv", ".xlsx", ".xls"}           # what analysis/dataset.py reads

# Asking about free space, as opposed to merely saying "drive" or "space".
# Every branch below is a QUESTION about capacity; none of them fire on
# "...that folder in another drive" or "press the space bar".
_DISK_USAGE = re.compile(
    r"\b(?:disk|storage|drive)\s+(?:space|usage|capacity)\b"
    r"|\b(?:free|available|used|remaining|spare)\s+(?:space|storage|disk)\b"
    r"|\bspace\s+(?:left|free|available|remaining)\b"
    r"|\bhow\s+(?:much|many)\s+(?:\w+\s+)?(?:space|storage|disk|room)\b"
    r"|\bhow\s+full\b"
    r"|\brunning\s+out\s+of\s+(?:space|storage|room|disk)\b"
    r"|\b(?:disk|storage)\s+(?:is\s+)?full\b",
    re.IGNORECASE,
)


# Asking for the time or date. Bare one-word commands ("time", "the date",
# "today") still count - that is a request when it is the whole utterance.
_TIME_ASK = re.compile(
    r"^(?:the\s+)?(?:time|clock)$"
    r"|\bwhat(?:'?s|\s+is)?\s+(?:the\s+)?time\b"
    r"|\btime\s+is\s+it\b"
    r"|\b(?:tell|give|show)\s+(?:me\s+)?the\s+time\b"
    r"|\b(?:got|have)\s+the\s+time\b"
    r"|\bcurrent\s+time\b|\bcheck\s+the\s+(?:time|clock)\b",
    re.IGNORECASE,
)
_DATE_ASK = re.compile(
    r"^(?:the\s+|today'?s\s+)?(?:date|today)$"
    r"|\bwhat(?:'?s|\s+is)?\s+(?:the\s+|today'?s\s+)?date\b"
    r"|\bwhat\s+day\s+(?:is\s+(?:it|today)|of\s+the\s+week)\b"
    r"|\bwhat(?:'?s|\s+is)\s+today\b"
    r"|\b(?:tell|give|show)\s+(?:me\s+)?(?:the\s+|today'?s\s+)date\b"
    r"|\btoday'?s\s+date\b|\bcurrent\s+date\b",
    re.IGNORECASE,
)


# Asking for something to be LOOKED UP ONLINE. Anchored at the start of the
# command (after a polite lead-in) and never on a bare keyword: "i did some
# research on my own" and "google is a big company" are conversation.
_RESEARCH = re.compile(
    r"^(?:(?:hey|ok|okay|please|now)[,\s]+)*"
    r"(?:(?:can|could|would|will) you (?:please )?|i (?:just )?(?:want|need) you to "
    r"|i (?:just )?(?:want|need|wanted) to |go and |go )?"
    r"(?:(?:do (?:some |a )?)?research(?: about| on| into)?"
    r"|(?:search|look|check)(?: up)?(?: on| in)? (?:the )?(?:web|internet|net|online)"
    r"(?: for| about| on)?"
    r"|google"
    r"|(?:tell me |find out )?what (?:are |is )?(?:people|everyone|the internet|the world)"
    r"(?: are| is)? saying (?:about|on)"
    r"|(?:tell me |find out )?who is saying what (?:about|on)"
    r"|(?:(?:what(?:'s| is)|give me|tell me|get me) )?(?:the )?(?:latest|recent)"
    r"(?: news| updates?)? (?:on|about|regarding)"
    r")\s+(?!(?:is|are|was|were|has|have|had|does|did)\b)(.+)$",
    re.IGNORECASE)
# "...and tell me who is saying what" is an instruction to CIPHER, not part of
# what to search for.
_RESEARCH_TAIL = re.compile(
    r"\s+and (?:then )?(?:tell|give|summari[sz]e|let|show|read|say)\b.*$", re.IGNORECASE)


def _analyze_data(path: str) -> str:
    from ..analysis.dataset import analyze  # lazy: pulls pandas
    try:
        return analyze(path)
    except Exception as e:
        return f"Couldn't analyze {path}: {e}"


def _port_scan(target: str) -> str:
    from ..pentest.recon import port_scan
    try:
        return port_scan(target)
    except Exception as e:
        return f"Scan failed: {e}"


def _listening() -> str:
    from ..pentest.recon import local_listening_ports
    return local_listening_ports()


def _checkup() -> str:
    from ..pentest.recon import security_checkup
    return security_checkup()


_SCAN_STOPWORDS = {"my", "the", "this", "a", "network", "machine", "computer",
                   "laptop", "pc", "system", "everything"}


_recognizer = None


def _describe_image(path: str) -> str:
    global _recognizer
    from ..analysis.vision import ObjectRecognizer  # lazy: pulls torch
    try:
        if _recognizer is None:
            _recognizer = ObjectRecognizer()
        return _recognizer.describe(path)
    except Exception as e:
        return f"Couldn't identify {path}: {e}"


# Action names by risk (used by the `trust` CLI to validate what can be trusted).
MEDIUM_ACTIONS = {
    "open_app", "open_url", "make_folder", "lock_screen",
    "set_volume", "set_brightness", "window", "type_text",
    # Writing a file changes the machine, so it confirms like the rest.
    # Reading does not, and stays LOW (i.e. absent from both sets).
    "write_file", "append_file",
    # Leaves the laptop. Reading is usually LOW, but this one reads the
    # INTERNET - the owner sees every brief before it is fetched.
    "world_brief",
    # The web gateway (web.py): the owner sees the exact query / address first.
    "web_search", "read_page", "research",
    # Senses people (coarsely) - nothing changes, but the owner should know
    # each time it looks.
    "room_scan",
}
HIGH_ACTIONS = {"quarantine", "power_shutdown", "power_restart"}

# What "restart X" is allowed to name. "" is the bare command ("restart"), the
# fillers cover "restart please". Anything else means the owner was talking
# about restarting something that is not this machine - see the rule at the
# bottom of parse().
_RESTARTABLE = {
    "", "pc", "computer", "laptop", "machine", "system", "desktop", "box",
    "it", "this", "everything", "windows",
    "please", "now", "thanks",
}


@dataclass
class Task:
    action: Action              # what the guard sees / logs
    run: Callable[[], str]      # performs it, returns a result message


def _clean(text: str) -> str:
    # Only TRAILING sentence punctuation is stripped. Stripping the leading end
    # too would turn the relative path "./data" into "/data" - an absolute path
    # pointing somewhere entirely different.
    return text.strip().rstrip(".!?").strip()


def parse(text: str) -> Task | None:
    """Return a Task for `text`, or None if no rule matches."""
    t = _clean(text).lower()
    raw = _clean(text)
    if not t:
        return None

    # Look it up online: one search plus its top results, through the gateway
    # (MEDIUM - it confirms). FIRST, because what follows "search the web for"
    # is a subject, not a command: "research screenshot tools" must not take a
    # screenshot.
    m = _RESEARCH.match(raw)
    if m:
        q = _clean(_RESEARCH_TAIL.sub("", m.group(1)))
        if q:
            return Task(Action("research", f"Search the web for {q!r} and read "
                               "the top 3 results", Risk.MEDIUM),
                        lambda q=q: actions.research(q))

    # --- LOW: read-only -----------------------------------------------------
    # Match the REQUEST, not the keyword: a bare \b(time|clock)\b claimed "i
    # finished on time", and \b(date|day|today)\b answered "how was your day"
    # with the date - the owner's own example of the chat he wanted.
    if _TIME_ASK.search(t):
        return Task(Action("get_time", "Tell the current time", Risk.LOW),
                    actions.get_time)

    if _DATE_ASK.search(t):
        return Task(Action("get_date", "Tell today's date", Risk.LOW),
                    actions.get_date)

    # A bare \b(disk|storage|space|drive)\b used to be enough, and "drive" is an
    # ordinary word: "open the business folder I'm having in my drive" answered
    # with free disk space, twice, in the session of 2026-09-17. Same class of
    # bug as the old get_date/get_time rules - match the REQUEST, not a keyword
    # that turns up in normal speech.
    if _DISK_USAGE.search(t):
        return Task(Action("disk_usage", "Report free disk space", Risk.LOW),
                    actions.disk_usage)

    if re.search(r"\b(screenshot|screen ?shot|capture (the )?screen|grab (the )?screen)\b", t):
        return Task(Action("screenshot", "Take a screenshot", Risk.LOW),
                    actions.screenshot)

    # Security posture of your OWN machine (read-only, always in scope).
    if re.search(r"\blistening\b|open ports on (my|this)", t):
        return Task(Action("listening_ports", "List this machine's listening ports", Risk.LOW),
                    lambda: _listening())
    if re.search(r"(security (checkup|check|audit)|am i secure|check my security)", t):
        return Task(Action("security_checkup", "Run a local security checkup", Risk.LOW),
                    lambda: _checkup())

    # WiFi motion sense of the room. Must come before the port-scan rule, which
    # would otherwise take "scan the room" as a host named "room".
    # No "space": "check my space" means disk space.
    if re.search(r"\b(?:scan|sense)\s+(?:the\s+|this\s+|my\s+)?(?:whole\s+)?"
                 r"(?:room|area)\b", t):
        from .wifisense import room_scan
        return Task(Action("room_scan",
                           "Sense movement for 15s from this laptop's WiFi signal",
                           Risk.MEDIUM), room_scan)

    # Analysis (read-only). "analyze <file>" picks dataset vs image by extension.
    # Only when it names a data or image FILE. "summarize all this and tell me
    # the brief" (about pages it had just opened) and "summarize the chapter"
    # were answered "I couldn't find a dataset at 'all this...'" three times
    # in the session of 2026-10-31 - the rule took the request away from the
    # planner and chat, which are the ones holding the conversation.
    m = re.search(r"(?:analy[sz]e|summari[sz]e)\s+(.+)", raw, re.I)
    if m and Path(_clean(m.group(1))).suffix.lower() in IMAGE_EXTS | DATA_EXTS:
        path = _clean(m.group(1))
        if Path(path).suffix.lower() in IMAGE_EXTS:
            return Task(Action("identify_object", f"Identify the object in {path}", Risk.LOW),
                        lambda p=path: _describe_image(p))
        return Task(Action("analyze_data", f"Analyze the dataset {path}", Risk.LOW),
                    lambda p=path: _analyze_data(p))

    m = re.search(r"(?:identify|recogni[sz]e|what(?:'s| is) (?:this|in)(?: object)?(?: called)?)\s+(.+)",
                  raw, re.I)
    if m:
        path = _clean(m.group(1))
        # "what's in X" is only object-recognition when X is actually an image;
        # otherwise it means "what's in that folder" and belongs to list_dir
        # below. Without this check a directory was handed to the image model.
        if (re.match(r"(?:identify|recogni[sz]e)\b", raw, re.I)
                or Path(path).suffix.lower() in IMAGE_EXTS):
            return Task(Action("identify_object", f"Identify the object in {path}", Risk.LOW),
                        lambda p=path: _describe_image(p))

    # Knowledge library. "learn <file>" ingests; "ask <question>" retrieves.
    m = re.search(r"(?:learn(?: from)?|read|study|ingest)\s+(.+)", raw, re.I)
    if m and re.search(r"\.(pdf|txt|md|markdown|rst|text|jpe?g|png|bmp|gif|tiff?|webp)\b",
                       raw, re.I):
        path = _clean(m.group(1))
        return Task(Action("learn_document", f"Learn from the document {path}", Risk.LOW),
                    lambda p=path: actions.learn_document(p))

    m = re.search(r"(?:ask|look up|search (?:your|the) (?:library|notes|books)(?: for)?)\s+(.+)",
                  raw, re.I)
    if m:
        q = _clean(m.group(1))
        return Task(Action("ask_library", f"Answer from the library: {q}", Risk.LOW),
                    lambda question=q: actions.ask_library(question))

    # The optional lead-in has to absorb "the"/"all" and the "inside|under"
    # variants, or "list the files in X" captures "the files in X" as the path.
    m = re.search(r"(?:list|show|show me|what'?s in|contents of)\s+"
                  r"(?:(?:me\s+)?(?:all\s+|the\s+)?(?:files?|contents)\s+"
                  r"(?:in|inside|of|under)\s+)?(.+)", raw, re.I)
    if m and re.search(r"\b(file|files|folder|directory|contents|in)\b", t):
        path = _clean(m.group(1))
        return Task(Action("list_dir", f"List the contents of {path}", Risk.LOW),
                    lambda p=path: actions.list_dir(p))

    # --- MEDIUM: changes ----------------------------------------------------
    # Typing automation: keep the original casing of what follows the verb.
    # Dictation must be reproduced EXACTLY, so it is handled here and never by
    # the learned router - a character-level model cannot guarantee a verbatim
    # copy of arbitrary prose, and a near-miss is worse than a refusal.
    # Longest alternatives FIRST: "type" would otherwise win against "type out"
    # or "type this:", and the leftover word would end up in the typed text.
    m = re.match(
        r"(?:(?:stick|put)\s+(?:this\s+)?on\s+the\s+screen"
        r"|type this|enter the text|put the words"
        r"|type out|write out|punch in|spell out|type|input)"
        r"\s*:?\s+(.+)", raw, re.I)
    if m:
        payload = m.group(1)
        return Task(Action("type_text", f"Type: {payload!r}", Risk.MEDIUM),
                    lambda s=payload: actions.type_text(s))

    # Volume
    if "mute" in t or "unmute" in t:
        return Task(Action("set_volume", "Toggle mute", Risk.MEDIUM),
                    lambda: actions.set_volume("mute"))
    if re.search(r"\b(volume|louder|quieter|sound)\b", t):
        if re.search(r"\b(up|louder|raise|increase|higher)\b", t):
            return Task(Action("set_volume", "Turn the volume up", Risk.MEDIUM),
                        lambda: actions.set_volume("up"))
        if re.search(r"\b(down|quieter|lower|decrease)\b", t):
            return Task(Action("set_volume", "Turn the volume down", Risk.MEDIUM),
                        lambda: actions.set_volume("down"))

    # Brightness
    if "brightness" in t or re.search(r"\b(dim|brighter|dimmer)\b", t):
        num = re.search(r"(\d{1,3})", t)
        if "max" in t or "full" in t:
            level = 100
        elif num:
            level = int(num.group(1))
        elif "dim" in t or "dimmer" in t:
            level = 30
        elif "brighter" in t:
            level = 90
        else:
            level = None
        if level is not None:
            return Task(Action("set_brightness", f"Set brightness to {level}%", Risk.MEDIUM),
                        lambda lv=level: actions.set_brightness(lv))

    # Window management
    if re.search(r"show (the )?desktop", t) or ("minimize" in t and "all" in t):
        return Task(Action("window", "Show the desktop", Risk.MEDIUM),
                    lambda: actions.window("minimize_all"))
    if "minimize" in t:
        return Task(Action("window", "Minimize the window", Risk.MEDIUM),
                    lambda: actions.window("minimize"))
    if "maximize" in t:
        return Task(Action("window", "Maximize the window", Risk.MEDIUM),
                    lambda: actions.window("maximize"))
    if re.search(r"\brestore (the )?window\b", t):
        return Task(Action("window", "Restore the window", Risk.MEDIUM),
                    lambda: actions.window("restore"))

    # \b matters: without it "start" matches inside "restart", so every
    # "restart the pc" became open_app 'pc' - a HIGH action silently demoted to
    # a MEDIUM one that is in trusted_actions, i.e. it ran with no confirmation
    # and then reported that no app called 'pc' exists. The power rules below
    # were unreachable for any restart phrasing that named what to restart.
    m = re.search(r"\b(?:open|launch|start)\s+(?:the\s+)?(.+)", raw, re.I)
    if m:
        target = _clean(m.group(1))
        low = target.lower()
        # Only true web addresses go to the browser; file names (e.g. report.docx)
        # and paths go to open_app, which opens files and Desktop items.
        is_url = (low.startswith(("http://", "https://", "www."))
                  or (re.search(r"\.(com|org|net|io|dev|ai|gov|edu|co|uk)(/|$)", low)
                      and "\\" not in target and " " not in target))
        if is_url:
            return Task(Action("open_url", f"Open {target} in the browser", Risk.MEDIUM),
                        lambda u=target: actions.open_url(u))
        # "open notepad and write something" is TWO steps, and this rule would
        # otherwise hand the whole tail to open_app as one app name - which is
        # exactly what happened on 2026-09-17 ("no app called 'Notepad and
        # create no file and'"). Decline only when the conjunction is there
        # AND nothing resolves, so the planner gets it; a plain "open zzz"
        # still reports the missing app itself.
        if " and " in low and actions._resolve_app(target)[0] is None:
            return None
        return Task(Action("open_app", f"Open '{target}'", Risk.MEDIUM),
                    lambda a=target: actions.open_app(a))

    m = re.search(r"(?:go to|browse to|visit)\s+(.+)", raw, re.I)
    if m and actions.web_address(_clean(m.group(1))):
        # Only a real address. "go to search the NVIDIA website and tell me..."
        # is a request, not a site; the planner gets it.
        target = _clean(m.group(1))
        return Task(Action("open_url", f"Open {target} in the browser", Risk.MEDIUM),
                    lambda u=target: actions.open_url(u))

    m = re.search(r"(?:create|make|new)\s+(?:a\s+)?folder\s+(?:called\s+|named\s+)?(.+)", raw, re.I)
    if m:
        path = _clean(m.group(1))
        return Task(Action("make_folder", f"Create a folder at {path}", Risk.MEDIUM),
                    lambda p=path: actions.make_folder(p))

    if re.search(r"\block\b", t) and re.search(r"\b(screen|computer|laptop|pc)\b", t):
        return Task(Action("lock_screen", "Lock the screen", Risk.MEDIUM),
                    actions.lock_screen)

    # --- HIGH: destructive --------------------------------------------------
    m = re.search(r"(?:delete|remove|trash)\s+(.+)", raw, re.I)
    if m:
        path = _clean(m.group(1))
        return Task(Action("quarantine",
                           f"Delete (quarantine) {path}", Risk.HIGH),
                    lambda p=path: actions.quarantine(p))

    # Authorized security testing: port scan (scope-checked by the controller).
    m = re.search(r"(?:port ?scan|scan)\s+(?:the\s+)?(?:ports?\s+(?:on|of)\s+)?(\S+)", raw, re.I)
    if m:
        target = _clean(m.group(1))
        if target.lower() in _SCAN_STOPWORDS:
            return Task(Action("scan_help",
                               "Explain how to run an authorized scan", Risk.LOW),
                        lambda: ("Tell me a specific target to scan (a host, IP, or your "
                                 "own machine), e.g. 'scan localhost' or 'scan 192.168.1.10'. "
                                 "Non-local targets must first be authorized: "
                                 "'python -m cipher scope add <target>'."))
        return Task(Action("port_scan", f"Port-scan {target} (authorized targets only)",
                           Risk.HIGH, target=target),
                    lambda tg=target: _port_scan(tg))

    if re.search(r"\b(shut ?down|power off|turn off)\b", t):
        return Task(Action("power_shutdown", "Shut down the computer", Risk.HIGH),
                    lambda: actions.power("shutdown"))

    # Fixing the \b above made this rule reachable for the first time on any
    # phrasing that names WHAT to restart - and a bare \b(restart|reboot)\b
    # then claims narration too ("i had to restart my day"), which for a HIGH
    # action means a PIN prompt in the middle of small talk. So the object, if
    # there is one, has to be the machine. There is nothing else CIPHER reboots.
    m = re.search(r"\b(?:restart|reboot)\b(?:\s+(?:the|my|this)\s+|\s+)?(\w+)?", t)
    if m and (m.group(1) or "") in _RESTARTABLE:
        return Task(Action("power_restart", "Restart the computer", Risk.HIGH),
                    lambda: actions.power("restart"))

    return None
