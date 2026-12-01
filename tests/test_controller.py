"""The controller end to end: scope gate, guard, and reversible delete.

Runs in a throwaway CIPHER_HOME with the planner/brain/chat off, so only the
regex router and the guard are exercised.
Run:  ./.venv/Scripts/python.exe tests/test_controller.py
"""

import os
import sys
import tempfile
from pathlib import Path

HOME = Path(tempfile.mkdtemp(prefix="cipher-ctl-"))
os.environ["CIPHER_HOME"] = str(HOME)
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from cipher.config import Config  # noqa: E402
from cipher.control.controller import Controller  # noqa: E402
from cipher.pentest import scope  # noqa: E402
from cipher.security.identity import Identity  # noqa: E402

fails = 0


def check(name, ok):
    global fails
    print(("  ok   " if ok else "  FAIL ") + name)
    fails += not ok


cfg = Config(use_agent=False, use_brain_router=False, use_chat_llm=False,
             confirm_all_actions=False)
ident = Identity()
ident.enroll_pin("4821")
ctl = Controller(cfg, identity=ident)
asked = []


def confirm(prompt):
    asked.append(prompt)
    return True


def pin(_prompt):
    return ident.verify_pin("4821")


# Out of scope: refused at the gate, the owner is never even asked.
r = ctl.execute("scan 8.8.8.8", confirm, pin)
check("out-of-scope scan refused", not r.authorized and "out of scope" in r.message)
check("...without prompting", not asked)
check("...and audited", ctl.audit.entries()[-1]["decision"] == "denied_out_of_scope")

# This machine: in scope, but HIGH - so confirm AND PIN.
r = ctl.execute("scan localhost", confirm, pin)
check("localhost scan runs after confirm + PIN", r.authorized and len(asked) == 1)
r = ctl.execute("scan localhost", confirm, lambda p: False)
check("wrong PIN blocks it", not r.authorized)

try:
    scope.add_scope("10.0.0.0/24", "")
    check("empty attestation rejected", False)
except ValueError:
    check("empty attestation rejected", True)
scope.add_scope("10.0.0.0/24", "I OWN THIS OR HAVE WRITTEN PERMISSION")
check("an added CIDR covers its hosts", scope.is_authorized("10.0.0.7")[0])
check("...and nothing outside it", not scope.is_authorized("10.0.1.7")[0])

# Delete is a MOVE into quarantine - reversible by design.
victim = HOME / "victim.txt"
victim.write_text("keep me")
r = ctl.execute(f"delete {victim}", confirm, pin)
moved = list((HOME / "quarantine").glob("*victim.txt"))
check("delete quarantines instead of erasing",
      r.authorized and not victim.exists() and moved and moved[0].read_text() == "keep me")

r = ctl.execute("how was your day", confirm, pin)
check("small talk with chat off is not an action", not r.handled and r.kind == "none")
check("audit chain still verifies", ctl.audit.verify()[0])

print("\nALL PASS" if not fails else f"\n{fails} FAILED")
sys.exit(1 if fails else 0)
