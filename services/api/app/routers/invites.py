"""Inviting friends (app/billing/invites.py).

* GET /me/invite — signed in: their link, what inviting earned them this year, and, for
  someone a friend invited, how many training days are left until both months. 404 while
  inviting isn't on for them.
* GET /invites/{code} — public: who sent the link, for the friend's first screen (their
  first name, "" when unknown), and how many days are free for a newcomer. 404 for a link that isn't one.
"""

from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel

from app import clock
from app.auth import get_user_id
from app.billing import invites
from app.coach import allowance
from app.container import get_container
from app.entitlements import Entitlement as E
from app.entitlements import free

router = APIRouter(dependencies=[free(E.account)])


class InviteOut(BaseModel):
    link: str
    earned: int  # free months for inviting, in the last 365 days
    limit: int
    # Someone a friend invited: training days left until both get their month.
    days_left: int | None = None


class InvitedByOut(BaseModel):
    name: str
    free_days: int


@router.get("/me/invite", response_model=InviteOut)
def my_invite(user_id: str = Depends(get_user_id)) -> InviteOut:
    c = get_container()
    if not invites.offered(c.repo, c.settings, user_id):
        raise HTTPException(status_code=404)
    now = clock.now()
    mine = invites.for_user(c.repo, user_id)
    came = c.repo.get_came_from(user_id)
    joined_by = invites.sender(c.repo, c.settings, came.ref) if came else None
    return InviteOut(
        link=invites.link(c.settings, mine), earned=invites.earned_this_year(mine, now),
        limit=invites.MAX_A_YEAR,
        days_left=invites.days_left(c.repo, user_id, now)
        if came and joined_by and came.invite_counted_at is None else None)


@router.get("/invites/{code}", response_model=InvitedByOut)
def invited_by(code: str) -> InvitedByOut:
    c = get_container()
    invite = invites.sender(c.repo, c.settings, code)
    if invite is None:
        raise HTTPException(status_code=404)
    return InvitedByOut(name=invites.first_name(c.repo, invite.user_id),
                        free_days=allowance.config(c.repo, c.settings).trial_days)
