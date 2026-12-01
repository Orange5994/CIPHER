"""Run the trained intent brain: text in, structured intent out.

Kept deliberately small and dependency-light so CIPHER's runtime venv can import
it. Loading is lazy and cached - the first call pays for the checkpoint, every
call after it is a handful of forward passes on a ~5M-param model.

  python brain/intent_infer.py "could you turn the volume up"
"""

from __future__ import annotations

import math
import sys
from dataclasses import dataclass
from pathlib import Path

BRAIN_DIR = Path(__file__).resolve().parent
DEFAULT_OUT = BRAIN_DIR / "out" / "intent"

# brain/ modules import each other flatly (`from model import GPT`), so make the
# directory importable when this is loaded from inside the cipher package.
if str(BRAIN_DIR) not in sys.path:
    sys.path.insert(0, str(BRAIN_DIR))


@dataclass(frozen=True)
class Prediction:
    name: str                 # an intent name from intents.INTENTS
    arg: str | None
    confidence: float         # geometric mean over the whole completion
    action_confidence: float  # the weakest step while spelling the action name
    raw: str                  # exactly what the model emitted, for the audit trail


class IntentBrain:
    """A loaded intent model. Construct once, call `predict` many times."""

    def __init__(self, out_dir: str | Path = DEFAULT_OUT) -> None:
        import torch                                   # lazy: heavy import
        from model import GPT, GPTConfig
        from tokenizer import CharTokenizer

        out = Path(out_dir)
        self.device = "cuda" if torch.cuda.is_available() else "cpu"
        self.tok = CharTokenizer.load(out / "tokenizer.json")
        ckpt = torch.load(out / "ckpt.pt", map_location=self.device)
        self.cfg = GPTConfig(**ckpt["cfg"])
        self.model = GPT(self.cfg).to(self.device)
        self.model.load_state_dict(ckpt["model"])
        self.model.eval()
        self.accuracy = ckpt.get("accuracy")

    def predict(self, text: str) -> Prediction | None:
        """Greedy-decode one intent line. None if the model emits nonsense."""
        import torch
        from intents import format_prompt, parse_intent

        prompt = self.tok.encode(format_prompt(text.strip()))
        if not prompt or len(prompt) >= self.cfg.block_size:
            return None
        idx = torch.tensor([prompt], dtype=torch.long, device=self.device)
        newline = self.tok.stoi.get("\n")

        out_ids: list[int] = []
        logps: list[float] = []
        with torch.no_grad():
            for _ in range(self.cfg.block_size - len(prompt) - 1):
                logits, _ = self.model(idx[:, -self.cfg.block_size:])
                probs = torch.softmax(logits[0, -1, :].float(), dim=-1)
                nxt = int(probs.argmax())
                if nxt == newline:
                    break
                logps.append(math.log(max(float(probs[nxt]), 1e-9)))
                out_ids.append(nxt)
                idx = torch.cat(
                    [idx, torch.tensor([[nxt]], device=self.device)], dim=1)

        raw = self.tok.decode(out_ids)
        parsed = parse_intent(raw)
        if parsed is None:
            return None

        conf = math.exp(sum(logps) / len(logps)) if logps else 0.0

        # Averaged over the whole completion, confidence is close to useless:
        # a long path copied one character at a time drowns the one step that
        # actually mattered. The decision worth scoring is *which action* - the
        # characters before the ":" - and the weakest of those steps is the
        # honest measure of it. (Character-level tokens, so char index == token
        # index, which is what makes this slice exact.)
        colon = raw.find(":")
        name_logps = logps[:colon] if colon > 0 else logps
        action_conf = math.exp(min(name_logps)) if name_logps else 0.0

        return Prediction(parsed[0], parsed[1], conf, action_conf, raw)


_brain: IntentBrain | None = None


def get_brain(out_dir: str | Path = DEFAULT_OUT) -> IntentBrain | None:
    """Cached loader. Returns None if the brain hasn't been trained yet, so
    callers can fall back to the rule-based router without special-casing."""
    global _brain
    if _brain is None:
        out = Path(out_dir)
        if not (out / "ckpt.pt").exists():
            return None
        try:
            _brain = IntentBrain(out)
        except Exception:
            return None
    return _brain


def main() -> None:
    if len(sys.argv) < 2:
        print('usage: python brain/intent_infer.py "your command"')
        raise SystemExit(2)
    brain = get_brain()
    if brain is None:
        print("No trained intent brain. Run brain/train_intent.py first.")
        raise SystemExit(1)
    text = " ".join(sys.argv[1:])
    p = brain.predict(text)
    print(f"{text!r}\n  -> {p.name} arg={p.arg!r} "
          f"action_conf={p.action_confidence:.3f} conf={p.confidence:.3f}"
          if p else f"{text!r}\n  -> (unparseable: model output rejected)")


if __name__ == "__main__":
    main()
