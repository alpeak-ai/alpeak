"""Asking how people like Alpeak, and counting how it's used (app.coach.feedback,
app.coach.app_use).

Real app with account sign-in against a small real issuer (tests/test_auth_oidc.py) on
the in-memory store, plus the SQLite store for the daily totals.
"""

from __future__ import annotations

from collections.abc import Iterator
from datetime import UTC, date, datetime, timedelta

import pytest
from fastapi.testclient import TestClient

from app import clock, news
from app.coach import app_use, consent, feedback
from app.coach.planner import generate_plan
from app.data.exercise_db import get_catalog
from app.data.repository import InMemoryRepository
from app.models import (
    Account,
    Block,
    ExperienceLevel,
    FeedbackAsks,
    FeedbackWhere,
    Plan,
    Session,
    SessionStatus,
    UserModel,
    Week,
)
from tests.test_auth_oidc import OWNER_SUB, Issuer, signed_in_client
from tests.test_my_data import _member

NOW = datetime(2026, 12, 6, 12, tzinfo=UTC)


@pytest.fixture
def issuer() -> Iterator[Issuer]:
    i = Issuer()
    yield i
    i.close()


@pytest.fixture
def client(issuer) -> Iterator[TestClient]:
    yield from signed_in_client(issuer)


def _owner(issuer) -> dict[str, str]:
    return {"Authorization": f"Bearer {issuer.token(OWNER_SUB)}"}


def _user_id(repo, sub: str) -> str:
    return next(a.user_id for a in repo.list_accounts() if a.subject.endswith(f"|{sub}"))


def _trained(repo, user_id: str, done: int, *, joined_days_ago: int = 10,
             now: datetime | None = None) -> None:
    """`user_id` joined `joined_days_ago` and has done `done` workouts of a plan."""
    now = now or clock.now()
    for a in repo.accounts_for_user(user_id):
        a.created_at = now - timedelta(days=joined_days_ago)
        repo.save_account(a)
    user = UserModel(user_id=user_id, goals=["get stronger"], days_per_week=3,
                     experience_level=ExperienceLevel.intermediate, session_minutes=45,
                     equipment=["barbell", "dumbbell"], constraints_asked=True)
    plan = generate_plan(user, get_catalog(), weeks=2)
    plan.user_id = user_id
    for s in plan.all_sessions()[:done]:
        s.status = SessionStatus.done
        s.date = (now - timedelta(days=1)).date()
    repo.save_plan(plan)


# ---------------------------------------------------------------- when to ask


def _repo_with(done: int, joined_days_ago: int = 10) -> InMemoryRepository:
    repo = InMemoryRepository()
    repo.save_account(Account(subject="iss|ann", user_id="ann"))
    _trained(repo, "ann", done, joined_days_ago=joined_days_ago, now=NOW)
    return repo


def test_nobody_is_asked_before_really_using_the_app():
    assert not feedback.should_ask(_repo_with(done=2), "ann", NOW)
    assert not feedback.should_ask(_repo_with(done=5, joined_days_ago=3), "ann", NOW)
    assert feedback.should_ask(_repo_with(done=3), "ann", NOW)


def test_the_ask_stays_rare():
    repo = _repo_with(done=5)
    assert feedback.prompt(repo, "ann", NOW)[0]
    # Not again two weeks running.
    assert not feedback.prompt(repo, "ann", NOW + timedelta(days=13))[0]
    assert feedback.prompt(repo, "ann", NOW + timedelta(days=14))[0]
    assert feedback.prompt(repo, "ann", NOW + timedelta(days=28))[0]
    # Three times in a year at most.
    assert not feedback.prompt(repo, "ann", NOW + timedelta(days=60))[0]
    assert feedback.prompt(repo, "ann", NOW + timedelta(days=366))[0]


def test_closing_or_answering_holds_the_next_ask_back():
    repo = _repo_with(done=5)
    feedback.dismiss(repo, "ann", NOW)
    assert not feedback.should_ask(repo, "ann", NOW + timedelta(days=29))
    assert feedback.should_ask(repo, "ann", NOW + timedelta(days=30))
    repo.save_feedback_asks(FeedbackAsks(user_id="ann"))
    feedback.answer(repo, "ann", rating=5, text="", where="settings", locale="en",
                    app_version="1.0.0", now=NOW)
    assert not feedback.should_ask(repo, "ann", NOW + timedelta(days=89))
    assert feedback.should_ask(repo, "ann", NOW + timedelta(days=90))


def _told(repo, days_ago: int) -> None:
    """Ann was told about stretching `days_ago` days ago, and saw it."""
    a = news.get("stretching")
    assert a is not None
    news.send(repo, a, push=False, now=NOW - timedelta(days=days_ago))
    news.mark_seen(repo, "ann", ["stretching"])


def test_a_new_feature_is_asked_about_by_name_once():
    repo = _repo_with(done=5, joined_days_ago=100)
    _told(repo, days_ago=8)
    ask, about = feedback.prompt(repo, "ann", NOW)
    assert ask and about is not None and about.id == "stretching"
    # The next ask is about Alpeak again.
    assert feedback.prompt(repo, "ann", NOW + timedelta(days=14)) == (True, None)


@pytest.mark.parametrize("days_ago", [2, 90])
def test_not_before_they_could_try_it_nor_once_it_is_old(days_ago):
    repo = _repo_with(done=5, joined_days_ago=100)
    _told(repo, days_ago)
    assert feedback.prompt(repo, "ann", NOW) == (True, None)


def test_not_when_they_already_said_what_they_think_of_it():
    repo = _repo_with(done=5, joined_days_ago=100)
    _told(repo, days_ago=8)
    feedback.answer(repo, "ann", rating=5, text="", where=FeedbackWhere.settings, locale="en",
                    app_version="1.0.0", feature="stretching", now=NOW - timedelta(days=91))
    assert feedback.prompt(repo, "ann", NOW) == (True, None)


# ---------------------------------------------------------------- the API


def test_feedback_about_a_feature_reaches_the_admin_with_its_name(client, issuer):
    ann = _member(client, issuer, "ann")
    body = {"rating": 2, "text": "Too long", "where": "settings", "feature": "stretching"}
    assert client.post("/feedback", json=body, headers=ann).status_code == 204
    assert client.post("/feedback", json={**body, "feature": "nope"}, headers=ann).status_code == 422
    (row,) = client.get("/admin/feedback", headers=_owner(issuer)).json()
    assert row["feature"] == "stretching" and row["feature_title"] == "Stretching in your workouts"


def test_a_member_answers_and_the_admin_reads_it(client, issuer):
    from app.container import get_container

    repo = get_container().repo
    ann = _member(client, issuer, "ann")
    assert client.post("/feedback/prompt", headers=ann).json()["ask"] is False
    _trained(repo, _user_id(repo, "ann"), done=3)
    assert client.post("/feedback/prompt", headers=ann).json() == {"ask": True, "feature": None}
    assert client.post("/feedback/prompt", headers=ann).json()["ask"] is False

    assert client.post("/feedback", json={}, headers=ann).status_code == 422
    assert client.post("/feedback", json={"rating": 6}, headers=ann).status_code == 422
    res = client.post("/feedback", json={"rating": 4, "text": "  More rowing please "},
                      headers=ann)
    assert res.status_code == 204

    assert client.get("/admin/feedback", headers=ann).status_code == 403
    (row,) = client.get("/admin/feedback", headers=_owner(issuer)).json()
    assert row["rating"] == 4 and row["text"] == "More rowing please"
    assert row["where"] == "after_workout" and row["email"]
    # It's theirs: in their download, gone with their account.
    export = client.get("/me/export", headers=ann).json()
    assert [f["text"] for f in export["feedback"]] == ["More rowing please"]
    assert client.delete("/me", headers=ann).status_code == 200
    assert client.get("/admin/feedback", headers=_owner(issuer)).json() == []


def test_use_is_counted_as_totals_without_anyone_in_them(client, issuer):
    from app.container import get_container

    repo = get_container().repo
    ann = _member(client, issuer, "ann")
    assert client.post("/app-use", json={"name": "tab_plan"}, headers=ann).status_code == 204
    assert client.post("/app-use", json={"name": "anything"}, headers=ann).status_code == 422
    exercise = get_catalog().all()[0].id
    assert client.get(f"/exercises/{exercise}", headers=ann).status_code == 200
    # A failed request isn't a use.
    client.get("/exercises/no-such-exercise", headers=ann)
    # The admin's own use doesn't count.
    client.post("/app-use", json={"name": "tab_plan"}, headers=_owner(issuer))
    client.get(f"/exercises/{exercise}", headers=_owner(issuer))

    counts = {c.name: c.count for c in repo.list_use_counts("2000-01-01")}
    assert counts == {"tab_plan": 1, "how_to_opened": 1}
    ann_id = _user_id(repo, "ann")
    assert all(ann_id not in c.model_dump_json() for c in repo.list_use_counts("2000-01-01"))

    _trained(repo, ann_id, done=2, joined_days_ago=30)
    use = client.get("/admin/use", headers=_owner(issuer)).json()
    assert use["members"] == 1 and use["with_plan"] == 1
    assert use["workouts_7d"] == 2 and use["active_7d"] == 1
    assert use["training_after_4_weeks"] == {"did": 1, "of": 1}
    assert sum(w["joined"] for w in use["by_joining_week"]) == 1
    assert {r["name"]: r["last_7_days"] for r in use["totals"]} == counts
    assert ann_id not in str(use)
    assert client.get("/admin/use", headers=ann).status_code == 403


def test_daily_totals_add_up_on_the_database(tmp_path):
    from app.data.repository_sql import SqliteRepository

    repo = SqliteRepository(str(tmp_path / "coach.db"))
    for _ in range(3):
        repo.count_use("2026-12-06", "check_in")
    repo.count_use("2026-12-05", "check_in")
    repo.count_use("2026-11-01", "check_in")
    assert [(c.day, c.count) for c in repo.list_use_counts("2026-12-01")] == [
        ("2026-12-05", 1), ("2026-12-06", 3)]
    totals = app_use.totals(repo, NOW)
    assert totals == [("check_in", 4, 4)]


# ---------------------------------------------------------------- who keeps training


def _joined(repo, user_id: str, on: date, *programmes: list[int]) -> None:
    """`user_id` joined `on` and did a workout that many days later, per programme."""
    repo.save_account(Account(subject=f"iss|{user_id}", user_id=user_id,
                              created_at=datetime.combine(on, NOW.timetz())))
    consent.accept(repo, user_id, consent.CURRENT_VERSION, adult=True)
    for i, days in enumerate(programmes):
        plan = Plan(user_id=user_id, title="p", blocks=[Block(name="b", goal="get fit", weeks=[Week(
            index=1, sessions=[Session(date=on + timedelta(days=d),
                                       status=SessionStatus.done) for d in days])])],
            created_at=NOW + timedelta(minutes=i))
        repo.save_plan(plan)


def test_who_keeps_training_by_the_week_they_joined():
    repo = InMemoryRepository()
    monday = date(2026, 11, 2)  # NOW is 34 days later
    _joined(repo, "stays", monday, [0, 8, 15, 22], [27, 30])
    _joined(repo, "stops", monday + timedelta(days=6), [1, 2])
    _joined(repo, "returns", monday + timedelta(days=21), [0], [])
    n = app_use.numbers(repo, NOW)
    assert [(w.week, w.joined, w.trained, w.lately) for w in n.by_joining_week] == [
        (monday + timedelta(days=28), 0, [None] * 5, 0),
        (monday + timedelta(days=21), 1, [1, None, None, None, None], 0),
        (monday + timedelta(days=14), 0, [0, 0, None, None, None], 0),
        (monday + timedelta(days=7), 0, [0, 0, None, None, None], 0),
        # "stops" joined on the Sunday, so week 4 is over for both only on 5 December.
        (monday, 2, [2, 1, 1, None, None], 1),
    ]
    # Everyone's first programme is over; one went on to do a workout of the next.
    assert n.second_programme == app_use.Share(1, 3)
    assert n.back_after_break == app_use.Share(0, 1)


def test_coming_back_after_a_break():
    repo = InMemoryRepository()
    _joined(repo, "ann", date(2026, 11, 2), [0, 14, 30])
    _joined(repo, "bob", date(2026, 11, 2), [0, 14, 28])
    assert app_use.numbers(repo, NOW).back_after_break == app_use.Share(1, 1)
