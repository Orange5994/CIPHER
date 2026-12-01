"""Daily rotation of the audit log, without touching the real one.

Run:  ./.venv/Scripts/python.exe tests/test_audit_rotation.py

Rotation is the one change that could quietly destroy the log's whole purpose:
if each day started a fresh chain, deleting yesterday would leave no trace. So
what is checked here is not "a file appeared" but that the chain still spans the
files, and that editing any day still breaks verification.

CIPHER_HOME is pointed at a temp dir BEFORE cipher.config is imported, so the
owner's real data/ is never opened.
"""

from __future__ import annotations

import os
import sys
import tempfile
from datetime import date, timedelta
from pathlib import Path

TMP = Path(tempfile.mkdtemp(prefix="cipher-audit-"))
os.environ["CIPHER_HOME"] = str(TMP)
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from cipher.security.audit_log import AuditLog, _hash_entry  # noqa: E402

ok = bad = 0


def check(label: str, cond: bool) -> None:
    global ok, bad
    if cond:
        ok += 1
        print(f"  ok   {label}")
    else:
        bad += 1
        print(f"  FAIL {label}")


print("\ndaily rotation")
log = AuditLog()
today = date.today()
log.record("user", "open_app", "chrome", "allowed")
log.record("user", "get_time", "clock", "allowed")
check("today's entries land in audit-<today>.jsonl",
      log.path_for(today).exists() and len(log.entries()) == 2)
check("filename carries the local date",
      log.path_for(today).name == f"audit-{today.isoformat()}.jsonl")

# Yesterday/tomorrow: write into a different day's file the way a midnight
# rollover would, by asking for that day's path directly.
print("\nthe day changes")
tomorrow = today + timedelta(days=1)
log2 = AuditLog()
log2.path_for = lambda day=None, _t=tomorrow, _o=log2: (  # pretend it is tomorrow
    _o.dir / f"audit-{(day or _t).isoformat()}.jsonl")
e3 = log2.record("user", "screenshot", "next day", "allowed")
check("a new day writes a NEW file",
      (TMP / "audit" / f"audit-{tomorrow.isoformat()}.jsonl").exists())
check("seq keeps counting across the day boundary", e3["seq"] == 3)

print("\nthe chain spans the files")
fresh = AuditLog()
entries = fresh.entries()
check("all days read back in order, oldest first",
      [e["seq"] for e in entries] == [1, 2, 3])
check("day 2 links to day 1's last hash",
      entries[2]["prev_hash"] == entries[1]["hash"])
good, msg = fresh.verify()
check(f"verify walks every file: {msg}", good)

print("\ntampering is still caught")
victim = TMP / "audit" / f"audit-{today.isoformat()}.jsonl"
lines = victim.read_text(encoding="utf-8").splitlines()
import json
first = json.loads(lines[0])
first["detail"] = "firefox"                 # edit a past entry, keep its hash
lines[0] = json.dumps(first, ensure_ascii=False)
victim.write_text("\n".join(lines) + "\n", encoding="utf-8")
good, msg = AuditLog().verify()
check(f"edited entry detected: {msg}", not good and "tampered" in msg)

# Repair that file, then delete a whole day - the next day must not verify.
first["detail"] = "chrome"
lines[0] = json.dumps(first, ensure_ascii=False)
victim.write_text("\n".join(lines) + "\n", encoding="utf-8")
check("repairing it verifies again", AuditLog().verify()[0])
victim.unlink()
good, msg = AuditLog().verify()
check(f"a DELETED day breaks the next one: {msg}", not good and "broken link" in msg)

print("\nthe pre-rotation file is still the start of the chain")
TMP2 = Path(tempfile.mkdtemp(prefix="cipher-audit2-"))
legacy = TMP2 / "audit.log.jsonl"
seed = {"seq": 1, "ts": "2026-09-05T00:00:00+00:00", "actor": "user",
        "action": "setup", "detail": "old entry", "decision": "authorized",
        "prev_hash": "0" * 64}
seed["hash"] = _hash_entry(seed)
legacy.write_text(json.dumps(seed) + "\n", encoding="utf-8")
old = AuditLog(legacy=legacy, directory=TMP2 / "audit")
e = old.record("user", "chat", "after rotation", "allowed")
check("new entries continue from the legacy file's hash",
      e["prev_hash"] == seed["hash"] and e["seq"] == 2)
good, msg = old.verify()
check(f"legacy + rotated verify as one chain: {msg}", good)

print(f"\n  {ok}/{ok + bad} correct, {bad} wrong\n")
sys.exit(1 if bad else 0)
