"""The security layer end to end, in a throwaway CIPHER_HOME.

Run:  ./.venv/Scripts/python.exe tests/test_security.py
"""

import os
import sys
import tempfile
from pathlib import Path

HOME = tempfile.mkdtemp(prefix="cipher-sec-")
os.environ["CIPHER_HOME"] = HOME          # before ANY cipher import
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from cipher.config import Config  # noqa: E402
from cipher.security import vault  # noqa: E402
from cipher.security.audit_log import AuditLog  # noqa: E402
from cipher.security.identity import Identity  # noqa: E402
from cipher.security.permissions import (Action, PermissionError_,  # noqa: E402
                                         PermissionGuard, Risk)

fails = 0


def check(name, ok):
    global fails
    print(("  ok   " if ok else "  FAIL ") + name)
    fails += not ok


# --- identity ---------------------------------------------------------------
ident = Identity()
check("not enrolled at first", not ident.is_enrolled())
ident.enroll_pin("4821")
check("right PIN verifies", ident.verify_pin("4821"))
check("wrong PIN rejected", not ident.verify_pin("4822"))
check("PIN not stored in plaintext", "4821" not in (Path(HOME) / "identity.json").read_text())

# --- guard ------------------------------------------------------------------
cfg = Config(confirm_all_actions=False)
audit = AuditLog()
guard = PermissionGuard(cfg, audit, ident)
yes, no = (lambda p: True), (lambda p: False)
check("LOW runs without asking", guard.authorize(Action("get_time", "t", Risk.LOW), no, no))
check("MEDIUM needs a yes", not guard.authorize(Action("make_folder", "f", Risk.MEDIUM), no, no))
check("trusted MEDIUM is hands-free", guard.authorize(Action("open_app", "a", Risk.MEDIUM), no, no))
check("HIGH needs the PIN too", not guard.authorize(Action("quarantine", "q", Risk.HIGH), yes, no))
check("HIGH with yes + PIN runs", guard.authorize(Action("quarantine", "q", Risk.HIGH), yes, yes))
check("unknown action defaults to HIGH", Action("x", "y").risk is Risk.HIGH)
cfg.confirm_all_actions = True
asked = []
guard.authorize(Action("open_app", "a", Risk.MEDIUM), lambda p: asked.append(p) or True, yes)
check("confirm_all_actions overrides trust", len(asked) == 1)
guard.authorize(Action("chat", "c", Risk.LOW), lambda p: asked.append(p) or True, yes)
check("chat is never confirmed", len(asked) == 1)
g2 = PermissionGuard(cfg, audit, Identity(Path(HOME) / "nobody.json"))
try:
    g2.authorize(Action("quarantine", "q", Risk.HIGH), yes, yes)
    check("HIGH without an enrolled PIN refuses", False)
except PermissionError_:
    check("HIGH without an enrolled PIN refuses", True)

# --- audit chain ------------------------------------------------------------
ok, _ = audit.verify()
check("audit chain verifies", ok)
seg = audit.segments()[-1]
seg.write_text(seg.read_text().replace('"q"', '"Q"', 1))
check("an edited entry breaks the chain", not audit.verify()[0])
seg.write_text(seg.read_text().replace('"Q"', '"q"', 1))

# --- vault ------------------------------------------------------------------
cfg.save()
vault.init("correct horse")
check("wrong passphrase fails verify", not vault.verify("wrong horse"))
n = vault.lock("correct horse")
check(f"lock sealed {n} items, plaintext gone",
      n >= 3 and not (Path(HOME) / "identity.json").exists())
check("vault.enc holds no plaintext salt/hash",
      b'"kdf"' not in (Path(HOME) / "vault.enc").read_bytes())
try:
    vault.unlock("wrong horse")
    check("wrong passphrase cannot unlock", False)
except ValueError:
    check("wrong passphrase cannot unlock", vault.is_locked())
vault.unlock("correct horse")
check("unlock restores the PIN", Identity().verify_pin("4821"))
check("audit chain survives lock/unlock", AuditLog().verify()[0])

bak = vault.backup("backup pass", str(Path(HOME) / "b.kbak"))
check("backup has the format header", Path(bak).read_bytes().startswith(b"KANU1\n"))
(Path(HOME) / "identity.json").unlink()
vault.restore("backup pass", bak)
check("restore brings back a deleted file", Identity().verify_pin("4821"))

print("\nALL PASS" if not fails else f"\n{fails} FAILED")
sys.exit(1 if fails else 0)
