"""Announcements of new features (app.news).

* GET /me/news — the newest announcement this member hasn't seen, or null.
* GET /me/store-notes — the store's release notes for a newer build of the phone app.
* GET /me/whats-new — the new features this member has, for Settings > What's new.
* POST /me/news/seen — closed or tried: every waiting one counts as seen.

The hosted service's admins send them (its Admin > Features screen, app.hosted).
"""

from __future__ import annotations

from fastapi import APIRouter, Depends
from pydantic import BaseModel

from app import i18n, news, versions
from app.auth import get_user_id
from app.config import get_settings
from app.container import get_container
from app.entitlements import Entitlement as E
from app.entitlements import free
from app.news import Announcement

# Free unless a route says otherwise (app.entitlements).
router = APIRouter(dependencies=[free(E.account)])


class NewsItemOut(BaseModel):
    id: str
    title: str
    body: str
    action: str
    route: str
    starter: str = ""  # a message left in the coach's box (route "/coach")


class StoreNotesOut(BaseModel):
    notes: str | None = None


class MyNewsOut(BaseModel):
    item: NewsItemOut | None = None


class WhatsNewOut(NewsItemOut):
    feature: str  # what feedback about it is filed under (POST /feedback)
    testing: bool  # not released to everyone yet: this member tests it


def _item(a: Announcement) -> NewsItemOut:
    return NewsItemOut(id=a.id, title=i18n._(a.title), body=i18n._(a.body),
                       action=i18n._(a.action), route=a.route,
                       starter=i18n._(a.starter) if a.starter else "")


@router.get("/me/news", response_model=MyNewsOut)
def my_news(user_id: str = Depends(get_user_id)) -> MyNewsOut:
    waiting = news.pending(get_container().repo, user_id)
    return MyNewsOut(item=_item(waiting[0]) if waiting else None)


@router.get("/me/whats-new", response_model=list[WhatsNewOut])
def whats_new(user_id: str = Depends(get_user_id)) -> list[WhatsNewOut]:
    return [WhatsNewOut(**_item(a).model_dump(), feature=news.topic(a), testing=testing)
            for a, testing in news.whats_new(get_container().repo, user_id)]


@router.get("/me/store-notes", response_model=StoreNotesOut)
def store_notes(platform: str, build: str, _: str = Depends(get_user_id)) -> StoreNotesOut:
    return StoreNotesOut(notes=versions.store_notes(get_settings(), platform, build, i18n.current()))


@router.post("/me/news/seen", response_model=MyNewsOut)
def news_seen(user_id: str = Depends(get_user_id)) -> MyNewsOut:
    repo = get_container().repo
    news.mark_seen(repo, user_id, [a.id for a in news.pending(repo, user_id)])
    return MyNewsOut(item=None)
