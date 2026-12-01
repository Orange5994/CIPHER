"""Compare intent-brain checkpoints on the phrasings that used to misroute.

    ./.venv/Scripts/python.exe tests/test_brain_probe.py                    # live model
    ./.venv/Scripts/python.exe tests/test_brain_probe.py brain/out/intent2  # a candidate

Each phrase goes through the LIVE path - regex router, then the brain, then
chat - using the checkpoint you name, so the numbers are what the owner would
actually get. Nothing is executed; tasks are only parsed.

This is a comparison tool rather than a pass/fail gate: the checkpoint from
2026-09-06 scores 26/43 here by design, because most of these cases were
written to expose it. Run it on the old and the new model and compare.

Tiers:
  SEEN      phrasings that are (or are close to) training data
  HELD-OUT  wording deliberately kept OUT of make_intent_data.py, so this
            measures generalisation rather than recall
  KEEP      things that already worked and must not regress

Don't run this while a training job is going: it competes for the same CPU
and memory, and on 2026-09-07 that alone made training several times slower.
"""

from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
OUT_DIR = sys.argv[1] if len(sys.argv) > 1 else None
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "brain"))

from cipher.control import brain_router, router  # noqa: E402

CASES = [
    ("SEEN  brightness down", [
        ("dim the screen please", "set_brightness"),
        ("turn the brightness down", "set_brightness"),
        ("lower the brightness", "set_brightness"),
        ("the screen is too bright", "set_brightness"),
        ("make the screen dimmer", "set_brightness"),
    ]),
    ("SEEN  brightness up", [
        ("brighten the screen", "set_brightness"),
        ("turn up the brightness", "set_brightness"),
        ("increase the brightness", "set_brightness"),
    ]),
    ("HELD-OUT  brightness (wording never trained)", [
        ("knock the brightness down a bit", "set_brightness"),
        ("can you make it less bright", "set_brightness"),
        ("wind the brightness down", "set_brightness"),
        ("ease the brightness off", "set_brightness"),
        ("nudge the brightness up", "set_brightness"),
        ("pump the brightness up", "set_brightness"),
        ("it's too dark, brighten the display", "set_brightness"),
    ]),
    ("KEEP  brightness with a number", [
        ("set brightness to 40", "set_brightness"),
        ("brightness 70 percent", "set_brightness"),
        ("dim the screen to 20", "set_brightness"),
    ]),
    ("SEEN  quarantine, target first", [
        ("stick notes.md in quarantine", "quarantine"),
        ("send draft.txt to quarantine", "quarantine"),
        ("put notes.md in quarantine", "quarantine"),
        ("move report.pdf to quarantine", "quarantine"),
    ]),
    ("HELD-OUT  quarantine (wording never trained)", [
        ("shove notes.md in quarantine", "quarantine"),
        ("chuck report.pdf in quarantine", "quarantine"),
        ("file draft.txt into quarantine", "quarantine"),
    ]),
    ("KEEP  quarantine, verb first", [
        ("quarantine notes.md", "quarantine"),
        ("delete notes.md", "quarantine"),
        ("get rid of report.pdf", "quarantine"),
    ]),
    ("SEEN  display off is not a screenshot", [
        ("turn the screen off", "NOT screenshot"),
        ("shut the display", "NOT screenshot"),
    ]),
    ("HELD-OUT  display off", [
        ("can you switch the screen off", "NOT screenshot"),
        ("power down the display", "NOT power_shutdown"),
    ]),
    ("KEEP  screenshot still works", [
        ("take a screenshot", "screenshot"),
        ("grab the screen", "screenshot"),
        ("capture what's on screen", "screenshot"),
    ]),
    ("KEEP  power", [
        ("restart the pc", "power_restart"),
        ("restart my computer please", "power_restart"),
        ("shut down the laptop", "power_shutdown"),
        ("power off", "power_shutdown"),
    ]),
    ("KEEP  volume must not absorb brightness", [
        ("turn the volume down", "set_volume"),
        ("it's too loud", "set_volume"),
        ("crank the sound up", "set_volume"),
        ("mute", "set_volume"),
    ]),
]


def main() -> int:
    from intent_infer import get_brain
    brain = get_brain(OUT_DIR) if OUT_DIR else get_brain()
    if brain is None:
        print(f"no intent brain checkpoint found at {OUT_DIR or 'the default'}")
        return 1
    print(f"checkpoint: {OUT_DIR or 'brain/out/intent (live)'}")

    total = bad = 0
    per_tier: dict[str, list[int]] = {}
    for tier, rows in CASES:
        print("\n" + tier)
        per_tier[tier] = [0, 0]
        for phrase, want in rows:
            task = router.parse(phrase)
            if task is not None:
                claim, got = "regex", task.action.name
            else:
                # The same checkpoint as the column on the right - otherwise a
                # candidate's "live" result would silently come from the old one.
                bt = brain_router.parse(phrase, out_dir=OUT_DIR)
                claim = "brain" if bt is not None else "none"
                got = bt.action.name if bt is not None else "CHAT"

            p = brain.predict(phrase)
            raw = f"{p.name}: {p.arg}" if p.arg else p.name

            ok = got != want[4:] if want.startswith("NOT ") else got == want
            total += 1
            bad += not ok
            per_tier[tier][0] += ok
            per_tier[tier][1] += 1
            print(f"  {'ok  ' if ok else 'FAIL'} {phrase!r:<40} {claim:<5}"
                  f" -> {got:<16} | brain {raw!r} ({p.action_confidence:.2f})")

    print("\n  " + "-" * 60)
    for tier, (good, n) in per_tier.items():
        print(f"  {good}/{n:<3} {tier}")
    print(f"\n  TOTAL {total - bad}/{total} correct, {bad} wrong")
    return 1 if bad else 0


if __name__ == "__main__":
    raise SystemExit(main())
