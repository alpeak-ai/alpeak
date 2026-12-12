"""Workouts in the athlete's own calendar (app/coach/calendar_feed.py).

* GET /me/calendar: the athlete's link secret, or null; and whether they have the feature.
* POST /me/calendar: a new link (the old one stops working).
* DELETE /me/calendar: stop sharing.
* GET /calendar/{token}.ics: the feed itself. No sign-in (a calendar app fetches it): the
  secret in the link is the key. Unknown, ended or switched-off links answer 404.
"""

from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException, Response
from pydantic import BaseModel

from app import features
from app.auth import get_user_id
from app.coach import calendar_feed
from app.container import get_container

router = APIRouter()


class CalendarLinkOut(BaseModel):
    available: bool
    token: str | None = None


def _out(user_id: str) -> CalendarLinkOut:
    repo = get_container().repo
    on = features.is_on(calendar_feed.FEATURE, user_id, repo)
    return CalendarLinkOut(available=on, token=calendar_feed.token_of(repo, user_id) if on else None)


@router.get("/me/calendar", response_model=CalendarLinkOut)
def my_calendar(user_id: str = Depends(get_user_id)) -> CalendarLinkOut:
    return _out(user_id)


@router.post("/me/calendar", response_model=CalendarLinkOut)
def new_calendar_link(user_id: str = Depends(get_user_id)) -> CalendarLinkOut:
    repo = get_container().repo
    if not features.is_on(calendar_feed.FEATURE, user_id, repo):
        raise HTTPException(404, "not available")
    calendar_feed.new_token(repo, user_id)
    return _out(user_id)


@router.delete("/me/calendar", response_model=CalendarLinkOut)
def stop_calendar(user_id: str = Depends(get_user_id)) -> CalendarLinkOut:
    calendar_feed.stop(get_container().repo, user_id)
    return _out(user_id)


# HEAD too: some calendar apps check the link before they fetch it.
@router.api_route("/calendar/{token}.ics", methods=["GET", "HEAD"])
def calendar_ics(token: str) -> Response:
    repo = get_container().repo
    user_id = calendar_feed.owner_of(repo, token)
    if user_id is None:
        raise HTTPException(404, "not found")
    return Response(
        calendar_feed.feed(repo, user_id), media_type="text/calendar; charset=utf-8",
        headers={"Cache-Control": "private, max-age=900", "X-Robots-Tag": "noindex"},
    )
