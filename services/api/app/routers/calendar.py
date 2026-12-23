"""Workouts in the athlete's own calendar (app/coach/calendar_feed.py).

* GET /me/calendar: the athlete's link secret, or null; and whether they have the feature.
* POST /me/calendar: a new link (the old one stops working).
* DELETE /me/calendar: stop sharing.
* POST /me/calendar/read: what the phone's events are (busy, away, a sport, nothing), read
  by the model from their names, which are not kept (app/coach/calendar_events.py).
* PUT /me/calendar/blocks: the phone's calendar as plain blocks (no titles), next three
  weeks; the coach acts on the first clash with a planned workout (app/coach/calendar_read.py)
  and says what it did, with Undo. DELETE /me/calendar/blocks: stop (blocks dropped).
* GET /calendar/{token}.ics: the feed itself. No sign-in (a calendar app fetches it): the
  secret in the link is the key. Unknown, ended or switched-off links answer 404.
"""

from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException, Response
from pydantic import BaseModel, Field

from app import clock, features
from app.auth import get_user_id
from app.coach import calendar_events, calendar_feed, calendar_read
from app.container import get_container
from app.entitlements import Entitlement as E
from app.entitlements import free, member
from app.models.user import PhoneBlock

# Free unless a route says otherwise (app.entitlements).
router = APIRouter(dependencies=[free(E.account)])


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


class EventsIn(BaseModel):
    events: list[calendar_events.PhoneEvent] = Field(max_length=calendar_events.MAX_EVENTS)


class EventsOut(BaseModel):
    readings: list[calendar_events.EventReading | None]


@router.post("/me/calendar/read", dependencies=[member(E.adapting)], response_model=EventsOut)
def read_calendar_events(body: EventsIn, user_id: str = Depends(get_user_id)) -> EventsOut:
    c = get_container()
    if not features.is_on(calendar_feed.FEATURE, user_id, c.repo):
        raise HTTPException(404, "not available")
    return EventsOut(readings=calendar_events.read(c.gateway, body.events))


class CalendarBlocksIn(BaseModel):
    blocks: list[PhoneBlock] = Field(default_factory=list, max_length=calendar_read.MAX_BLOCKS * 2)


@router.put("/me/calendar/blocks", dependencies=[member(E.adapting)], response_model=calendar_read.Reacted)
def calendar_blocks(body: CalendarBlocksIn, user_id: str = Depends(get_user_id)
                    ) -> calendar_read.Reacted:
    c = get_container()
    if not features.is_on(calendar_feed.FEATURE, user_id, c.repo):
        raise HTTPException(404, "not available")
    user = c.repo.get_user_model(user_id)
    return calendar_read.react(c.repo, c.catalog, user, body.blocks, clock.today(), container=c)


@router.delete("/me/calendar/blocks", status_code=204)
def stop_calendar_blocks(user_id: str = Depends(get_user_id)) -> Response:
    repo = get_container().repo
    user = repo.get_user_model(user_id)
    if user.calendar_blocks:
        user.calendar_blocks = []
        user.calendar_sports = {}
        repo.save_user_model(user)
    return Response(status_code=204)
