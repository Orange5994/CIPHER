"""Object recognition still works with torchvision's extension blocked.

Run:  ./.venv/Scripts/python.exe tests/test_vision_fallback.py

Windows Smart App Control blocks `torchvision/_C.pyd` on this laptop (WinError
4551), so `import torchvision` fails and `python -m cipher identify` died with
it. Classification needs none of that extension's ops, so CIPHER carries the
MobileNetV2 architecture itself and loads the SAME cached weights.

"Same weights" is a strong claim, so it is checked rather than asserted: a
strict state_dict load, the exact published parameter count, and preprocessing
verified against the ImageNet constants to four decimals. Get any of those
wrong and the classifier still runs - it just quietly answers worse, which is
the failure this test exists to prevent.
"""

from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

ok = bad = 0


def check(label: str, cond: bool) -> None:
    global ok, bad
    if cond:
        ok += 1
        print(f"  ok   {label}")
    else:
        bad += 1
        print(f"  FAIL {label}")


import torch  # noqa: E402
from PIL import Image  # noqa: E402

from cipher.analysis import _mobilenet as M  # noqa: E402
from cipher.analysis.vision import ObjectRecognizer, _imagenet_categories  # noqa: E402

CKPT = Path(torch.hub.get_dir()) / "checkpoints" / "mobilenet_v2-7ebf99e0.pth"

print("\nthe architecture matches the pretrained checkpoint")
if not CKPT.exists():
    print(f"  SKIP - weights not cached at {CKPT}")
else:
    model = M.load(str(CKPT))            # strict=True inside: raises on mismatch
    check("state_dict loads strictly (every name and shape)", True)
    n = sum(p.numel() for p in model.parameters())
    check(f"parameter count is MobileNetV2's published 3,504,872 (got {n:,})",
          n == 3_504_872)
    with torch.no_grad():
        out = model(torch.zeros(1, 3, 224, 224))
    check("output is 1000 ImageNet logits", tuple(out.shape) == (1, 1000))

print("\npreprocessing matches the ImageNet recipe exactly")
# A pure-red image pins down channel ORDER and normalisation together:
#   R -> (1-0.485)/0.229, G -> -0.456/0.224, B -> -0.406/0.225
t = M.preprocess(Image.new("RGB", (300, 300), (255, 0, 0)))
check("batch is 1x3x224x224", tuple(t.shape) == (1, 3, 224, 224))
got = [round(float(t[0, c].mean()), 4) for c in range(3)]
check(f"red image normalises to {got} (RGB order, ImageNet mean/std)",
      got == [2.2489, -2.0357, -1.8044])
t = M.preprocess(Image.new("RGB", (300, 300), (0, 255, 0)))
check("green image puts the peak on channel 1",
      max(range(3), key=lambda c: float(t[0, c].mean())) == 1)
# A non-square image must be short-side resized then centre cropped, not squashed.
check("a wide image still yields a square crop",
      tuple(M.preprocess(Image.new("RGB", (900, 300), (128, 64, 32))).shape)
      == (1, 3, 224, 224))

print("\nthe class names load without importing torchvision")
cats = _imagenet_categories()
check("1000 categories", len(cats) == 1000)
check("index 207 is 'golden retriever'", cats[207] == "golden retriever")
check("index 967 is 'espresso'", cats[967] == "espresso")

print("\nend to end through ObjectRecognizer")
shots = sorted(Path("data/screenshots").glob("*.png"))
r = ObjectRecognizer()
r._ensure_loaded()
check(f"a backend loaded ({r.backend})", r.backend in ("torchvision", "builtin"))
if shots:
    res = r.classify(str(shots[0]), topk=3)
    labels = [lbl for lbl, _ in res]
    check(f"classifies a real screenshot -> {labels}",
          len(res) == 3 and all(0.0 <= p <= 1.0 for _, p in res))
    # A screenshot is a screen. If weights or preprocessing were wrong this
    # would be unrelated noise instead.
    check("the answer is screen-like, not random",
          any(w in " ".join(labels) for w in
              ("web site", "screen", "television", "monitor", "desktop")))
else:
    print("  SKIP - no screenshot in data/screenshots to classify")

print(f"\n  {ok}/{ok + bad} correct, {bad} wrong\n")
sys.exit(1 if bad else 0)
