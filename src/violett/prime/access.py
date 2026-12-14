"""Server-side session boundary. Test credentials never belong in a BrainRequest."""

import re
from collections.abc import Mapping
from pathlib import Path
from secrets import token_urlsafe
from typing import Protocol
from uuid import uuid4

from .types import UserContext


class Sessions(Protocol):
    def authenticate(self, credential: str) -> UserContext: ...


class TestSessions:
    """Process-local test host. Only setup code can issue a session."""

    __test__ = False

    def __init__(self, accounts: tuple[str, str]):
        self.accounts = frozenset(accounts)
        if len(accounts) != 2 or len(self.accounts) != 2:
            raise ValueError("Exactly two distinct accounts are required")
        if not all(re.fullmatch("[a-z0-9_-]{1,64}", name) for name in accounts):
            raise ValueError("Invalid account key")
        self._sessions: dict[str, UserContext] = {}

    def issue(self, uid: str) -> str:
        if uid not in self.accounts:
            raise PermissionError("Unknown account")
        token = token_urlsafe(32)
        self._sessions[token] = UserContext(uid, uuid4().hex)
        return token

    def revoke(self, credential: str) -> None:
        self._sessions.pop(credential, None)

    def authenticate(self, credential: str) -> UserContext:
        try:
            return self._sessions[credential]
        except (KeyError, TypeError):
            raise PermissionError("Invalid session") from None


def provision(base: Path, sessions: TestSessions) -> Mapping[str, Path]:
    """Create separate private data roots from trusted configuration only."""
    base = base.resolve()
    roots = {}
    for uid in sessions.accounts:
        root = base / uid
        for path in (root, root / "db", root / "vault", root / "vault" / "Prime"):
            path.mkdir(mode=0o700, parents=True, exist_ok=True)
            if path.is_symlink():
                raise ValueError("Symlink in account root")
        roots[uid] = root
    return roots
