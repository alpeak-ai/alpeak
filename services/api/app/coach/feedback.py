""""How do you like Alpeak so far?": a short, rare ask, and the answers for Admin.

When to ask follows what makes such asks useful rather than a nag (Apple's guidance on
rating prompts; in-app survey practice): only after someone has really used the app, at a
natural break (right after saving a workout that didn't feel too hard; the web app
decides that part), and rarely. `should_ask` says yes only when all of these hold:

* the person has done at least `MIN_WORKOUTS` workouts and had the app for `MIN_DAYS`;
* we haven't asked in the last `GAP_DAYS`, they haven't answered in `ANSWERED_DAYS`
  or closed the ask in `DISMISSED_DAYS`;
* it was shown fewer than `MAX_A_YEAR` times in the last year.

When a new feature reached them `FEATURE_AFTER_DAYS` ago or more, the same ask is about that
feature instead (`feature_to_ask`), once per feature.

Settings also has a "Send feedback" row and a "What's new" list, any time, which keep none of
these rules.

A server without sign-in is run by its one user for themselves: nobody else would read
the answers, so it never asks.
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from typing import TYPE_CHECKING

from app import clock
from app.data.repository import Repository
from app.models import Feedback, FeedbackAsks, FeedbackWhere, SessionStatus
from app.tenancy import runs_own_server

if TYPE_CHECKING:
    from app.news import Announcement

MIN_WORKOUTS = 3
MIN_DAYS = 7
GAP_DAYS = 14
ANSWERED_DAYS = 90
DISMISSED_DAYS = 30
MAX_A_YEAR = 3
MAX_TEXT = 2000
FEATURE_AFTER_DAYS = 7  # time to have tried it
FEATURE_WITHIN_DAYS = 60  # after that it's no longer new


def _aware(dt: datetime) -> datetime:
    return dt if dt.tzinfo else dt.replace(tzinfo=UTC)


def _workouts_done(repo: Repository, user_id: str) -> int:
    return sum(1 for p in repo.list_plans(user_id) for s in p.all_sessions()
               if s.status == SessionStatus.done)


def _joined(repo: Repository, user_id: str) -> datetime | None:
    dates = [_aware(a.created_at) for a in repo.accounts_for_user(user_id) if a.deleted_at is None]
    return min(dates) if dates else None


def should_ask(repo: Repository, user_id: str, now: datetime | None = None) -> bool:
    if runs_own_server(user_id):
        return False
    now = now or clock.now()
    joined = _joined(repo, user_id)
    if joined is None or now - joined < timedelta(days=MIN_DAYS):
        return False
    asks = repo.get_feedback_asks(user_id) or FeedbackAsks(user_id=user_id)
    shown = [_aware(t) for t in asks.shown_at]
    if shown and now - max(shown) < timedelta(days=GAP_DAYS):
        return False
    if sum(1 for t in shown if now - t < timedelta(days=365)) >= MAX_A_YEAR:
        return False
    if asks.answered_at and now - _aware(asks.answered_at) < timedelta(days=ANSWERED_DAYS):
        return False
    if asks.dismissed_at and now - _aware(asks.dismissed_at) < timedelta(days=DISMISSED_DAYS):
        return False
    return _workouts_done(repo, user_id) >= MIN_WORKOUTS


def feature_to_ask(repo: Repository, user_id: str, now: datetime) -> Announcement | None:
    """The newest feature they were told about long enough ago, never asked or answered."""
    from app import news

    sent = news.state(repo).sent
    seen = set(repo.get_user_model(user_id).news_seen)
    asks = repo.get_feedback_asks(user_id)
    done = {f.feature for f in repo.list_feedback(user_id)} | set(asks.features if asks else ())
    for a, testing in news.whats_new(repo, user_id):
        if not testing and a.id in seen and news.topic(a) not in done and (
                timedelta(days=FEATURE_AFTER_DAYS) <= now - _aware(sent[a.id].at)
                <= timedelta(days=FEATURE_WITHIN_DAYS)):
            return a
    return None


def prompt(repo: Repository, user_id: str, now: datetime | None = None
           ) -> tuple[bool, Announcement | None]:
    """A workout was just saved: ask now, and about which new feature (None = Alpeak)? A yes
    is recorded as shown."""
    from app import news

    now = now or clock.now()
    if not should_ask(repo, user_id, now):
        return False, None
    about = feature_to_ask(repo, user_id, now)
    asks = repo.get_feedback_asks(user_id) or FeedbackAsks(user_id=user_id)
    # Only the last year matters (MAX_A_YEAR): older ones are dropped.
    asks.shown_at = [t for t in asks.shown_at if now - _aware(t) < timedelta(days=365)] + [now]
    if about:
        asks.features.append(news.topic(about))
    repo.save_feedback_asks(asks)
    return True, about


def dismiss(repo: Repository, user_id: str, now: datetime | None = None) -> None:
    asks = repo.get_feedback_asks(user_id) or FeedbackAsks(user_id=user_id)
    asks.dismissed_at = now or clock.now()
    repo.save_feedback_asks(asks)


def answer(repo: Repository, user_id: str, *, rating: int | None, text: str,
           where: FeedbackWhere, locale: str | None, app_version: str | None,
           feature: str | None = None, now: datetime | None = None) -> Feedback:
    now = now or clock.now()
    fb = repo.add_feedback(Feedback(
        user_id=user_id, created_at=now, rating=rating, text=text.strip()[:MAX_TEXT],
        where=where, locale=locale, app_version=app_version, feature=feature,
    ))
    asks = repo.get_feedback_asks(user_id) or FeedbackAsks(user_id=user_id)
    asks.answered_at = now
    repo.save_feedback_asks(asks)
    return fb
