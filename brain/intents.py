from __future__ import annotations

from dataclasses import dataclass, field

PROMPT_PREFIX = ">> "
REPLY_PREFIX = "=> "
END = "\n"


@dataclass(frozen=True)
class Intent:
    name: str
    arg: str | None = None
    values: tuple[str, ...] = ()
    risk: str = "LOW"


INTENTS: tuple[Intent, ...] = (
    Intent("get_time"),
    Intent("get_date"),
    Intent("disk_usage"),
    Intent("screenshot"),
    Intent("listening_ports"),
    Intent("security_checkup"),
    Intent("analyze_data", "path"),
    Intent("identify_object", "path"),
    Intent("learn_document", "path"),
    Intent("ask_library", "query"),
    Intent("list_dir", "path"),
    Intent("type_text", "text", risk="MEDIUM"),
    Intent("set_volume", "direction", ("up", "down", "mute"), risk="MEDIUM"),
    Intent("set_brightness", "level", risk="MEDIUM"),
    Intent("window", "mode",
           ("minimize", "maximize", "restore", "minimize_all"), risk="MEDIUM"),
    Intent("open_app", "target", risk="MEDIUM"),
    Intent("open_url", "target", risk="MEDIUM"),
    Intent("make_folder", "path", risk="MEDIUM"),
    Intent("lock_screen", risk="MEDIUM"),
    Intent("quarantine", "path", risk="HIGH"),
    Intent("power_shutdown", risk="HIGH"),
    Intent("power_restart", risk="HIGH"),
    Intent("port_scan", "target", risk="HIGH"),
    Intent("unknown"),
)

BY_NAME: dict[str, Intent] = {i.name: i for i in INTENTS}


def format_example(text: str, name: str, arg: str | None = None) -> str:
    return f"{PROMPT_PREFIX}{text}{END}{REPLY_PREFIX}{format_intent(name, arg)}{END}"


def format_prompt(text: str) -> str:
    return f"{PROMPT_PREFIX}{text}{END}{REPLY_PREFIX}"


def format_intent(name: str, arg: str | None = None) -> str:
    return f"{name}: {arg}" if arg else name


def parse_intent(line: str) -> tuple[str, str | None] | None:
    line = line.strip()
    if not line:
        return None
    name, _, arg = line.partition(":")
    name = name.strip()
    arg = arg.strip() or None

    intent = BY_NAME.get(name)
    if intent is None:
        return None
    if intent.arg is None and arg is not None:
        return None
    if intent.arg is not None and not arg:
        return None
    if intent.values and arg not in intent.values:
        return None
    return name, arg
