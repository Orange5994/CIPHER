"""Train the from-scratch GPT on a text corpus.

Reads a plain-text corpus, tokenizes it (character-level), and trains the model
in model.py. Mixed precision + a fused attention kernel keep it inside a 6 GB
GPU. Saves a checkpoint + tokenizer you can then sample from with generate.py.

Usage:
  python brain/train.py --data brain/data/corpus.txt --steps 20000 --out brain/out/prose
  python brain/train.py                 # no --data: builds a corpus from the repo's own text

Run `python brain/corpus.py --help` first if you need a corpus to point at.
"""

from __future__ import annotations

import argparse
import math
import time
from pathlib import Path

import torch

from model import GPT, GPTConfig
from tokenizer import CharTokenizer

DEFAULT_OUT = Path(__file__).parent / "out"


def build_repo_corpus() -> str:
    """Fallback corpus: concatenate the project's own .md / .py text.
    Enough real text to prove training works without any download."""
    root = Path(__file__).resolve().parent.parent
    parts = []
    for pat in ("*.md", "cipher/**/*.py", "brain/*.py"):
        for f in root.glob(pat):
            try:
                parts.append(f.read_text(encoding="utf-8", errors="ignore"))
            except OSError:
                pass
    return "\n\n".join(parts)


def get_batch(data: torch.Tensor, block_size: int, batch_size: int, device: str):
    ix = torch.randint(len(data) - block_size - 1, (batch_size,))
    x = torch.stack([data[i:i + block_size] for i in ix])
    y = torch.stack([data[i + 1:i + 1 + block_size] for i in ix])
    return x.to(device, non_blocking=True), y.to(device, non_blocking=True)


@torch.no_grad()
def estimate_loss(model, splits, block_size, batch_size, device, iters=50):
    model.eval()
    out = {}
    for name, data in splits.items():
        losses = torch.zeros(iters)
        for k in range(iters):
            x, y = get_batch(data, block_size, batch_size, device)
            _, loss = model(x, y)
            losses[k] = loss.item()
        out[name] = losses.mean().item()
    model.train()
    return out


def lr_at(step: int, total: int, base_lr: float, warmup: int,
          min_ratio: float = 0.1) -> float:
    """Linear warmup, then cosine decay.

    A flat learning rate is fine for a toy run; over 20k+ steps on real prose the
    schedule is the difference between "it converged" and "it wandered". Warmup
    stops the first few noisy batches from wrecking the freshly-random weights;
    the cosine tail lets it settle into a minimum instead of bouncing around it.
    """
    if step < warmup:
        return base_lr * step / max(warmup, 1)
    progress = (step - warmup) / max(total - warmup, 1)
    cos = 0.5 * (1.0 + math.cos(math.pi * min(progress, 1.0)))
    return base_lr * (min_ratio + (1 - min_ratio) * cos)


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--data", help="path to a .txt corpus (default: repo text)")
    ap.add_argument("--out", default=str(DEFAULT_OUT),
                    help="directory for ckpt.pt + tokenizer.json")
    ap.add_argument("--steps", type=int, default=3000)
    ap.add_argument("--batch_size", type=int, default=32)
    ap.add_argument("--block_size", type=int, default=256)
    ap.add_argument("--n_layer", type=int, default=6)
    ap.add_argument("--n_head", type=int, default=6)
    ap.add_argument("--n_embd", type=int, default=384)
    ap.add_argument("--dropout", type=float, default=0.1)
    ap.add_argument("--lr", type=float, default=3e-4)
    ap.add_argument("--warmup", type=int, default=200)
    ap.add_argument("--eval_interval", type=int, default=250)
    ap.add_argument("--sample_interval", type=int, default=0,
                    help="every N steps, print a short sample (0 = never)")
    ap.add_argument("--resume", action="store_true",
                    help="continue from the checkpoint in --out")
    args = ap.parse_args()

    out_dir = Path(args.out)
    out_dir.mkdir(parents=True, exist_ok=True)

    device = "cuda" if torch.cuda.is_available() else "cpu"
    print(f"Device: {device}"
          + (f" ({torch.cuda.get_device_name(0)})" if device == "cuda"
             else " (no GPU - slow)"))

    text = Path(args.data).read_text(encoding="utf-8", errors="ignore") if args.data \
        else build_repo_corpus()
    print(f"Corpus: {len(text):,} characters")

    # On resume the vocabulary must match the checkpoint exactly, so reuse the
    # saved tokenizer rather than rebuilding one from this corpus.
    tok_path = out_dir / "tokenizer.json"
    if args.resume and tok_path.exists():
        tok = CharTokenizer.load(tok_path)
    else:
        tok = CharTokenizer.from_text(text)
        tok.save(tok_path)
    print(f"Vocabulary: {tok.vocab_size} unique characters")

    data = torch.tensor(tok.encode(text), dtype=torch.long)
    n = int(0.9 * len(data))
    splits = {"train": data[:n], "val": data[n:]}
    print(f"Tokens: {len(data):,} (train {n:,} / val {len(data) - n:,})")

    cfg = GPTConfig(vocab_size=tok.vocab_size, block_size=args.block_size,
                    n_layer=args.n_layer, n_head=args.n_head, n_embd=args.n_embd,
                    dropout=args.dropout)
    model = GPT(cfg).to(device)

    start_step = 0
    ckpt_path = out_dir / "ckpt.pt"
    if args.resume and ckpt_path.exists():
        ckpt = torch.load(ckpt_path, map_location=device)
        cfg = GPTConfig(**ckpt["cfg"])
        model = GPT(cfg).to(device)
        model.load_state_dict(ckpt["model"])
        start_step = ckpt.get("step", 0)
        print(f"Resumed from {ckpt_path} at step {start_step}")

    print(f"Model: {model.num_params() / 1e6:.1f}M parameters")

    opt = torch.optim.AdamW(model.parameters(), lr=args.lr, betas=(0.9, 0.95),
                            weight_decay=0.1)
    use_amp = device == "cuda"
    scaler = torch.amp.GradScaler("cuda", enabled=use_amp)

    t0 = time.time()
    best_val = float("inf")
    total = start_step + args.steps
    for step in range(start_step + 1, total + 1):
        for g in opt.param_groups:
            g["lr"] = lr_at(step, total, args.lr, args.warmup)

        x, y = get_batch(splits["train"], cfg.block_size, args.batch_size, device)
        with torch.amp.autocast("cuda", enabled=use_amp):
            _, loss = model(x, y)
        opt.zero_grad(set_to_none=True)
        scaler.scale(loss).backward()
        scaler.unscale_(opt)
        torch.nn.utils.clip_grad_norm_(model.parameters(), 1.0)
        scaler.step(opt)
        scaler.update()

        if step % args.eval_interval == 0 or step == start_step + 1:
            losses = estimate_loss(model, splits, cfg.block_size,
                                   args.batch_size, device)
            dt = time.time() - t0
            done = step - start_step
            eta = (dt / done) * (args.steps - done)
            lr_now = opt.param_groups[0]["lr"]
            print(f"step {step:>6}/{total} | train {losses['train']:.3f} "
                  f"| val {losses['val']:.3f} | lr {lr_now:.2e} "
                  f"| {dt:.0f}s | eta {eta / 60:.1f}m", flush=True)
            if losses["val"] < best_val:
                best_val = losses["val"]
                torch.save({"model": model.state_dict(), "cfg": cfg.__dict__,
                            "step": step, "val_loss": best_val}, ckpt_path)

        if args.sample_interval and step % args.sample_interval == 0:
            idx = torch.tensor([tok.encode("\n") or [0]], dtype=torch.long,
                               device=device)
            sample = tok.decode(model.generate(idx, 200, temperature=0.8,
                                               top_k=40)[0].tolist())
            model.train()
            print("  --- sample ---\n  " + sample.replace("\n", "\n  "), flush=True)

    print(f"Done in {time.time() - t0:.0f}s. Best val loss {best_val:.3f}. "
          f"Checkpoint: {ckpt_path}")


if __name__ == "__main__":
    main()
