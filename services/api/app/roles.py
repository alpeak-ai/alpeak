"""Roles: what a user may do beyond their own coaching (DESIGN.md §14).

Every user is a member. An admin also runs the server: Admin (members, allowance, who can
join, the waiting list), the knowledge review, the debug and set-up views, preview test
members, and errors and costs in full. Nothing else about a person depends on their
role: what their coaching includes is their plan (app.coach.allowance), and every other
rule is the same for everyone.

* `is_admin(user_id)` is the one check. No stored row = member.
* `make_first_admin(repo, user_id)`: a server needs someone to run it. While it has no
  admin, the sign-in that names the person setting it up makes them one: the shared
  token (a server without account sign-in has that one user), the operator token, or the
  sign-in `OIDC_OWNER_SUBJECT` names. Once the server has an admin, roles change only in
  Admin (`set_role`).
* `set_role` never leaves the server without an admin, and an admin can't take their own
  role away (another admin can).
* `uses_server_garmin` / `set_server_garmin`: who uses the server's own Garmin login
  (GARMIN_UNOFFICIAL_ENABLED). It is one Garmin account, so one person at most; an admin
  picks them. On a server without sign-in its one user does (app.tenancy).
"""

from __future__ import annotations

import logging
import threading
import weakref

from app.data.repository import Repository
from app.models import Membership, Role, Tier, UserRole, utcnow

logger = logging.getLogger("ai-gym-coach.roles")


class RoleChangeError(ValueError):
    """A role change that would leave the server without an admin, or an admin removing
    their own role."""


def _repo(repo: Repository | None) -> Repository:
    if repo is not None:
        return repo
    from app.container import get_container

    return get_container().repo


def role_of(user_id: str, repo: Repository | None = None) -> Role:
    row = _repo(repo).get_role(user_id)
    return row.role if row is not None else Role.member


def is_admin(user_id: str, repo: Repository | None = None) -> bool:
    return role_of(user_id, repo) is Role.admin


def admins(repo: Repository | None = None) -> list[str]:
    return sorted(r.user_id for r in _repo(repo).list_roles() if r.role is Role.admin)


# Repositories known to have an admin already, so the first-admin check costs one query
# per process, not one per request. An admin can't be removed without another one left
# (`set_role`), so a repository never leaves it.
_HAS_ADMIN: weakref.WeakSet[Repository] = weakref.WeakSet()
_LOCK = threading.Lock()


def make_first_admin(repo: Repository, user_id: str) -> bool:
    """Make `user_id` an admin if the server has none yet. True when it did."""
    if repo in _HAS_ADMIN:
        return False
    with _LOCK:
        if repo in _HAS_ADMIN:
            return False
        if admins(repo):
            _HAS_ADMIN.add(repo)
            return False
        repo.save_role(UserRole(user_id=user_id, role=Role.admin, updated_at=utcnow()))
        if repo.get_membership(user_id) is None:
            # Running the server, they aren't put on a trial of it (app.coach.allowance).
            repo.save_membership(Membership(user_id=user_id, tier=Tier.included))
        _HAS_ADMIN.add(repo)
    logger.info("first admin set")
    return True


def set_role(repo: Repository, user_id: str, role: Role, *, by: str) -> UserRole:
    """Change `user_id`'s role (an admin, `by`, in Admin)."""
    if role is not Role.admin and is_admin(user_id, repo):
        if user_id == by:
            raise RoleChangeError("you can't remove your own admin role")
        if admins(repo) == [user_id]:
            raise RoleChangeError("the server needs at least one admin")
    old = repo.get_role(user_id)
    row = repo.save_role(UserRole(user_id=user_id, role=role, updated_at=utcnow(),
                                  server_garmin=old.server_garmin if old else False))
    if role is Role.admin:
        _HAS_ADMIN.add(repo)
    return row


def uses_server_garmin(user_id: str, repo: Repository | None = None) -> bool:
    row = _repo(repo).get_role(user_id)
    return row is not None and row.server_garmin


def set_server_garmin(repo: Repository, user_id: str, on: bool) -> None:
    """Give `user_id` the server's Garmin login (taken from whoever had it: it is one
    Garmin account), or take it away."""
    now = utcnow()
    if on:
        for row in repo.list_roles():
            if row.server_garmin and row.user_id != user_id:
                repo.save_role(row.model_copy(update={"server_garmin": False, "updated_at": now}))
    row = repo.get_role(user_id) or UserRole(user_id=user_id)
    repo.save_role(row.model_copy(update={"server_garmin": on, "updated_at": now}))
