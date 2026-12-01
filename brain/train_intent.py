"""Train the intent brain: command -> structured CIPHER action.

This is the same GPT from model.py, but the objective is different from
free-text training in one important way: the loss is computed **only on the
completion**. The model is never rewarded for predicting the user's words back
at itself - all of its capacity goes into the mapping that matters.

    >> could you turn the volume up please
    => set_volume: up
       ^^^^^^^^^^^^^^^ the only part that carries loss

Because the output space is closed (see intents.py), a very small model does
this well. Accuracy here is exact-match on held-out phrasings *and* held-out
slot values, which is the number worth quoting - not the loss.

Usage:
  python brain/make_intent_data.py --n 40000
  python brain/train_intent.py --steps 4000
"""

from __future__ import annotations

import argparse
import json
import math
import string
import time
from pathlib import Path

import torch

from intents import format_intent, format_prompt, parse_intent
from model import GPT, GPTConfig
from tokenizer import CharTokenizer

DEFAULT_OUT = Path(__file__).parent / "out" / "intent"
DEFAULT_DATA = Path(__file__).parent / "data"


def load_rows(path: Path) -> list[dict]:
    return [json.loads(line) for line in
            path.read_text(encoding="utf-8").splitlines() if line.strip()]


def encode_split(rows: list[dict], tok: CharTokenizer, block: int):
    """Turn rows into (x, y) tensors with the prompt masked out of the loss."""
    xs, ys = [], []
    for r in rows:
        prompt = format_prompt(r["text"])
        full = prompt + format_intent(r["intent"], r["arg"]) + "\n"
        ids = tok.encode(full)
        if len(ids) > block:
            continue                       # far longer than any real command
        p_len = len(tok.encode(prompt))
        x = ids[:-1] + [0] * (block - len(ids))
        y = ids[1:] + [-1] * (block - len(ids))
        for i in range(min(p_len - 1, len(y))):
            y[i] = -1                      # no loss on the user's own words
        xs.append(x[:block])
        ys.append(y[:block])
    return torch.tensor(xs, dtype=torch.long), torch.tensor(ys, dtype=torch.long)


@torch.no_grad()
def exact_match(model, rows: list[dict], tok: CharTokenizer, device: str,
                block: int, limit: int = 400) -> tuple[float, float, list[tuple]]:
    """Greedy-decode each command and compare the parsed intent to the label.

    Prompts are grouped by length so a whole group decodes as one batch - with
    learned position embeddings, left-padding would shift every position and
    quietly degrade the result.
    """
    model.eval()
    # Stride, don't truncate. The val file is ordered held-out-phrasings first,
    # so rows[:limit] would silently score only the hardest half of it.
    if len(rows) > limit:
        rows = rows[::len(rows) // limit][:limit]
    by_len: dict[int, list[dict]] = {}
    for r in rows:
        ids = tok.encode(format_prompt(r["text"]))
        by_len.setdefault(len(ids), []).append(r)

    correct = 0
    name_correct = 0
    wrong: list[tuple] = []
    newline = tok.stoi.get("\n")
    for length, group in by_len.items():
        for i in range(0, len(group), 64):
            chunk = group[i:i + 64]
            idx = torch.tensor([tok.encode(format_prompt(r["text"])) for r in chunk],
                               dtype=torch.long, device=device)
            done = torch.zeros(len(chunk), dtype=torch.bool, device=device)
            for _ in range(block - length - 1):
                logits, _ = model(idx[:, -block:])
                nxt = logits[:, -1, :].argmax(dim=-1, keepdim=True)
                idx = torch.cat([idx, nxt], dim=1)
                done |= (nxt.squeeze(1) == newline)
                if bool(done.all()):
                    break
            for r, seq in zip(chunk, idx.tolist()):
                text = tok.decode(seq[length:]).split("\n")[0]
                got = parse_intent(text)
                want = (r["intent"], r["arg"])
                if got and got[0] == want[0]:
                    name_correct += 1        # right action, maybe wrong slot
                if got == want:
                    correct += 1
                elif len(wrong) < 10:
                    wrong.append((r["text"], want, got or text))
    model.train()
    n = max(len(rows), 1)
    return correct / n, name_correct / n, wrong


def lr_at(step: int, total: int, base_lr: float, warmup: int,
          min_ratio: float = 0.05) -> float:
    if step < warmup:
        return base_lr * step / max(warmup, 1)
    progress = (step - warmup) / max(total - warmup, 1)
    cos = 0.5 * (1.0 + math.cos(math.pi * min(progress, 1.0)))
    return base_lr * (min_ratio + (1 - min_ratio) * cos)


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--data", default=str(DEFAULT_DATA))
    ap.add_argument("--out", default=str(DEFAULT_OUT))
    ap.add_argument("--steps", type=int, default=4000)
    ap.add_argument("--batch_size", type=int, default=64)
    ap.add_argument("--n_layer", type=int, default=4)
    ap.add_argument("--n_head", type=int, default=4)
    ap.add_argument("--n_embd", type=int, default=256)
    ap.add_argument("--dropout", type=float, default=0.1)
    ap.add_argument("--lr", type=float, default=1e-3)
    ap.add_argument("--warmup", type=int, default=100)
    ap.add_argument("--eval_interval", type=int, default=250)
    args = ap.parse_args()

    data_dir, out_dir = Path(args.data), Path(args.out)
    out_dir.mkdir(parents=True, exist_ok=True)
    train_rows = load_rows(data_dir / "intents_train.jsonl")
    val_rows = load_rows(data_dir / "intents_val.jsonl")
    print(f"Examples: {len(train_rows):,} train / {len(val_rows):,} val")

    device = "cuda" if torch.cuda.is_available() else "cpu"
    print(f"Device: {device}"
          + (f" ({torch.cuda.get_device_name(0)})" if device == "cuda"
             else " (no GPU - slow)"))

    # The vocabulary covers the dataset *plus* all printable ASCII, so a command
    # containing a character no template happened to use still encodes cleanly.
    corpus = "".join(format_prompt(r["text"]) + format_intent(r["intent"], r["arg"])
                     + "\n" for r in train_rows + val_rows)
    tok = CharTokenizer.from_text(corpus + string.printable)
    tok.save(out_dir / "tokenizer.json")
    print(f"Vocabulary: {tok.vocab_size} characters")

    longest = max(len(tok.encode(format_prompt(r["text"])
                                 + format_intent(r["intent"], r["arg"]) + "\n"))
                  for r in train_rows + val_rows)
    block = min(256, longest + 8)
    print(f"Longest example: {longest} tokens -> block_size {block}")

    xtr, ytr = encode_split(train_rows, tok, block)
    xva, yva = encode_split(val_rows, tok, block)
    xtr, ytr = xtr.to(device), ytr.to(device)
    xva, yva = xva.to(device), yva.to(device)

    cfg = GPTConfig(vocab_size=tok.vocab_size, block_size=block,
                    n_layer=args.n_layer, n_head=args.n_head,
                    n_embd=args.n_embd, dropout=args.dropout)
    model = GPT(cfg).to(device)
    print(f"Model: {model.num_params() / 1e6:.2f}M parameters")

    opt = torch.optim.AdamW(model.parameters(), lr=args.lr, betas=(0.9, 0.95),
                            weight_decay=0.1)
    use_amp = device == "cuda"
    scaler = torch.amp.GradScaler("cuda", enabled=use_amp)

    @torch.no_grad()
    def val_loss() -> float:
        model.eval()
        total, n = 0.0, 0
        for i in range(0, min(len(xva), 2048), 128):
            _, loss = model(xva[i:i + 128], yva[i:i + 128])
            total += loss.item()
            n += 1
        model.train()
        return total / max(n, 1)

    t0 = time.time()
    best_acc = -1.0
    for step in range(1, args.steps + 1):
        for g in opt.param_groups:
            g["lr"] = lr_at(step, args.steps, args.lr, args.warmup)
        ix = torch.randint(len(xtr), (args.batch_size,), device=device)
        with torch.amp.autocast("cuda", enabled=use_amp):
            _, loss = model(xtr[ix], ytr[ix])
        opt.zero_grad(set_to_none=True)
        scaler.scale(loss).backward()
        scaler.unscale_(opt)
        torch.nn.utils.clip_grad_norm_(model.parameters(), 1.0)
        scaler.step(opt)
        scaler.update()

        if step % args.eval_interval == 0 or step == 1:
            acc, name_acc, wrong = exact_match(model, val_rows, tok, device, block)
            print(f"step {step:>5}/{args.steps} | train {loss.item():.4f} "
                  f"| val {val_loss():.4f} | action {name_acc * 100:.1f}% "
                  f"| exact {acc * 100:.1f}% | {time.time() - t0:.0f}s", flush=True)
            if acc > best_acc:
                best_acc = acc
                torch.save({"model": model.state_dict(), "cfg": cfg.__dict__,
                            "step": step, "accuracy": acc},
                           out_dir / "ckpt.pt")

    acc, name_acc, wrong = exact_match(model, val_rows, tok, device, block,
                                       limit=len(val_rows))
    print(f"\nFinal on all {len(val_rows)} val examples: "
          f"action {name_acc * 100:.1f}% | exact (action+slot) {acc * 100:.1f}%")
    print(f"Best saved: {best_acc * 100:.1f}% -> {out_dir / 'ckpt.pt'}")
    if wrong:
        print("\nA few it still gets wrong:")
        for text, want, got in wrong:
            print(f"  {text!r}\n     want {want}  got {got}")

    # The number that matters most: the owner's real speech, never trained on.
    real = Path(__file__).parent / "real_phrases.jsonl"
    if real.exists():
        held = [r for r in load_rows(real) if r["split"] == "test"]
        model.load_state_dict(torch.load(out_dir / "ckpt.pt")["model"])
        acc, name_acc, wrong = exact_match(model, held, tok, device, block,
                                           limit=len(held))
        print(f"\nReal held-out phrases ({len(held)}): action {name_acc * 100:.1f}% "
              f"| exact {acc * 100:.1f}%")
        for text, want, got in wrong:
            print(f"  {text!r}\n     want {want}  got {got}")


if __name__ == "__main__":
    main()
