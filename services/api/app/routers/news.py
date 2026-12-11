"""Announcements of new features (app.news).

* GET /me/news — the newest announcement this member hasn't seen, or null.
* POST /me/news/seen — closed or tried: every waiting one counts as seen.
* GET /admin/news — every announcement: sent or not, how, and how many it reaches/saw it.
* POST /admin/news/{id} — send it, in the app, and as a phone notification when `push`.
* POST /admin/news/{id}/withdraw — stop showing it.
"""

from __future__ import annotations

from datetime import datetime

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel

from app import i18n, news
from app.auth import get_user_id, require_admin
from app.container import get_container
from app.news import Announcement

router = APIRouter()


class NewsItemOut(BaseModel):
    id: str
    title: str
    body: str
    action: str
    route: str
    starter: str = ""  # a message left in the coach's box (route "/coach")


class MyNewsOut(BaseModel):
    item: NewsItemOut | None = None


def _item(a: Announcement) -> NewsItemOut:
    return NewsItemOut(id=a.id, title=i18n._(a.title), body=i18n._(a.body),
                       action=i18n._(a.action), route=a.route,
                       starter=i18n._(a.starter) if a.starter else "")


@router.get("/me/news", response_model=MyNewsOut)
def my_news(user_id: str = Depends(get_user_id)) -> MyNewsOut:
    waiting = news.pending(get_container().repo, user_id)
    return MyNewsOut(item=_item(waiting[0]) if waiting else None)


@router.post("/me/news/seen", response_model=MyNewsOut)
def news_seen(user_id: str = Depends(get_user_id)) -> MyNewsOut:
    repo = get_container().repo
    news.mark_seen(repo, user_id, [a.id for a in news.pending(repo, user_id)])
    return MyNewsOut(item=None)


class AdminNewsOut(BaseModel):
    id: str
    title: str
    body: str
    action: str
    note: str
    feature: str | None = None  # the feature switch it announces (app.features)
    sent_at: datetime | None = None
    push: bool = False
    withdrawn: bool = False
    reaches: int  # members it reaches (before sending: if sent now)
    seen: int  # of whom have seen it


def _admin_out(a: Announcement) -> AdminNewsOut:
    repo = get_container().repo
    sent = news.state(repo).sent.get(a.id)
    total, seen = news.reach(repo, a, sent)
    return AdminNewsOut(
        id=a.id, title=i18n._(a.title), body=i18n._(a.body), action=i18n._(a.action),
        note=i18n._(a.note) if a.note else "", feature=a.switch,
        sent_at=sent.at if sent else None, push=bool(sent and sent.push),
        withdrawn=bool(sent and sent.withdrawn_at), reaches=total, seen=seen,
    )


def _announcement(news_id: str) -> Announcement:
    a = news.get(news_id)
    if a is None:
        raise HTTPException(status_code=404, detail="no such announcement")
    return a


@router.get("/admin/news", response_model=list[AdminNewsOut])
def list_news(_: str = Depends(require_admin)) -> list[AdminNewsOut]:
    # Newest first: the last registered is the latest feature.
    return [_admin_out(a) for a in reversed(news.ANNOUNCEMENTS) if news.available(a)]


class SendIn(BaseModel):
    push: bool = False


@router.post("/admin/news/{news_id}", response_model=AdminNewsOut)
def send_news(news_id: str, body: SendIn, admin: str = Depends(require_admin)) -> AdminNewsOut:
    from app.routers.admin import record

    a = _announcement(news_id)
    c = get_container()
    try:
        _, queued = news.send(c.repo, a, push=body.push, settings=c.settings)
    except ValueError as exc:
        raise HTTPException(status_code=409, detail="already sent") from exc
    record(c, admin, "news_sent", a.id, f"push={queued}" if body.push else "app")
    return _admin_out(a)


@router.post("/admin/news/{news_id}/withdraw", response_model=AdminNewsOut)
def withdraw_news(news_id: str, admin: str = Depends(require_admin)) -> AdminNewsOut:
    from app.routers.admin import record

    a = _announcement(news_id)
    c = get_container()
    try:
        news.withdraw(c.repo, a.id)
    except KeyError as exc:
        raise HTTPException(status_code=409, detail="not sent") from exc
    record(c, admin, "news_withdrawn", a.id, "")
    return _admin_out(a)
