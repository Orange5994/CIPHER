from __future__ import annotations

import re
from dataclasses import dataclass
from pathlib import Path
from typing import Callable

from ..security.permissions import Action, Risk
from . import actions

IMAGE_EXTS = {".jpg", ".jpeg", ".png", ".bmp", ".gif", ".webp", ".tiff"}
DATA_EXTS = {".csv", ".xlsx", ".xls"}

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
_RESEARCH_TAIL = re.compile(
    r"\s+and (?:then )?(?:tell|give|summari[sz]e|let|show|read|say)\b.*$", re.IGNORECASE)


def _analyze_data(path: str) -> str:
    from ..analysis.dataset import analyze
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
    from ..analysis.vision import ObjectRecognizer
    try:
        if _recognizer is None:
            _recognizer = ObjectRecognizer()
        return _recognizer.describe(path)
    except Exception as e:
        return f"Couldn't identify {path}: {e}"


MEDIUM_ACTIONS = {
    "open_app", "open_url", "make_folder", "lock_screen",
    "set_volume", "set_brightness", "window", "type_text",
    "write_file", "append_file",
    "world_brief",
    "web_search", "read_page", "research",
    "room_scan",
}
HIGH_ACTIONS = {"quarantine", "power_shutdown", "power_restart"}

_RESTARTABLE = {
    "", "pc", "computer", "laptop", "machine", "system", "desktop", "box",
    "it", "this", "everything", "windows",
    "please", "now", "thanks",
}


@dataclass
class Task:
    action: Action
    run: Callable[[], str]


def _clean(text: str) -> str:
    return text.strip().rstrip(".!?").strip()


def parse(text: str) -> Task | None:
    t = _clean(text).lower()
    raw = _clean(text)
    if not t:
        return None

    m = _RESEARCH.match(raw)
    if m:
        q = _clean(_RESEARCH_TAIL.sub("", m.group(1)))
        if q:
            return Task(Action("research", f"Search the web for {q!r} and read "
                               "the top 3 results", Risk.MEDIUM),
                        lambda q=q: actions.research(q))

    if _TIME_ASK.search(t):
        return Task(Action("get_time", "Tell the current time", Risk.LOW),
                    actions.get_time)

    if _DATE_ASK.search(t):
        return Task(Action("get_date", "Tell today's date", Risk.LOW),
                    actions.get_date)

    if _DISK_USAGE.search(t):
        return Task(Action("disk_usage", "Report free disk space", Risk.LOW),
                    actions.disk_usage)

    if re.search(r"\b(screenshot|screen ?shot|capture (the )?screen|grab (the )?screen)\b", t):
        return Task(Action("screenshot", "Take a screenshot", Risk.LOW),
                    actions.screenshot)

    if re.search(r"\blistening\b|open ports on (my|this)", t):
        return Task(Action("listening_ports", "List this machine's listening ports", Risk.LOW),
                    lambda: _listening())
    if re.search(r"(security (checkup|check|audit)|am i secure|check my security)", t):
        return Task(Action("security_checkup", "Run a local security checkup", Risk.LOW),
                    lambda: _checkup())

    if re.search(r"\b(?:scan|sense)\s+(?:the\s+|this\s+|my\s+)?(?:whole\s+)?"
                 r"(?:room|area)\b", t):
        from .wifisense import room_scan
        return Task(Action("room_scan",
                           "Sense movement for 15s from this laptop's WiFi signal",
                           Risk.MEDIUM), room_scan)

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
        if (re.match(r"(?:identify|recogni[sz]e)\b", raw, re.I)
                or Path(path).suffix.lower() in IMAGE_EXTS):
            return Task(Action("identify_object", f"Identify the object in {path}", Risk.LOW),
                        lambda p=path: _describe_image(p))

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

    m = re.search(r"(?:list|show|show me|what'?s in|contents of)\s+"
                  r"(?:(?:me\s+)?(?:all\s+|the\s+)?(?:files?|contents)\s+"
                  r"(?:in|inside|of|under)\s+)?(.+)", raw, re.I)
    if m and re.search(r"\b(file|files|folder|directory|contents|in)\b", t):
        path = _clean(m.group(1))
        return Task(Action("list_dir", f"List the contents of {path}", Risk.LOW),
                    lambda p=path: actions.list_dir(p))

    m = re.match(
        r"(?:(?:stick|put)\s+(?:this\s+)?on\s+the\s+screen"
        r"|type this|enter the text|put the words"
        r"|type out|write out|punch in|spell out|type|input)"
        r"\s*:?\s+(.+)", raw, re.I)
    if m:
        payload = m.group(1)
        return Task(Action("type_text", f"Type: {payload!r}", Risk.MEDIUM),
                    lambda s=payload: actions.type_text(s))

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

    m = re.search(r"\b(?:open|launch|start)\s+(?:the\s+)?(.+)", raw, re.I)
    if m:
        target = _clean(m.group(1))
        low = target.lower()
        is_url = (low.startswith(("http://", "https://", "www."))
                  or (re.search(r"\.(com|org|net|io|dev|ai|gov|edu|co|uk)(/|$)", low)
                      and "\\" not in target and " " not in target))
        if is_url:
            return Task(Action("open_url", f"Open {target} in the browser", Risk.MEDIUM),
                        lambda u=target: actions.open_url(u))
        if " and " in low and actions._resolve_app(target)[0] is None:
            return None
        return Task(Action("open_app", f"Open '{target}'", Risk.MEDIUM),
                    lambda a=target: actions.open_app(a))

    m = re.search(r"(?:go to|browse to|visit)\s+(.+)", raw, re.I)
    if m and actions.web_address(_clean(m.group(1))):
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

    m = re.search(r"(?:delete|remove|trash)\s+(.+)", raw, re.I)
    if m:
        path = _clean(m.group(1))
        return Task(Action("quarantine",
                           f"Delete (quarantine) {path}", Risk.HIGH),
                    lambda p=path: actions.quarantine(p))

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

    m = re.search(r"\b(?:restart|reboot)\b(?:\s+(?:the|my|this)\s+|\s+)?(\w+)?", t)
    if m and (m.group(1) or "") in _RESTARTABLE:
        return Task(Action("power_restart", "Restart the computer", Risk.HIGH),
                    lambda: actions.power("restart"))

    return None
