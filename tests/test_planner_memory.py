"""The planner remembers the last few turns. Needs no model server.

Before 2026-09-27 `agent.run` built `[system, user]` fresh every call, so
"open notepad" -> "now write hello in it" had no antecedent for "it", and
"what is THAT book about" had no antecedent for "that" (which is the one case
tests/test_model_probe.py caught the live model failing).

Two halves, and both have to hold or the feature is silently half-wired:
  * the CONTROLLER writes outcomes in - including regex-router hits, which
    never reach the planner at all and are most commands;
  * the PLANNER reads them back out into the messages it actually sends.

The read half is checked by intercepting client.complete, because "it is in
the session object" is not the same claim as "it reached the model".
"""

from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from cipher import agent, chat                    # noqa: E402
from cipher.chat import client, server            # noqa: E402
from cipher.config import Config                  # noqa: E402
from cipher.control.controller import Controller  # noqa: E402

CFG = Config.load()
_passed = _failed = 0


def check(label: str, cond: bool) -> None:
    global _passed, _failed
    if cond:
        _passed += 1
        print(f"  ok   {label}")
    else:
        _failed += 1
        print(f"  FAIL {label}")


def _controller() -> Controller:
    """A Controller without touching data/ - it only needs .config here.

    Same trick tests/test_voice_sim.py uses on Assistant: __init__ would build
    an audit log, an identity and a guard, none of which _remember uses.
    """
    c = Controller.__new__(Controller)
    c.config = CFG
    return c


def test_controller_records() -> None:
    chat.reset()
    c = _controller()
    c._remember("open notepad", "Opened Notepad.")
    turns = chat.session(CFG).history()
    check("controller records the command", turns[0] == {
        "role": "user", "content": "open notepad"})
    check("controller records what it said", turns[1] == {
        "role": "assistant", "content": "Opened Notepad."})

    c._remember("list my downloads", "x" * 500)
    check("a long listing is truncated, not stored whole",
          len(chat.session(CFG).history()[-1]["content"]) == 200)

    before = len(chat.session(CFG).history())
    c._remember("something", "")
    check("an empty outcome is not recorded",
          len(chat.session(CFG).history()) == before)


def test_history_reaches_the_model() -> None:
    chat.reset()
    chat.session(CFG).add("user", "open notepad")
    chat.session(CFG).add("assistant", "Opened Notepad.")

    seen: dict = {}

    def fake_complete(handle, messages, **kw):
        seen["messages"] = messages
        return '{"say": "Writing it now."}'

    real_start, real_complete = server.start, client.complete
    server.start = lambda cfg=None: object()
    client.complete = fake_complete
    try:
        out = agent.run("now write hello in it", CFG, lambda a: True)
    finally:
        server.start, client.complete = real_start, real_complete

    msgs = seen.get("messages") or []
    contents = [m["content"] for m in msgs]
    check("the planner answered", out == "Writing it now.")
    check("system prompt is still first",
          bool(msgs) and msgs[0]["role"] == "system")
    check("the earlier command reached the model",
          "open notepad" in contents)
    check("the earlier reply reached the model",
          "Opened Notepad." in contents)
    check("the new command is last",
          bool(msgs) and msgs[-1] == {"role": "user",
                                      "content": "now write hello in it"})


def test_planner_does_not_write_history() -> None:
    """Tool results must not persist - that is where document text lives."""
    chat.reset()
    seen: dict = {"n": 0}

    def fake_complete(handle, messages, **kw):
        seen["n"] += 1
        if seen["n"] == 1:
            return '{"tool": "ask_library", "args": {"question": "clustering", "doc": ""}}'
        return '{"say": "It covers k-means."}'

    real_start, real_complete = server.start, client.complete
    server.start = lambda cfg=None: object()
    client.complete = fake_complete
    try:
        agent.run("what does the book say about clustering", CFG,
                  lambda a: False)      # refuse, so nothing is really read
    finally:
        server.start, client.complete = real_start, real_complete

    check("the planner wrote nothing into the shared history",
          chat.session(CFG).history() == [])


def test_empty_tool_is_never_spoken() -> None:
    """2026-10-31: JSON naming no tool made the owner hear
    "There is no tool called ''"."""
    replies = iter(['{"tool": "ask_library", "args": {"question": "x", "doc": ""}}',
                    '{"tool": "", "args": {}}',
                    '{"say": "Here is the plot."}'])
    real_start, real_complete = server.start, client.complete
    server.start = lambda cfg=None: object()
    client.complete = lambda handle, messages, **kw: next(replies)
    try:
        after = agent.run("tell me the plot", CFG, lambda a: False)
        client.complete = lambda handle, messages, **kw: '{"tool": ""}'
        before = agent.run("what is a tuple", CFG, lambda a: False)
    finally:
        server.start, client.complete = real_start, real_complete
    check("empty tool after a lookup -> the model's answer", after == "Here is the plot.")
    check("empty tool first -> handed to chat", before == agent.TO_CHAT)


if __name__ == "__main__":
    test_controller_records()
    test_history_reaches_the_model()
    test_planner_does_not_write_history()
    test_empty_tool_is_never_spoken()
    chat.reset()
    print(f"\n  {_passed} passed, {_failed} failed")
    sys.exit(1 if _failed else 0)
