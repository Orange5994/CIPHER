from __future__ import annotations

import time
from dataclasses import dataclass, field


@dataclass
class Turn:
    role: str
    content: str


@dataclass
class Session:

    max_turns: int = 6
    timeout: float = 300.0
    _turns: list[Turn] = field(default_factory=list)
    _last: float = 0.0

    def _expired(self) -> bool:
        return bool(self._turns) and (time.time() - self._last) > self.timeout

    def history(self) -> list[dict[str, str]]:
        if self._expired():
            self._turns.clear()
        return [{"role": t.role, "content": t.content} for t in self._turns]

    def add(self, role: str, content: str) -> None:
        if self._expired():
            self._turns.clear()
        self._turns.append(Turn(role, content))
        excess = len(self._turns) - self.max_turns * 2
        if excess > 0:
            del self._turns[:excess]
        self._last = time.time()

    def clear(self) -> None:
        self._turns.clear()

    def __len__(self) -> int:
        return len(self._turns)
