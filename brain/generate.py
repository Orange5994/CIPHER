"""Generate text from a trained checkpoint.

Usage:
  python brain/generate.py --prompt "CIPHER is" --tokens 400
"""

from __future__ import annotations

import argparse
from pathlib import Path

import torch

from model import GPT, GPTConfig
from tokenizer import CharTokenizer

OUT = Path(__file__).parent / "out"


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", default=str(OUT),
                    help="checkpoint directory (default: brain/out)")
    ap.add_argument("--prompt", default="\n")
    ap.add_argument("--tokens", type=int, default=400)
    ap.add_argument("--temperature", type=float, default=0.8)
    ap.add_argument("--top_k", type=int, default=40)
    args = ap.parse_args()

    device = "cuda" if torch.cuda.is_available() else "cpu"
    tok = CharTokenizer.load(OUT / "tokenizer.json")
    ckpt = torch.load(OUT / "ckpt.pt", map_location=device)
    cfg = GPTConfig(**ckpt["cfg"])
    model = GPT(cfg).to(device)
    model.load_state_dict(ckpt["model"])

    start = tok.encode(args.prompt) or [0]
    idx = torch.tensor([start], dtype=torch.long, device=device)
    out = model.generate(idx, max_new_tokens=args.tokens,
                         temperature=args.temperature, top_k=args.top_k)
    print(tok.decode(out[0].tolist()))


if __name__ == "__main__":
    main()
