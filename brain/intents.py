"""The intent language: what the brain is allowed to say.

This is the contract between the model and the rest of CIPHER. The model never
emits code, a shell command, or a free-form answer - it emits one line naming
one of the actions below, optionally with a single argument. That line is then
handed to the *same* Task builders the regex router uses, so the permission
guard, the risk tiers and the audit log all stay exactly where they were.

Wire format (one training example):

    >> turn the volume up
    => set_volume: up

Deliberately small and closed: a bounded output space is the reason a 5M-param
model can do this job reliably, and it is also the safety property - the model
cannot invent an action that does not exist here.
"""

from __future__ import annotations

from dataclasses import dataclass, field

PROMPT_PREFIX = ">> "
REPLY_PREFIX = "=> "
END = "\n"


@dataclass(frozen=True)
class Intent:
    name: str                       # matches the security Action name in router.py
    arg: str | None = None          # name of the single slot, or None
    values: tuple[str, ...] = ()    # closed set of legal values, if enumerable
    risk: str = "LOW"               # informational; the guard remains the authority


# Mirrors cipher/control/router.py. Keep the two in step: every name here must be
# buildable by cipher/control/brain_router.py.
INTENTS: tuple[Intent, ...] = (
    # --- read-only -------------------------------------------------------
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
    # --- changes ---------------------------------------------------------
    Intent("type_text", "text", risk="MEDIUM"),
    Intent("set_volume", "direction", ("up", "down", "mute"), risk="MEDIUM"),
    Intent("set_brightness", "level", risk="MEDIUM"),
    Intent("window", "mode",
           ("minimize", "maximize", "restore", "minimize_all"), risk="MEDIUM"),
    Intent("open_app", "target", risk="MEDIUM"),
    Intent("open_url", "target", risk="MEDIUM"),
    Intent("make_folder", "path", risk="MEDIUM"),
    Intent("lock_screen", risk="MEDIUM"),
    # --- destructive / scope-gated ---------------------------------------
    Intent("quarantine", "path", risk="HIGH"),
    Intent("power_shutdown", risk="HIGH"),
    Intent("power_restart", risk="HIGH"),
    Intent("port_scan", "target", risk="HIGH"),
    # --- the honest answer ------------------------------------------------
    # Without this the model has no way to say "that isn't a command I know",
    # so it would confidently pick its nearest guess. Refusing is a feature.
    Intent("unknown"),
)

BY_NAME: dict[str, Intent] = {i.name: i for i in INTENTS}


def format_example(text: str, name: str, arg: str | None = None) -> str:
    """Render one command -> intent pair in the wire format."""
    return f"{PROMPT_PREFIX}{text}{END}{REPLY_PREFIX}{format_intent(name, arg)}{END}"


def format_prompt(text: str) -> str:
    """The part shown to the model at inference time; it completes the rest."""
    return f"{PROMPT_PREFIX}{text}{END}{REPLY_PREFIX}"


def format_intent(name: str, arg: str | None = None) -> str:
    return f"{name}: {arg}" if arg else name


def parse_intent(line: str) -> tuple[str, str | None] | None:
    """Read back one generated intent line. Returns None if it isn't valid.

    Validation is not a formality: it is the gate that stops a garbled or
    hallucinated completion from ever reaching a Task builder.
    """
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
        return None                     # no-slot intent must not carry one
    if intent.arg is not None and not arg:
        return None                     # slot intent must carry one
    if intent.values and arg not in intent.values:
        return None                     # value outside the closed set
    return name, arg
