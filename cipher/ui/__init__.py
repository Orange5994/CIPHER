"""The desktop window: listening orb, terminal, plain-English activity log.

Everything here is a VIEW of the voice loop. It adds no capability: commands
still go through `Controller.execute`, so the permission guard, the risk tiers
and the audit log are exactly where they were. The window supplies the confirm
and PIN prompts as dialogs instead of console input - the PIN is still typed,
never spoken.

Tkinter only, so there is no new dependency and nothing to install.
"""

from __future__ import annotations
