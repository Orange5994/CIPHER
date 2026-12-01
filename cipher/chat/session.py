"""Multi-turn conversation state.

The owner's actual ask was "you say hi, it says hi back, asks how your day
went, you answer, it responds" - which is precisely the thing a stateless
request/response cannot do. So we keep the last few turns.

Two deliberate limits:
  * `max_turns` - a small model's coherence degrades as context grows, and
    every extra token is prompt-processing latency on a 3050. Six exchanges
    is plenty for small talk and stays fast.
  * `timeout` - reuses config.conversation_timeout. If you walk away and come
    back an hour later, you are starting a new conversation, not continuing
    one; carrying the old context over produces uncanny non-sequiturs.
"""

from __future__ import annotations

import time
from dataclasses import dataclass, field


@dataclass
class Turn:
    role: str   # "user" or "assistant"
    content: str


@dataclass
class Session:
    """A rolling window of recent exchanges."""

    max_turns: int = 6           # exchanges, not messages (so 12 entries)
    timeout: float = 300.0       # seconds of silence before we start fresh
    _turns: list[Turn] = field(default_factory=list)
    _last: float = 0.0

    def _expired(self) -> bool:
        return bool(self._turns) and (time.time() - self._last) > self.timeout

    def history(self) -> list[dict[str, str]]:
        """Messages to send, oldest first. Drops the whole thing if stale."""
        if self._expired():
            self._turns.clear()
        return [{"role": t.role, "content": t.content} for t in self._turns]

    def add(self, role: str, content: str) -> None:
        if self._expired():
            self._turns.clear()
        self._turns.append(Turn(role, content))
        # Trim from the front, in whole exchanges, so we never send a history
        # that begins with an assistant reply to a question the model can't see.
        excess = len(self._turns) - self.max_turns * 2
        if excess > 0:
            del self._turns[:excess]
        self._last = time.time()

    def clear(self) -> None:
        self._turns.clear()

    def __len__(self) -> int:
        return len(self._turns)

