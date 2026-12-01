"""The permission guard - the single gate every CIPHER action passes through.

Rules (matching the design doc):
  * LOW     - harmless (read a file, answer a question)  -> allowed, logged.
  * MEDIUM  - noticeable side effect (move files, open an app, send output)
              -> requires a spoken/typed confirmation, logged.
  * HIGH    - destructive/irreversible or a security-testing action
              (delete, format, uninstall, change system settings, run a scan)
              -> requires confirmation AND the second factor, logged.

The guard is deliberately paranoid: the default for an unknown action is HIGH,
so anything we forgot to classify errs on the side of asking.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import IntEnum
from typing import Callable

from ..config import Config
from .audit_log import AuditLog
from .identity import Identity


class Risk(IntEnum):
    LOW = 0
    MEDIUM = 1
    HIGH = 2


@dataclass
class Action:
    name: str            # short verb, e.g. "delete_files"
    detail: str          # human-readable description of exactly what will happen
    risk: Risk = Risk.HIGH   # unknown/unspecified defaults to HIGH on purpose
    actor: str = "user"  # who requested it (user, book:<name>, research, ...)
    target: str | None = None  # for scope-gated actions (security testing)


# Callback types: the caller supplies how to actually ask the human.
#   confirm_fn(prompt)  -> bool   (did the owner say yes?)
#   factor_fn(prompt)   -> bool   (did the second factor check out?)
ConfirmFn = Callable[[str], bool]
FactorFn = Callable[[str], bool]


class PermissionError_(Exception):
    """Raised when an action is not authorized."""


class PermissionGuard:
    def __init__(self, config: Config, audit: AuditLog, identity: Identity) -> None:
        self.config = config
        self.audit = audit
        self.identity = identity

    def _needs_second_factor(self, risk: Risk) -> bool:
        if risk == Risk.HIGH and self.config.require_second_factor_for_high:
            return True
        if risk == Risk.MEDIUM and self.config.require_second_factor_for_medium:
            return True
        return False

    def authorize(
        self,
        action: Action,
        confirm_fn: ConfirmFn,
        factor_fn: FactorFn,
    ) -> bool:
        """Run `action` through the gate. Returns True if authorized.

        Always writes exactly one audit entry describing the outcome.
        """
        # confirm_all_actions: the owner asked to see every action before it
        # runs, so both hands-free shortcuts below are skipped. A few actions
        # are exempt because confirming each one would make the thing
        # unusable, and all of them share ONE property: they produce text and
        # touch nothing. No file is written, no app is launched, no network is
        # used. There is literally nothing to authorize. They are all still
        # audited below via the LOW path.
        #   chat        - every spoken reply
        #   ask_library - every book lookup
        #   list_dir / disk_usage - added 2026-09-27 from the audit log, which
        #     showed list_dir prompting on the same footing as ask_library.
        #     Reading a folder name or a free-space figure changes nothing.
        # DELIBERATELY NOT HERE: read_file. It is also read-only, but it can
        # surface the contents of a private file and speak them aloud, which
        # is a disclosure listing a directory is not. Anything that WRITES,
        # launches, types or reaches the network must never go in this set -
        # adding a name here removes the only prompt standing in front of it.
        _HANDS_FREE = {"chat", "ask_library", "list_dir", "disk_usage"}
        everything = (getattr(self.config, "confirm_all_actions", False)
                      and action.name not in _HANDS_FREE)

        # LOW: allowed outright.
        if action.risk == Risk.LOW and not everything:
            self.audit.record(action.actor, action.name, action.detail, "allowed")
            return True

        # Trusted MEDIUM actions skip the confirmation prompt (hands-free).
        # This never applies to HIGH actions - those always need the PIN below.
        if (not everything and action.risk == Risk.MEDIUM
                and action.name in self.config.trusted_actions):
            self.audit.record(action.actor, action.name, action.detail, "authorized_trusted")
            return True

        # MEDIUM / HIGH: confirmation required.
        if not confirm_fn(f"Confirm: {action.detail}"):
            self.audit.record(action.actor, action.name, action.detail, "denied_no_confirm")
            return False

        # HIGH (and optionally MEDIUM): second factor required.
        if self._needs_second_factor(action.risk):
            if not self.identity.is_enrolled():
                self.audit.record(action.actor, action.name, action.detail,
                                  "denied_no_second_factor_enrolled")
                raise PermissionError_(
                    "This action needs your second factor, but no PIN is enrolled. "
                    "Run:  python -m cipher enroll"
                )
            if not factor_fn("Second factor required - verify to proceed"):
                self.audit.record(action.actor, action.name, action.detail,
                                  "denied_bad_second_factor")
                return False

        self.audit.record(action.actor, action.name, action.detail, "authorized")
        return True
