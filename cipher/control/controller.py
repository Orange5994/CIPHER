"""Controller - the bridge from a command string to a guarded, audited action.

    text -> regex router -> (planner) -> (intent brain) -> (chat) -> guard -> run

Every path that can change anything ends in _authorize: the scope gate, then
the permission guard. Recovered 2026-10-07; only the header was rewritten.
"""

from __future__ import annotations

from dataclasses import dataclass

from ..config import Config
from ..security.audit_log import AuditLog
from ..security.identity import Identity
from ..security.permissions import ConfirmFn, FactorFn, PermissionGuard
from . import router


@dataclass
class Result:
    handled: bool       # did a rule match?
    authorized: bool    # did the guard allow it?
    message: str        # what to tell the user
    # "action" (something may have run), "chat" (words only) or "none".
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
        # Rules first: they are exact, instant, and already trusted. The learned
        # brain is the fallback for phrasings no rule anticipated - and it can
        # only propose one of the same Tasks, which the guard then authorizes.
        # The web gateway lets a search carry only words the owner said, so it
        # has to see each command - and only commands reach this method.
        from . import web
        web.note_owner(text)
        task = router.parse(text)

        # Nothing matched a rule. The PLANNER goes next, ahead of the intent
        # brain: the brain is confidently wrong on anything conversational
        # ("help me understand your folder structure" -> make_folder at 1.00,
        # which created a real folder on 2026-09-17), whereas the planner can
        # ask what was meant. The brain stays as the offline fallback for when
        # the model server isn't available.
        # ponytail: small talk now waits for a whole planner reply instead of
        # streaming sentence by sentence, so time-to-first-audio goes back up
        # (~1.9s -> ~3s). Stream the "say" field if that starts to grate.
        if task is None and getattr(self.config, "use_agent", True):
            from .. import agent
            spoken = agent.run(
                text, self.config,
                lambda a: self._authorize(a, confirm_fn, factor_fn))
            if spoken == agent.TO_CHAT:
                # The planner decided this is a question, not a task: stream
                # the answer from chat (it cannot act).
                spoken = self._chat(text, chat_fn)
                if spoken is not None:
                    return Result(True, True, spoken, kind="chat")
            elif spoken:
                # kind="action": tools may well have run. Authorization was
                # decided per call inside the guard, never by this label.
                self._remember(text, spoken)
                return Result(True, True, spoken, kind="action")

        if task is None and self.config.use_brain_router:
            from . import brain_router
            task = brain_router.parse(text)
        if task is None:
            # Neither router claimed it. Before giving up, let the conversational
            # model answer - this is where "hi", "how are you", "what do you
            # think about X" land. It CANNOT act: chat.reply returns a string,
            # never a Task, so nothing below this line can execute.
            spoken = self._chat(text, chat_fn)
            if spoken is not None:
                return Result(True, True, spoken, kind="chat")
            return Result(False, False,
                          f"I don't know how to do that yet: {text!r}", kind="none")

        try:
            ok = self._authorize(task.action, confirm_fn, factor_fn)
        except Exception as e:  # e.g. HIGH action but no PIN enrolled
            return Result(True, False, str(e))
        if not ok:
            return Result(True, False, f"Blocked: {task.action.detail}.")
        message = task.run()
        self._remember(text, message)
        return Result(True, True, message)

    def _remember(self, text: str, outcome: str) -> None:
        """Put a completed action into the conversation history.

        Why here and not in agent.run: MOST commands never reach the planner -
        the regex router claims them first. Recording only the planner's turns
        would leave "open notepad" (a rule hit) invisible, so the follow-up
        "now write hello in it" would still have no antecedent. This is the one
        place every successful path passes through.

        What goes in is only what the owner was TOLD - never a tool result,
        never retrieved document text. Truncated because a 12-item directory
        listing would otherwise fill the whole six-turn window and be re-sent
        as prompt on every later turn.

        Failures are deliberately not recorded: the window is small, and a
        refused action is not context for the next one. Never raises - losing
        a history entry must not fail a command that already ran.
        """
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
        """Scope gate, then the guard. The only way anything gets to run.

        The scope check happens FIRST and without prompting, so an
        out-of-scope target is refused before the owner is asked anything.
        Shared with the planner so it cannot take a different route.
        """
        if action.target:
            from ..pentest.scope import is_authorized
            ok, reason = is_authorized(action.target)
            if not ok:
                self.audit.record(action.actor, action.name, action.detail,
                                  "denied_out_of_scope")
                # Raised, not returned False, so the caller's existing
                # handler reports WHY rather than a bare "Blocked".
                raise PermissionError(f"Refused (out of scope): {reason}")
        return self.guard.authorize(action, confirm_fn, factor_fn)

    def _chat(self, text: str, chat_fn=None) -> str | None:
        """Conversational fallback. Returns what to say, or None if unavailable.

        Routed through the guard purely so the turn lands in the audit log like
        everything else. It is Risk.LOW because it genuinely has no side effect
        - the model produces text and the text goes to the screen and the
        speaker. Nothing is executed, so there is nothing to authorize.

        `chat_fn` lets a caller own the generation: the voice loop passes one
        that STREAMS the reply into the speech synthesiser sentence by
        sentence, and returns what it actually said. Routing and auditing stay
        here either way, so there is still exactly one place that decides
        whether something is a command or conversation.
        """
        if not getattr(self.config, "use_chat_llm", True):
            return None
        try:
            if chat_fn is not None:
                out = chat_fn(text)
            else:
                from .. import chat
                out = chat.reply(text, self.config)
        except Exception:
            # A broken chat layer must never take the command path down with it.
            return None
        if not out:
            return None
        from ..security.permissions import Action, Risk
        self.guard.authorize(
            Action(name="chat", detail=f"conversation turn: {text[:80]!r}",
                   risk=Risk.LOW),
            lambda _p: True, lambda _p: True)
        return out
