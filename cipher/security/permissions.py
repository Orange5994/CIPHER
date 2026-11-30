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
    name: str
    detail: str
    risk: Risk = Risk.HIGH
    actor: str = "user"
    target: str | None = None


ConfirmFn = Callable[[str], bool]
FactorFn = Callable[[str], bool]


class PermissionError_(Exception):
    pass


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
        _HANDS_FREE = {"chat", "ask_library", "list_dir", "disk_usage"}
        everything = (getattr(self.config, "confirm_all_actions", False)
                      and action.name not in _HANDS_FREE)

        if action.risk == Risk.LOW and not everything:
            self.audit.record(action.actor, action.name, action.detail, "allowed")
            return True

        if (not everything and action.risk == Risk.MEDIUM
                and action.name in self.config.trusted_actions):
            self.audit.record(action.actor, action.name, action.detail, "authorized_trusted")
            return True

        if not confirm_fn(f"Confirm: {action.detail}"):
            self.audit.record(action.actor, action.name, action.detail, "denied_no_confirm")
            return False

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
