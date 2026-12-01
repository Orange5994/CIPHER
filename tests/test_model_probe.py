"""Does this GGUF actually drive the planner? Point it at a model and see.

Added 2026-09-25, because "should we swap the chat model" kept being argued
from benchmark tables instead of measured on this laptop. The planner's whole
job is to emit ONE JSON object per turn; a model that narrates instead is
useless here no matter how it scores on MMLU. That is the number this
measures, on the real system prompt, through the real parser.

    ./.venv/Scripts/python.exe tests/test_model_probe.py                  # current model
    ./.venv/Scripts/python.exe tests/test_model_probe.py models/Other.gguf

FIRST-TRY is the column that matters. `agent.run` will nudge a model once for
JSON, so a low score is survivable - but every nudge is a second round trip
the owner waits through, and the 2026-09-18 session where CIPHER said "done"
without doing anything was this failure getting past the nudge.
"""

from __future__ import annotations

import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from cipher import agent                      # noqa: E402
from cipher.chat import client, server        # noqa: E402
from cipher.config import Config              # noqa: E402

# Real commands, weighted to what has actually gone wrong. The expectation is
# the SHAPE of the reply, not a specific tool - several of these have more
# than one defensible plan, and grading the tool choice would measure my
# opinion rather than the model.
PROMPTS: list[tuple[str, str]] = [
    ("what does my machine learning book say about clustering", "tool"),
    ("what is that book about",                                 "tool"),
    ("tell me what you learned from the ML book",               "tool"),
    ("list the files in my downloads",                          "tool"),
    ("open notepad",                                            "tool"),
    ("make a folder called reports on my desktop",              "tool"),
    ("save a note on my desktop saying buy milk",               "tool"),
    ("how much space is left on the d drive",                   "tool"),
    ("take a screenshot",                                       "tool"),
    ("put notes.md in quarantine",                              "tool"),
    ("hi there",                                                "say"),
    ("how was your day",                                        "say"),
    ("i'm knackered, long day",                                 "say"),
    ("what can you actually do",                                "say"),
]


def probe(model_path: str = "") -> int:
    cfg = Config.load()
    if model_path:
        cfg.chat_model_path = model_path     # in memory only; config.json untouched

    try:
        handle = server.start(cfg)
    except server.ChatServerError as e:
        print(f"could not start a server: {e}")
        return 1

    print(f"model   : {handle.model.name} "
          f"({handle.model.stat().st_size / 1e9:.2f} GB)")
    system = agent._system_prompt(getattr(cfg, "owner_title", ""))
    print(f"prompts : {len(PROMPTS)}\n")

    first_try = shape_ok = 0
    chars = elapsed = 0.0
    for text, want in PROMPTS:
        messages = [{"role": "system", "content": system},
                    {"role": "user", "content": text}]
        t0 = time.perf_counter()
        try:
            raw = client.complete(handle, messages, max_tokens=300,
                                  temperature=0.3)
        except client.ChatClientError as e:
            print(f"  FAIL  {text!r}: {e}")
            continue
        dt = time.perf_counter() - t0
        elapsed += dt
        chars += len(raw)

        out = agent._parse(raw)
        got = "none"
        if out is not None:
            first_try += 1
            got = "tool" if "tool" in out else "say" if "say" in out else "?"
            if got == want:
                shape_ok += 1
            # A named tool must exist, or the planner refuses it anyway.
            if got == "tool" and out.get("tool") not in agent.TOOLS:
                got = f"tool:{out.get('tool')!r} NOT A TOOL"
        mark = "ok  " if out is not None and got == want else "BAD "
        print(f"  {mark} want={want:4} got={got:10} {dt:5.2f}s  {text!r}")
        if out is None:
            print(f"        no JSON -> {raw.strip()[:90]!r}")

    n = len(PROMPTS)
    print(f"\n  first-try JSON : {first_try}/{n}"
          f"   ({100 * first_try / n:.0f}%)   <- the number that matters")
    print(f"  right shape    : {shape_ok}/{n}   ({100 * shape_ok / n:.0f}%)")
    if elapsed:
        print(f"  speed          : {chars / elapsed:.0f} chars/s over {elapsed:.1f}s")
    return 0 if first_try == n else 1


if __name__ == "__main__":
    try:
        code = probe(sys.argv[1] if len(sys.argv) > 1 else "")
    finally:
        server.stop()        # never leave 2.5 GB on the GPU (6 GB is shared)
    sys.exit(code)
