"""Journey: "is this doing anything for me?" (switch progress_moment).

Thib, 2026-12-26, on the progress review: "I just don't understand what the value of this is.
A couple factual flat sentences are dull." So about once a month, after a workout, one screen
says how far they've come since they started, and what comes next goes into their plan.
"""

from __future__ import annotations

from datetime import UTC, date, datetime, timedelta

import pytest

from app import clock, features
from app.coach.progress import progress
from app.models import SINGLE_USER_ID, Observation, ObservationKind

from .harness import Scenario

BODY = {"legs", "back", "chest", "shoulders", "arms", "core"}


def _a_month_in(scenario, *, grow: float = 0.03, last: int = 0) -> tuple[Scenario, dict]:
    """Five weeks into an eight-week plan, every workout done with a little more each time,
    the latest one `last` days ago."""
    s: Scenario = scenario("steady_intermediate")
    plan = s.build_plan(weeks=8, started_weeks_ago=5)
    past = s.past_sessions(plan)
    for i, session in enumerate(past):
        s.log_session(plan["id"], session, load=round(1 + grow * i, 2), rpe=7.0)
    latest = max(date.fromisoformat(x["date"]) for x in past)
    clock.set_today(latest + timedelta(days=last))
    features.set_everyone(s.container.repo, "progress_moment", "on")
    return s, plan


@pytest.fixture(autouse=True)
def _same_day_after():
    today = clock.today()
    yield
    clock.set_today(today)


def _sets(plan: dict) -> dict[str, int]:
    return {p["id"]: p["sets"] for b in plan["blocks"] for w in b["weeks"] for s in w["sessions"] for p in s["prescriptions"]}


def test_it_says_how_far_and_puts_what_comes_next_in_the_plan(scenario):
    s, plan = _a_month_in(scenario)
    out = s.client.get("/progress").json()
    assert out["moment_due"] is True
    m = out["moment"]
    done = [x for x in s.sessions(s.plan(plan["id"])) if x["status"] == "done"]
    assert m["since"] == min(x["date"] for x in done)
    assert m["hours"] == round(sum(x["estimated_minutes"] for x in done) / 60) > 0
    assert m["areas"] and {a["area"] for a in m["areas"]} <= BODY
    assert [a["percent"] for a in m["areas"]] == sorted((a["percent"] for a in m["areas"]), reverse=True)
    # Around 3% more a workout for five weeks: a believable number, never "+200%".
    assert all(1 <= a["percent"] < 60 for a in m["areas"])

    before = s.plan(plan["id"])
    r = s.client.post("/progress/moment")
    assert r.status_code == 200, r.text
    after, changes = r.json()["plan"], r.json()["changes"]
    more = next(c for c in changes if c["more"])
    assert more["exercises"] and set(more["areas"]) <= BODY
    # What it says is what the plan has, in workouts still to do.
    moved = {k for k, n in _sets(after).items() if n != _sets(before)[k]}
    ahead = [x for x in s.sessions(after) if moved & {p["id"] for p in x["prescriptions"]}]
    assert ahead and all(x["status"] == "planned" for x in ahead)
    assert min(x["date"] for x in ahead) == min(c["since"] for c in changes)

    # Once: not again on this device or another, and the same workouts never count twice.
    assert s.client.get("/progress").json()["moment_due"] is False
    again = s.client.post("/progress/moment").json()
    assert again == {"plan": None, "changes": []}
    assert not moved & {op["prescription_id"] for op in s.review_progress(plan["id"])["ops"]}

    undone = s.client.post(f"/plans/{plan['id']}/undo?version={after['version']}")
    assert undone.status_code == 200, undone.text
    assert _sets(undone.json()) == _sets(before)


def test_it_only_opens_when_there_is_something_to_see(scenario):
    """Not days after the last workout, not when nothing went up, not with the switch off,
    and not again before four weeks."""
    s, _plan = _a_month_in(scenario)
    due = lambda: s.client.get("/progress").json()["moment_due"]
    repo = s.container.repo
    assert due()
    features.set_everyone(repo, "progress_moment", "off")
    assert not due()
    features.set_everyone(repo, "progress_moment", "on")
    today = clock.today()
    clock.set_today(today + timedelta(days=1))
    assert due()  # a watch synced the next morning
    clock.set_today(today + timedelta(days=2))
    assert not due()
    clock.set_today(today)
    user = repo.get_user_model(SINGLE_USER_ID)
    user.progress_moment_on = today - timedelta(days=27)
    repo.save_user_model(user)
    assert not due()
    user.progress_moment_on = today - timedelta(days=28)
    repo.save_user_model(user)
    assert due()


def test_the_same_weights_for_a_month_are_no_moment(scenario):
    s, _plan = _a_month_in(scenario, grow=0)
    out = s.client.get("/progress").json()
    assert out["moment"] is None and out["moment_due"] is False


def test_strength_compares_like_with_like():
    """The first two weeks are for finding the right weight, so they don't inflate the gain;
    reps without a weight count against the body's own; a plank has no strength number."""
    from app.data.exercise_db import get_catalog

    today = clock.today()

    def did(days_ago: int, name: str, **payload) -> Observation:
        day = today - timedelta(days=days_ago)
        return Observation(user_id="u1", source="manual", external_id=f"{name}{days_ago}",
                           kind=ObservationKind.activity, day=day,
                           timestamp=datetime(day.year, day.month, day.day, 12, tzinfo=UTC),
                           payload={"type": "set", "exercise_name": name, **payload})

    squat, push, plank = "Barbell Squat", "Push-Up", "Plank"
    names = {e.name for e in get_catalog().all()}
    assert {squat, push, plank} <= names, sorted(n for n in names if "quat" in n or "ush-" in n)
    seen = [did(50, squat, reps=8, weight_kg=30), did(45, squat, reps=8, weight_kg=50),
            did(3, squat, reps=8, weight_kg=60),
            did(50, push, reps=6), did(30, push, reps=9), did(2, push, reps=14),
            did(50, plank, duration_seconds=30), did(30, plank, duration_seconds=40),
            did(2, plank, duration_seconds=90)]
    m = progress(seen, as_of=today, catalog=get_catalog())["moment"]
    assert m["areas"] == [{"area": "chest", "percent": 22}, {"area": "legs", "percent": 20}]
    assert progress(seen[:1], as_of=today, catalog=get_catalog())["moment"] is None
