"""A GPT-style language model, built from scratch.

This is the transformer, implemented from the ground up so every piece is
visible and understandable — no pretrained weights, no model library. It is the
same architecture (decoder-only transformer) that powers modern LLMs, just
small enough to train on a single 6 GB GPU.

Read it top to bottom: config → attention → MLP → block → full model. The
comments explain *why* each piece exists, not just what it does.
"""

from __future__ import annotations

import math
from dataclasses import dataclass

import torch
import torch.nn as nn
from torch.nn import functional as F


@dataclass
class GPTConfig:
    vocab_size: int = 256      # number of distinct tokens (set from the tokenizer)
    block_size: int = 256      # context length: how many tokens the model sees at once
    n_layer: int = 6           # number of transformer blocks stacked
    n_head: int = 6            # attention heads per block
    n_embd: int = 384          # embedding width (must be divisible by n_head)
    dropout: float = 0.1
    bias: bool = True
    flash: bool = True         # use PyTorch's fused attention kernel when available


class CausalSelfAttention(nn.Module):
    """Multi-head self-attention with a causal mask.

    Each position produces a query, key, and value. A position's query is
    compared (dot product) against every earlier position's key to decide how
    much to attend to that position's value. The causal mask forbids looking at
    future tokens, which is what makes this a left-to-right language model.
    """

    def __init__(self, cfg: GPTConfig) -> None:
        super().__init__()
        assert cfg.n_embd % cfg.n_head == 0
        self.n_head = cfg.n_head
        self.n_embd = cfg.n_embd
        self.dropout = cfg.dropout
        self.flash = cfg.flash and hasattr(F, "scaled_dot_product_attention")
        # One linear layer produces Q, K, V together (3× width), then we split.
        self.qkv = nn.Linear(cfg.n_embd, 3 * cfg.n_embd, bias=cfg.bias)
        self.proj = nn.Linear(cfg.n_embd, cfg.n_embd, bias=cfg.bias)
        self.attn_drop = nn.Dropout(cfg.dropout)
        self.resid_drop = nn.Dropout(cfg.dropout)
        # Lower-triangular matrix used as the causal mask (1 = allowed).
        self.register_buffer(
            "mask",
            torch.tril(torch.ones(cfg.block_size, cfg.block_size))
            .view(1, 1, cfg.block_size, cfg.block_size),
        )

    def forward(self, x: torch.Tensor) -> torch.Tensor:
        B, T, C = x.shape                     # batch, time (tokens), channels (n_embd)
        q, k, v = self.qkv(x).split(self.n_embd, dim=2)
        # Reshape into separate heads: (B, n_head, T, head_dim)
        head_dim = C // self.n_head
        q = q.view(B, T, self.n_head, head_dim).transpose(1, 2)
        k = k.view(B, T, self.n_head, head_dim).transpose(1, 2)
        v = v.view(B, T, self.n_head, head_dim).transpose(1, 2)

        if self.flash:
            # Mathematically identical to the explicit block below, but fused
            # into one kernel: far less memory traffic, which is what makes a
            # long run on a 6 GB GPU practical. The explicit version is kept
            # underneath because it is the one you can actually read.
            y = F.scaled_dot_product_attention(
                q, k, v, dropout_p=self.dropout if self.training else 0.0,
                is_causal=True)
        else:
            # Attention scores: how much each token attends to each other token.
            # Scale by 1/sqrt(head_dim) to keep the softmax well-conditioned.
            att = (q @ k.transpose(-2, -1)) * (1.0 / math.sqrt(head_dim))
            # Block attention to future positions.
            att = att.masked_fill(self.mask[:, :, :T, :T] == 0, float("-inf"))
            att = F.softmax(att, dim=-1)
            att = self.attn_drop(att)
            y = att @ v                       # weighted sum of values
        # Re-merge the heads and project back to n_embd.
        y = y.transpose(1, 2).contiguous().view(B, T, C)
        return self.resid_drop(self.proj(y))


class MLP(nn.Module):
    """Position-wise feed-forward network — the model's 'thinking' between
    attention steps. Expands to 4× width, applies a nonlinearity, projects back."""

    def __init__(self, cfg: GPTConfig) -> None:
        super().__init__()
        self.fc = nn.Linear(cfg.n_embd, 4 * cfg.n_embd, bias=cfg.bias)
        self.proj = nn.Linear(4 * cfg.n_embd, cfg.n_embd, bias=cfg.bias)
        self.drop = nn.Dropout(cfg.dropout)

    def forward(self, x: torch.Tensor) -> torch.Tensor:
        return self.drop(self.proj(F.gelu(self.fc(x))))


class Block(nn.Module):
    """One transformer block: attention then MLP, each with a residual
    connection and pre-layer-norm (the modern, stable arrangement)."""

    def __init__(self, cfg: GPTConfig) -> None:
        super().__init__()
        self.ln1 = nn.LayerNorm(cfg.n_embd)
        self.attn = CausalSelfAttention(cfg)
        self.ln2 = nn.LayerNorm(cfg.n_embd)
        self.mlp = MLP(cfg)

    def forward(self, x: torch.Tensor) -> torch.Tensor:
        x = x + self.attn(self.ln1(x))   # residual around attention
        x = x + self.mlp(self.ln2(x))    # residual around MLP
        return x


class GPT(nn.Module):
    def __init__(self, cfg: GPTConfig) -> None:
        super().__init__()
        self.cfg = cfg
        self.tok_emb = nn.Embedding(cfg.vocab_size, cfg.n_embd)   # token identity
        self.pos_emb = nn.Embedding(cfg.block_size, cfg.n_embd)   # token position
        self.drop = nn.Dropout(cfg.dropout)
        self.blocks = nn.ModuleList([Block(cfg) for _ in range(cfg.n_layer)])
        self.ln_f = nn.LayerNorm(cfg.n_embd)
        self.head = nn.Linear(cfg.n_embd, cfg.vocab_size, bias=False)
        # Weight tying: the input embedding and output projection share weights.
        self.head.weight = self.tok_emb.weight
        self.apply(self._init_weights)

    def _init_weights(self, module) -> None:
        if isinstance(module, nn.Linear):
            nn.init.normal_(module.weight, mean=0.0, std=0.02)
            if module.bias is not None:
                nn.init.zeros_(module.bias)
        elif isinstance(module, nn.Embedding):
            nn.init.normal_(module.weight, mean=0.0, std=0.02)

    def num_params(self) -> int:
        return sum(p.numel() for p in self.parameters())

    def forward(self, idx: torch.Tensor, targets: torch.Tensor | None = None):
        B, T = idx.shape
        assert T <= self.cfg.block_size, "sequence longer than the context window"
        pos = torch.arange(T, device=idx.device)
        x = self.drop(self.tok_emb(idx) + self.pos_emb(pos))
        for block in self.blocks:
            x = block(x)
        x = self.ln_f(x)
        logits = self.head(x)                # (B, T, vocab_size)

        loss = None
        if targets is not None:
            # Predict the next token at every position; compare to the true next token.
            loss = F.cross_entropy(logits.view(-1, logits.size(-1)),
                                   targets.view(-1), ignore_index=-1)
        return logits, loss

    @torch.no_grad()
    def generate(self, idx: torch.Tensor, max_new_tokens: int,
                 temperature: float = 1.0, top_k: int | None = None) -> torch.Tensor:
        """Autoregressively extend `idx` by sampling one token at a time."""
        self.eval()
        for _ in range(max_new_tokens):
            # Crop context to the last block_size tokens.
            idx_cond = idx[:, -self.cfg.block_size:]
            logits, _ = self(idx_cond)
            logits = logits[:, -1, :] / max(temperature, 1e-6)   # last position
            if top_k is not None:
                v, _ = torch.topk(logits, min(top_k, logits.size(-1)))
                logits[logits < v[:, [-1]]] = float("-inf")
            probs = F.softmax(logits, dim=-1)
            next_id = torch.multinomial(probs, num_samples=1)
            idx = torch.cat((idx, next_id), dim=1)
        return idx
