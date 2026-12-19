"""Journey — "I boulder every Wednesday" and "I'm away this weekend" (DESIGN.md §9 planned
events, §5 schedule).

The upper-body gym-goer (trains Tuesday, Thursday, Saturday) joins a climbing club that
meets every Wednesday. The coach records it as a weekly event; the card offers 2-3 ways to
fit the weeks around it, best first; applying the recommended one keeps pulling and grip
work 48 h away from every Wednesday of the block. The weekly climb is a declared schedule
fact in the profile, and the next block is built around it from the start. Later, a trip
from Friday to Sunday: no session is left on those days.

The model's choice of tool and arguments is LLM behaviour (live eval cases
bouldering_wednesday, climbing_every_tuesday, stands_for_weekend). This journey runs the
tools the coach calls, the rescheduler, the validator and apply, all keyless.
"""

from __future__ import annotations

from datetime import date, timedelta

from app import clock
from app.coach import plan_service
from app.models import SINGLE_USER_ID

from .harness import Scenario

CLIMBING = {"lats", "biceps", "forearms"}


def _loads(s: Scenario, session: dict) -> int:
    return sum(p["sets"] for p in session["prescriptions"]
               if CLIMBING & set(s.exercise(p["exercise_id"]).primary_muscles or []))


def _next_to(plan: dict, weekday: int) -> list[dict]:
    return [x for x in Scenario.sessions(plan) if x["status"] != "skipped"
            and abs(date.fromisoformat(x["date"]).weekday() - weekday) <= 1]


def test_weekly_climbing_reshapes_the_block_and_the_next_one(scenario):
    s: Scenario = scenario("upper_body_gym_goer")
    s.connect_garmin()
    s.declare_intake(days_per_week=4)
    plan = s.build_plan(starts_in_weeks=1)
    wednesday = date.fromisoformat(Scenario.sessions(plan)[0]["date"])
    wednesday += timedelta(days=(2 - wednesday.weekday()) % 7)

    out = s.coach_tool("plan_event", {
        "activity": "bouldering", "date": wednesday.isoformat(), "minutes": 120,
        "intensity": "hard", "every_week": True,
    })
    assert out["ok"], out
    assert out["weeks"] == 4
    options = out["options"]
    assert 2 <= len(options) <= 3 and options[0]["recommended"]
    assert out["ops"] == options[0]["ops"]
    before_conflict = sum(_loads(s, x) for x in _next_to(s.plan(plan["id"]), 2))
    assert before_conflict > 0  # the plan as built lifts pulling next to Wednesday

    applied = s.apply(plan["id"], out)
    assert applied.status_code == 200, applied.text
    after = applied.json()
    assert sum(_loads(s, x) for x in _next_to(after, 2)) < before_conflict
    assert s.report(plan["id"])["issues"] == []
    assert len(after["events"]) == 4

    # A declared schedule fact, in the coach's words and the You tab's.
    weekly = s.profile()["structured"]["schedule"]["planned_events"]
    assert weekly["source"] == "declared"
    assert weekly["value"] == ["bouldering every Wednesday (120 min, hard)"]
    assert s.planning_inputs()["recurring_events"][0]["weekday"] == "wednesday"

    # The next block is built around it from day one.
    c = s.container
    user = c.repo.get_user_model(SINGLE_USER_ID)
    nxt = plan_service.create_plan(c.repo, c.catalog, user, weeks=4,
                                   start=clock.today() + timedelta(weeks=5))
    fresh = s.plan(nxt.id)
    assert sum(_loads(s, x) for x in _next_to(fresh, 2)) == 0
    assert {e["activity"] for e in fresh["events"]} == {"bouldering"}
    assert any(w["rule"] == "events.recurring.v1" for w in fresh["blocks"][0]["why"])


def test_a_weekend_away_leaves_no_session_on_those_days(scenario):
    s: Scenario = scenario("steady_intermediate")
    s.connect_garmin()
    s.declare_intake()
    plan = s.build_plan(starts_in_weeks=1)
    monday = date.fromisoformat(Scenario.sessions(plan)[0]["date"])
    monday -= timedelta(days=monday.weekday())
    friday, sunday = monday + timedelta(days=4), monday + timedelta(days=6)

    out = s.coach_tool("plan_event", {
        "activity": "wedding", "date": friday.isoformat(), "end_day": sunday.isoformat(),
        "unavailable": True,
    })
    assert out["ok"], out
    assert out["options"], out.get("note")
    applied = s.apply(plan["id"], out)
    assert applied.status_code == 200, applied.text
    left = [x for x in Scenario.sessions(applied.json())
            if friday.isoformat() <= x["date"] <= sunday.isoformat() and x["status"] != "skipped"]
    assert left == []
    assert s.report(plan["id"])["issues"] == []

    gone = s.coach_tool("cancel_event", {"activity": "wedding"})
    assert gone["ok"] and s.plan(plan["id"])["events"] == []
