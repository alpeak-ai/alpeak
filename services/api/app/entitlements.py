"""What is free and what is part of a membership: one list, checked on the server.

A membership pays for training fitted to the person: Alpeak adapting their programme on
its own, the next programmes, the coach and what it learns about them, and sync with
Garmin and health apps (Thib, 2026-12-19). Without one, once the free trial is over, they
keep what is already theirs: the programme they have, logging, their own edits and their
account (disconnecting an app included).

Every API route carries one entitlement (`free(...)` or `member(...)` in its
dependencies, or its router's) and tests/test_entitlements.py fails a route without one,
so nothing is left ungated by omission. Scheduled work checks `has()` before it changes
anyone's plan. A refused call answers 402 with reason ``membership_needed``.

Who has the membership ones: anyone on a trial, paying (website or store), or Included.
A server that sells no memberships (self-hosted) gives everyone everything.
"""

from __future__ import annotations

from datetime import UTC, datetime
from enum import Enum

from fastapi import Depends, HTTPException

from app import i18n
from app.auth import get_user_id


class Plan(str, Enum):
    free = "free"
    member = "member"


class Entitlement(str, Enum):
    # --- free: what is already theirs -------------------------------------------------
    account = "account"  # sign-in, consent, settings, data export/delete, billing, feedback
    your_plan = "your_plan"  # seeing the programme, progress, profile, history, how-tos
    logging = "logging"  # logging workouts, marking them done or skipped
    your_edits = "your_edits"  # moving a workout, swapping an exercise, Undo: their call
    # --- membership: training fitted to them ------------------------------------------
    coach = "coach"  # chatting with the coach (and setting up a programme in it)
    adapting = "adapting"  # Alpeak changing the programme on its own or for their days
    new_programme = "new_programme"  # the next programme, or a new one from Reset plan
    learning = "learning"  # Alpeak learning from what they say and do
    sync = "sync"  # Garmin and health apps: workouts in, the programme out
    # --- not a member feature: server administration ------------------------------------
    admin = "admin"  # admins only (checked by role, never sold)


PLAN: dict[Entitlement, Plan] = {
    Entitlement.account: Plan.free,
    Entitlement.your_plan: Plan.free,
    Entitlement.logging: Plan.free,
    Entitlement.your_edits: Plan.free,
    Entitlement.admin: Plan.free,
    Entitlement.coach: Plan.member,
    Entitlement.adapting: Plan.member,
    Entitlement.new_programme: Plan.member,
    Entitlement.learning: Plan.member,
    Entitlement.sync: Plan.member,
}


def is_member(repo, user_id: str, settings, now: datetime | None = None) -> bool:
    """On a trial, paying, or Included; always True where no memberships are sold."""
    from app import billing
    from app.coach import allowance
    from app.models.membership import Tier

    if not billing.enabled(settings):
        return True
    now = now or datetime.now(UTC)
    m = allowance.membership_for(repo, user_id, settings, now)
    return allowance.paid_tier(repo, user_id, m, now) is not Tier.free


def has(repo, user_id: str, settings, ent: Entitlement, now: datetime | None = None) -> bool:
    """May `user_id` use `ent` now?"""
    return PLAN[ent] is Plan.free or is_member(repo, user_id, settings, now)


def granted(repo, user_id: str, settings) -> list[str]:
    """Every entitlement `user_id` has now (the app shows the rest as part of a membership)."""
    member = is_member(repo, user_id, settings)
    return [e.value for e in Entitlement if PLAN[e] is Plan.free or member]


def refusal(ent: Entitlement) -> HTTPException:
    return HTTPException(status_code=402, detail={
        "reason": "membership_needed",
        "entitlement": ent.value,
        "message": i18n._("This is part of a membership. Your plan and logging stay free."),
    })


def _check(ent: Entitlement):
    if PLAN[ent] is Plan.free:
        # Nothing to check, and no sign-in asked here: free routes include the public ones
        # (signing in, webhooks, the calendar link) that do their own auth or none.
        def open_route() -> None:
            return None

        open_route.__entitlement__ = ent  # type: ignore[attr-defined]  # read by the route audit
        return open_route

    def check(user_id: str = Depends(get_user_id)) -> None:
        from app.container import get_container

        c = get_container()
        if not is_member(c.repo, user_id, c.settings):
            raise refusal(ent)

    check.__entitlement__ = ent  # type: ignore[attr-defined]  # read by the route audit
    return check


def free(ent: Entitlement):
    """A route's tag: `ent` is free (asserted, so a member feature can't be tagged free)."""
    assert PLAN[ent] is Plan.free, f"{ent.value} is a membership feature"
    return Depends(_check(ent))


def member(ent: Entitlement):
    """A route's tag: `ent` needs a membership; refused with 402 without one."""
    assert PLAN[ent] is Plan.member, f"{ent.value} is free"
    return Depends(_check(ent))


def route_entitlements(route) -> list[Entitlement]:
    """The entitlements tagged on an APIRoute (its own dependencies and its router's)."""
    found: list[Entitlement] = []

    def walk(dep) -> None:
        ent = getattr(dep.call, "__entitlement__", None)
        if ent is not None:
            found.append(ent)
        for sub in dep.dependencies:
            walk(sub)

    walk(route.dependant)
    return found
