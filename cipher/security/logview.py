"""Read-only views of the audit log: filter, summarize, and an HTML report.

Never writes to the chain. Rebuilt 2026-10-07.
"""

from __future__ import annotations

import html
from collections import Counter


def filter_entries(entries: list[dict], action: str | None = None,
                   decision: str | None = None, actor: str | None = None,
                   since: str | None = None, contains: str | None = None) -> list[dict]:
    out = []
    for e in entries:
        if action and e.get("action") != action:
            continue
        if decision and not e.get("decision", "").startswith(decision):
            continue
        if actor and e.get("actor") != actor:
            continue
        if since and e.get("ts", "") < since:   # ISO timestamps sort as strings
            continue
        if contains and contains.lower() not in e.get("detail", "").lower():
            continue
        out.append(e)
    return out


def summarize(entries: list[dict]) -> str:
    if not entries:
        return "No entries."
    by_decision = Counter(e.get("decision", "?") for e in entries)
    by_action = Counter(e.get("action", "?") for e in entries)
    denied = [e for e in entries if e.get("decision", "").startswith("denied")]
    lines = [f"{len(entries)} entries, {entries[0].get('ts', '')[:10]} to "
             f"{entries[-1].get('ts', '')[:10]}", "", "By decision:"]
    lines += [f"  {n:5d}  {d}" for d, n in by_decision.most_common()]
    lines += ["", "Top actions:"]
    lines += [f"  {n:5d}  {a}" for a, n in by_action.most_common(10)]
    if denied:
        lines += ["", f"DENIED ({len(denied)}):"]
        lines += [f"  #{e.get('seq')} {e.get('ts', '')[:19]}  {e.get('action')}: "
                  f"{e.get('detail')} [{e.get('decision')}]" for e in denied[-15:]]
    return "\n".join(lines)


def _cls(decision: str) -> str:
    if decision.startswith("denied"):
        return "denied"
    return "trusted" if decision == "authorized_trusted" else "allowed"


def html_report(entries: list[dict], out_path: str, chain_ok: bool, chain_msg: str) -> str:
    """Write a standalone HTML report to `out_path`; returns the path."""
    from pathlib import Path
    p = Path(out_path)
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(_html(entries, chain_ok, chain_msg), encoding="utf-8")
    return str(p)


def _html(entries: list[dict], chain_ok: bool, chain_msg: str) -> str:
    rows = "\n".join(
        f'<tr class="{_cls(e.get("decision", ""))}"><td>{e.get("seq")}</td>'
        f'<td>{html.escape(e.get("ts", "")[:19])}</td><td>{html.escape(e.get("actor", ""))}</td>'
        f'<td>{html.escape(e.get("action", ""))}</td><td>{html.escape(e.get("detail", ""))}</td>'
        f'<td>{html.escape(e.get("decision", ""))}</td></tr>' for e in entries)
    badge = ("ok", "Chain intact") if chain_ok else ("bad", "CHAIN BROKEN")
    return f"""<!doctype html><html><head><meta charset="utf-8">
<title>CIPHER activity</title><style>
body{{font:14px system-ui;background:#0f1115;color:#e6e6e6;margin:24px}}
table{{border-collapse:collapse;width:100%}}td,th{{padding:4px 8px;border-bottom:1px solid #2a2d35;text-align:left}}
tr.denied td{{color:#ff7b72}}tr.allowed td:last-child{{color:#7ee787}}tr.trusted td:last-child{{color:#79c0ff}}
.badge{{display:inline-block;padding:4px 10px;border-radius:12px;margin-bottom:12px}}
.ok{{background:#1f6f3f}}.bad{{background:#8b1d1d}}</style></head><body>
<h1>CIPHER activity</h1><span class="badge {badge[0]}">{badge[1]}: {html.escape(chain_msg)}</span>
<pre>{html.escape(summarize(entries))}</pre>
<table><tr><th>#</th><th>time (UTC)</th><th>actor</th><th>action</th><th>detail</th><th>decision</th></tr>
{rows}</table></body></html>"""
