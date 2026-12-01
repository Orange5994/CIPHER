"""Quick, read-only statistics for a CSV or Excel file. Rebuilt 2026-10-07."""

from __future__ import annotations

from pathlib import Path


def analyze(path: str) -> str:
    import pandas as pd                          # lazy: heavy import

    p = Path(path).expanduser()
    if not p.is_file():
        from ..control import fs
        p = fs.resolve(path) or p
    if not p.is_file():
        return f"I couldn't find a dataset at {path!r}."
    ext = p.suffix.lower()
    if ext == ".csv":
        df = pd.read_csv(p)
    elif ext in (".xlsx", ".xls"):
        df = pd.read_excel(p)
    else:
        return f"I can analyze CSV or Excel files, not {ext or 'that'}."

    lines = [f"{p.name}: {len(df):,} rows x {df.shape[1]} columns."]
    missing = df.isna().sum()
    missing = missing[missing > 0]
    if len(missing):
        lines.append("Missing values: " + ", ".join(
            f"{c} {n:,} ({n / len(df):.0%})" for c, n in missing.items()))
    num = df.select_dtypes("number")
    for c in num.columns[:8]:
        s = num[c]
        lines.append(f"  {c}: mean {s.mean():.4g}, min {s.min():.4g}, "
                     f"max {s.max():.4g}, std {s.std():.4g}")
    for c in df.select_dtypes(exclude="number").columns[:5]:
        top = df[c].value_counts().head(3)
        lines.append(f"  {c}: {df[c].nunique():,} distinct; most common "
                     + ", ".join(f"{k!r} ({v:,})" for k, v in top.items()))
    if len(num.columns) >= 2:
        corr = num.corr().abs().unstack()
        corr = corr[corr < 1].sort_values(ascending=False)
        if len(corr):
            (a, b), r = corr.index[0], corr.iloc[0]
            lines.append(f"Strongest correlation: {a} ~ {b} (|r| = {r:.2f}).")
    return "\n".join(lines)
