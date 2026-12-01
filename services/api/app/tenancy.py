"""Who the current work is for (DESIGN.md §14 tenancy path).

Every row is keyed by `user_id`; this module carries that id through code that has no
request in hand, and keeps per-user keys (conversations) from colliding.

- `acting_as(user_id)` sets the user for the work inside it: the auth dependency sets it
  for each request and the scheduler sets it per user, so the LLM gateway meters every
  call to the right person without every call site passing the id.
- `conversation_key(user_id, conversation_id)` is the storage key of a conversation.
  Messages and summaries are keyed by conversation, so two users' "main" conversations
  must not share a key. The server owner keeps the bare id, so existing data stays put.
- `is_owner(user_id)` names the account that owns the server: the one the server-wide
  Garmin login belongs to, and the admin of the knowledge review and debug routes.
"""

from __future__ import annotations

from collections.abc import Iterator
from contextlib import contextmanager
from contextvars import ContextVar

from app.models.common import SINGLE_USER_ID

# The server owner (self-hosted v1: the one APP_TOKEN user).
OWNER_USER_ID = SINGLE_USER_ID

_current_user: ContextVar[str | None] = ContextVar("current_user", default=None)


def current_user_id() -> str:
    """The user the current work is for; the owner when nothing set one (CLI tools,
    tests, the self-hosted single-user path)."""
    return _current_user.get() or OWNER_USER_ID


def has_current_user() -> bool:
    """Did a request, the scheduler or `acting_as` set the user for this work?"""
    return _current_user.get() is not None


def set_current_user(user_id: str) -> None:
    """Set the user for the rest of the current context (one request)."""
    _current_user.set(user_id)


@contextmanager
def acting_as(user_id: str) -> Iterator[None]:
    """Run the block on behalf of `user_id` (restored afterwards)."""
    token = _current_user.set(user_id)
    try:
        yield
    finally:
        _current_user.reset(token)


def is_owner(user_id: str) -> bool:
    return user_id == OWNER_USER_ID


def runs_own_server(user_id: str) -> bool:
    """Is `user_id` the one user of a server without account sign-in (token or local
    mode), running it for themselves? Nobody else holds their data or shares the server,
    so the rules that protect members (consent, being let in, the adults-only hold, rate
    limits, the away clock) have no one to protect. Everyone signed in, and every preview
    test member, meets them all, whatever their role or plan."""
    if user_id != SINGLE_USER_ID:
        return False
    from app.auth import auth_mode
    from app.config import get_settings

    return auth_mode(get_settings()) != "oidc"


SEPARATOR = ":"


def conversation_key(user_id: str, conversation_id: str) -> str:
    """Storage key of `conversation_id` for `user_id`. Idempotent: a key already scoped
    to this user is returned as is."""
    if is_owner(user_id):
        return conversation_id
    prefix = f"{user_id}{SEPARATOR}"
    if conversation_id.startswith(prefix):
        return conversation_id
    return prefix + conversation_id


def conversation_belongs_to(user_id: str, key: str) -> bool:
    """Is storage key `key` one of `user_id`'s conversations?"""
    if is_owner(user_id):
        return SEPARATOR not in key
    return key.startswith(f"{user_id}{SEPARATOR}")


def public_conversation_id(user_id: str, key: str) -> str:
    """The id a client sees for a storage key (the inverse of `conversation_key`)."""
    prefix = f"{user_id}{SEPARATOR}"
    return key.removeprefix(prefix)
