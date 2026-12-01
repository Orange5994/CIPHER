"""Command or conversation? Each phrase must land on the right side.

"cmd"  - the regex router (or, once trained, the intent brain) claims it.
"chat" - nothing claims it, so it falls through to conversation.

Rebuilt 2026-10-07: the cases are the originals recovered from the session
logs, plus the router-greediness cases from the project notes.
Run:  ./.venv/Scripts/python.exe tests/test_routing.py
"""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from cipher.control import brain_router, router  # noqa: E402

CASES = [
    # --- commands -----------------------------------------------------------
    ("what time is it", "cmd"),
    ("time", "cmd"),
    ("what's the date", "cmd"),
    ("what day is it", "cmd"),
    ("take a screenshot", "cmd"),
    ("open notepad", "cmd"),
    ("turn the volume up", "cmd"),
    ("set brightness to 40", "cmd"),
    ("lock the screen", "cmd"),
    ("scan localhost", "cmd"),
    ("scan the area", "cmd"),      # room_scan, not a port scan of host "area"
    ("what's in my documents folder", "cmd"),
    # Power. "start" used to match inside "restart", so anything that named
    # what to restart became open_app - and open_app is in trusted_actions, so
    # a HIGH action ran with no confirmation and then said it couldn't find an
    # app called 'pc'. Bare "restart" worked, which is why it went unnoticed.
    ("restart the pc", "cmd"),
    ("restart my computer please", "cmd"),
    ("reboot the computer", "cmd"),
    ("restart", "cmd"),
    ("restart it", "cmd"),
    # --- must fall through to CHAT -----------------------------------------
    # Greedy keyword rules swallowed these once a chat layer existed behind
    # the router (see the router-greediness note).
    ("how was your day", "chat"),
    ("i finished on time", "chat"),
    ("did you have a good time", "chat"),
    ("maybe some day", "chat"),
    ("i shipped something today", "chat"),
    ("tell me a joke", "chat"),
    ("my back hurts from sitting", "chat"),
    # The other half of the restart fix: making that rule reachable also made
    # it greedy, and this one is HIGH - claiming narration means a PIN prompt
    # in the middle of small talk. Only the machine gets restarted.
    ("i had to restart my day", "chat"),
    ("we should restart the negotiations", "chat"),
    ("let's restart that conversation", "chat"),

    # disk_usage used to be a bare \b(disk|storage|space|drive)\b. "drive" is an
    # ordinary word, and in the live session of 2026-09-17 asking to OPEN a
    # folder was answered with free disk space, twice. Asking about capacity
    # must still work; merely saying "drive" or "space" must not.
    ("how much space do i have left", "cmd"),
    ("how much free space is there", "cmd"),
    ("what's my disk usage", "cmd"),
    ("check disk space", "cmd"),
    ("how full is my drive", "cmd"),
    ("how much storage is left", "cmd"),
    ("am i running out of space", "cmd"),
    # "open ..." is an imperative, so the command path SHOULD claim it. It
    # resolves to no app and says so plainly ("I couldn't find an app called
    # ..."), which is the honest answer to a folder CIPHER has no way to
    # locate - and a world better than reporting free disk space, which is
    # what it used to do.
    ("can you open the business folder i'm having in my drive", "cmd"),
    ("i think i have that folder in another drive", "chat"),
    ("i need some space to think", "chat"),
    ("give me a bit of space", "chat"),

    # The brain claimed make_folder at 1.00 on plain narration, which is MEDIUM
    # and so produced a confirmation prompt mid-sentence. Creating something
    # has to be asked for.
    ("i think i have that folder in another race", "chat"),
    ("that folder is on my other machine", "chat"),
    ("make a folder called notes", "cmd"),
    ("create a folder called reports", "cmd"),

    # 2026-10-25: "go to" handed the whole request to open_url, which opened
    # https://search the NVIDIA website and tell me... A request goes to the
    # planner; only a real address is claimed.
    # 2026-10-31: "summarize <anything>" was a dataset analysis, three times in
    # one session. Only a data/image FILE is claimed by the rule.
    ("analyze sales.csv", "cmd"),
    ("go to github.com", "cmd"),
    ("open https://www.nvidia.com", "cmd"),

    # 2026-11-13: looking something up online is asked for, never guessed from
    # a keyword - "research" and "google" are ordinary words.
    ("search the web for the Kronos terminal", "cmd"),
    ("can you research the new Nvidia chips", "cmd"),
    ("what are people saying about the budget", "cmd"),
    ("latest news on the cricket world cup", "cmd"),
    ("i did some research on my own", "chat"),
    ("google is a big company", "chat"),
    ("my research is going badly", "chat"),
]


def _research(text: str) -> str | None:
    task = router.parse(text)
    return task.action.detail if task and task.action.name == "research" else None


# What is searched for is the SUBJECT: not the lead-in, not the instruction.
assert "'the Kronos terminal'" in _research(
    "I just want you to search the web for the Kronos terminal and tell me who is saying what")
assert "'electric cars in India'" in _research("What are people saying about electric cars in India?")
# A subject is not a command: this must not take a screenshot.
assert "'screenshot tools'" in _research("research screenshot tools")
assert _research("take a screenshot") is None

from cipher.control.actions import web_address  # noqa: E402
from cipher.voice.assistant import _is_hallucination  # noqa: E402

assert router.parse("go to search the nvidia website and tell me what models "
                    "they have published") is None
assert web_address("nvidia.com") == "https://nvidia.com"
assert web_address("https://www.google.com/search?q=nvidia") is not None
assert web_address("search the NVIDIA website and tell me") is None
assert web_address("https://search the NVIDIA website") is None
assert web_address("youtube") is None
assert _is_hallucination("Closed Captioning by Kris Brandhagen.")
assert _is_hallucination("Subtitles by the Amara.org community")
assert not _is_hallucination("caption this image by tomorrow please")


def claimed(text: str) -> str:
    if router.parse(text) is not None:
        return "cmd"
    return "cmd" if brain_router.parse(text) is not None else "chat"


fails = 0
for text, want in CASES:
    got = claimed(text)
    if got != want:
        fails += 1
        task = router.parse(text) or brain_router.parse(text)
        print(f"  FAIL {text!r}: want {want}, got {got}"
              + (f" ({task.action.name})" if task else ""))
print(f"{len(CASES) - fails} passed, {fails} failed")
sys.exit(1 if fails else 0)
