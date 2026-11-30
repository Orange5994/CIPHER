from __future__ import annotations

from dataclasses import dataclass

from ..config import Config
from ..security.audit_log import AuditLog
from ..security.identity import Identity
from ..security.permissions import ConfirmFn, FactorFn, PermissionGuard
from . import router


@dataclass
class Result:
    handled: bool
    authorized: bool
    message: str
    kind: str = "action"


class Controller:
    def __init__(self, config: Config | None = None,
                 audit: AuditLog | None = None,
                 identity: Identity | None = None) -> None:
        self.config = config or Config.load()
        self.audit = audit or AuditLog()
        self.identity = identity or Identity()
        self.guard = PermissionGuard(self.config, self.audit, self.identity)

    def execute(self, text: str, confirm_fn: ConfirmFn, factor_fn: FactorFn,
                chat_fn=None) -> Result:
        from . import web
        web.note_owner(text)
        task = router.parse(text)

        if task is None and getattr(self.config, "use_agent", True):
            from .. import agent
            spoken = agent.run(
                text, self.config,
                lambda a: self._authorize(a, confirm_fn, factor_fn))
            if spoken == agent.TO_CHAT:
                spoken = self._chat(text, chat_fn)
                if spoken is not None:
                    return Result(True, True, spoken, kind="chat")
            elif spoken:
                self._remember(text, spoken)
                return Result(True, True, spoken, kind="action")

        if task is None and self.config.use_brain_router:
            from . import brain_router
            task = brain_router.parse(text)
        if task is None:
            spoken = self._chat(text, chat_fn)
            if spoken is not None:
                return Result(True, True, spoken, kind="chat")
            return Result(False, False,
                          f"I don't know how to do that yet: {text!r}", kind="none")

        try:
            ok = self._authorize(task.action, confirm_fn, factor_fn)
        except Exception as e:
            return Result(True, False, str(e))
        if not ok:
            return Result(True, False, f"Blocked: {task.action.detail}.")
        message = task.run()
        self._remember(text, message)
        return Result(True, True, message)

    def _remember(self, text: str, outcome: str) -> None:
        if not outcome:
            return
        try:
            from .. import chat
            s = chat.session(self.config)
            s.add("user", text)
            s.add("assistant", outcome[:200])
        except Exception:
            pass

    def _authorize(self, action, confirm_fn, factor_fn) -> bool:
        if action.target:
            from ..pentest.scope import is_authorized
            ok, reason = is_authorized(action.target)
            if not ok:
                self.audit.record(action.actor, action.name, action.detail,
                                  "denied_out_of_scope")
                raise PermissionError(f"Refused (out of scope): {reason}")
        return self.guard.authorize(action, confirm_fn, factor_fn)

    def _chat(self, text: str, chat_fn=None) -> str | None:
        if not getattr(self.config, "use_chat_llm", True):
            return None
        try:
            if chat_fn is not None:
                out = chat_fn(text)
            else:
                from .. import chat
                out = chat.reply(text, self.config)
        except Exception:
            return None
        if not out:
            return None
        from ..security.permissions import Action, Risk
        self.guard.authorize(
            Action(name="chat", detail=f"conversation turn: {text[:80]!r}",
                   risk=Risk.LOW),
            lambda _p: True, lambda _p: True)
        return out
