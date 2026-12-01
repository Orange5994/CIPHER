"""The planner's plumbing, and the guard rules it depends on. No model needed.

These are the bugs from the session of 2026-09-17, pinned so they stay fixed:
a spoken folder name that resolved to nothing, a two-step request swallowed as
one app name, and an action running without being read back first.

    ./.venv/Scripts/python.exe tests/test_agent_tools.py
"""

from __future__ import annotations

import os
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from cipher import agent                                    # noqa: E402
from cipher.control import fs, router                       # noqa: E402
from cipher.security.permissions import Action, PermissionGuard, Risk  # noqa: E402

ok = fail = 0


def check(label: str, cond: bool) -> None:
    global ok, fail
    if cond:
        ok += 1
    else:
        fail += 1
        print(f"  FAIL  {label}")


# --- paths ------------------------------------------------------------------
check("spoken folder resolves",
      fs.resolve("the files i am having in the downloads")
      == Path.home() / "Downloads")
check("drive letter resolves", fs.resolve("d drive") in (Path("D:/"), None))
check("nonsense resolves to nothing", fs.resolve("xyzzy no such place") is None)
check("write target need not exist",
      fs.resolve("downloads/not-there-yet.txt", must_exist=False) is not None)

win = Path(os.environ["SystemRoot"])
check("OS write denied", fs.deny_reason(win / "system32" / "a.dll") is not None)
check("lookalike path allowed",
      fs.deny_reason(win.parent / f"{win.name}-notes" / "a.txt") is None)
check("home write allowed",
      fs.deny_reason(Path.home() / "Desktop" / "note.txt") is None)


# --- routing: two-step requests reach the planner ---------------------------
check("multi-step open declined by regex",
      router.parse("open notepad and write something") is None)
check("plain open still claimed",
      getattr(router.parse("open notepad"), "action", None) is not None)


# --- the planner's output parsing -------------------------------------------
check("json in prose", agent._parse('Sure! {"say": "hi"} hope that helps')
      == {"say": "hi"})
check("broken json", agent._parse("{not json at all") is None)
check("no json", agent._parse("just talking") is None)


# --- the planner cannot exceed its tool list, and cannot self-authorize -----
calls: list[Action] = []


def allow(a: Action) -> bool:
    calls.append(a)
    return True


def deny(a: Action) -> bool:
    calls.append(a)
    return False


check("summarize_document is a tool", "summarize_document" in agent.TOOLS)

msg, ran = agent._call("rm_rf", {"path": "C:/"}, allow)
check("unknown tool refused", not ran and "no tool" in msg)
check("unknown tool never reached the guard", not calls)

msg, ran = agent._call("list_dir", {"path": str(Path.home())}, deny)
check("denied tool does not run", not ran and "did not approve" in msg)

calls.clear()
with tempfile.TemporaryDirectory() as d:
    target = str(Path(d) / "note.txt")
    msg, ran = agent._call(
        "write_file", {"path": target, "content": "hi", "bogus": 1}, allow)
    check("write ran", ran and Path(target).read_text() == "hi")
    check("unknown arg dropped", "bogus" not in calls[-1].detail)
    check("write is not LOW", calls[-1].risk is not Risk.LOW)

    msg, _ = agent._call("write_file",
                         {"path": str(win / "x.txt"), "content": "hi"}, allow)
    check("OS write refused by the action too", "won't write" in msg)


# --- confirm_all_actions ----------------------------------------------------
class _Cfg:
    trusted_actions = ["open_app"]
    require_second_factor_for_high = True
    require_second_factor_for_medium = False
    confirm_all_actions = True


class _Audit:
    def record(self, *a, **k):
        pass


asked: list[str] = []


def watch(prompt: str) -> bool:
    asked.append(prompt)
    return True


guard = PermissionGuard(_Cfg(), _Audit(), identity=None)

guard.authorize(Action("screenshot", "capture the screen", Risk.LOW), watch, watch)
check("LOW action is confirmed when confirm_all_actions is on", len(asked) == 1)

guard.authorize(Action("open_app", "open chrome", Risk.MEDIUM), watch, watch)
check("trusted action is confirmed too", len(asked) == 2)

guard.authorize(Action("chat", "a spoken reply", Risk.LOW), watch, watch)
check("conversation is never confirmed", len(asked) == 2)

guard.authorize(Action("ask_library", "look up a book", Risk.LOW), watch, watch)
check("book lookups are hands-free", len(asked) == 2)

# Added 2026-09-27: read-only and touch nothing, same footing as ask_library.
guard.authorize(Action("list_dir", "list something", Risk.LOW), watch, watch)
check("listing a folder is hands-free", len(asked) == 2)

guard.authorize(Action("disk_usage", "free space", Risk.LOW), watch, watch)
check("free space is hands-free", len(asked) == 2)

# The boundary that matters: the exemption is for actions that produce text
# and change nothing. Anything that writes, launches or types must still ask,
# however low its risk tier looks.
guard.authorize(Action("read_file", "read notes.md", Risk.LOW), watch, watch)
check("reading a file still confirms - it can disclose", len(asked) == 3)

guard.authorize(Action("write_file", "save a note", Risk.MEDIUM), watch, watch)
check("writing still confirms", len(asked) == 4)

guard.authorize(Action("type_text", "type hello", Risk.MEDIUM), watch, watch)
check("typing still confirms", len(asked) == 5)

_Cfg.confirm_all_actions = False
guard.authorize(Action("screenshot", "capture the screen", Risk.LOW), watch, watch)
check("LOW is silent again when the flag is off", len(asked) == 5)

print(f"\n{ok} passed, {fail} failed")
sys.exit(1 if fail else 0)
