"""Journey 6 — "add a couple of workouts this week, and log the one I did yesterday"
(DESIGN.md §7, §8, §9).

The plan starts on a later Monday. Midweek, the athlete tells the coach they trained
yesterday on their own (reverse lunges, lat pulldowns, dumbbell chest press, cable lateral
raises) and want extra workouts tomorrow and in three days, before the plan starts. The
coach records the outside workout, proposes the two extra sessions, the athlete applies
them, and they go to the watch.

The model's choice of tool and arguments is LLM behaviour (live eval layer). This journey
runs the tools the coach calls, the validator, apply, and the Garmin payloads, all keyless.
"""

from __future__ import annotations

import re
from datetime import date, timedelta

from app.coach.memory.store import _plan_summary
from app.coach.orchestrator import _schedule_reply, _today_line
from app.models import Plan

from .harness import Scenario

YESTERDAY_WORKOUT = [
    {"name": "reverse lunges"},
    {"name": "lat pulldowns"},
    {"name": "dumbbell chest press"},
    {"name": "shoulder cable lateral raises"},
]


def _plan_two_weeks_out(s: Scenario) -> dict:
    s.connect_garmin()
    s.declare_intake()
    # Two Mondays out, so today, yesterday and the next few days all sit before week 1
    # whatever weekday the suite runs on.
    return s.build_plan(starts_in_weeks=2)


def _regular_weeks(plan: dict) -> list[dict]:
    return [w for w in Scenario.weeks(plan) if w["index"] > 0]


def test_workout_done_outside_the_app_is_logged_before_the_plan(scenario):
    s: Scenario = scenario("steady_intermediate")
    plan = _plan_two_weeks_out(s)
    yesterday = date.today() - timedelta(days=1)

    out = s.coach_tool(
        "log_extra_workout", {"date": yesterday.isoformat(), "exercises": YESTERDAY_WORKOUT}
    )

    assert out["ok"], out
    assert [e["exercise"] for e in out["logged"]] == [
        "Reverse Lunge", "Lat Pulldown", "Dumbbell Bench Press", "Cable Seated Lateral Raise",
    ]
    assert out["unrecognised"] == []
    after = s.plan(plan["id"])
    (logged,) = [x for x in s.sessions(after) if x["id"] == out["session_id"]]
    assert logged["date"] == yesterday.isoformat()
    assert logged["status"] == "done" and logged["ad_hoc"]
    # It sits in a lead-in week; the block's own weeks are untouched.
    lead_in = next(w for w in s.weeks(after) if logged in w["sessions"])
    assert lead_in["index"] <= 0
    assert _regular_weeks(after) == _regular_weeks(plan)
    # Volume and the validator count it, without inventing a progression jump into week 1.
    report = s.report(plan["id"])
    assert report["completed_by_week"][str(lead_in["index"])].get("lats", 0) > 0
    assert report["issues"] == []


def test_coach_adds_extra_sessions_this_week_and_they_reach_the_watch(scenario):
    s: Scenario = scenario("steady_intermediate")
    plan = _plan_two_weeks_out(s)
    today = date.today()
    tomorrow, later = today + timedelta(days=1), today + timedelta(days=3)
    assert s.coach_tool(
        "log_extra_workout",
        {"date": (today - timedelta(days=1)).isoformat(), "exercises": YESTERDAY_WORKOUT},
    )["ok"]

    preview = s.coach_tool("propose_plan_change", {"ops": [
        {"action": "add_session", "date": tomorrow.isoformat()},
        {"action": "add_session", "date": later.isoformat()},
    ]})

    assert preview["ok"], preview
    assert [op["op"] for op in preview["ops"]] == ["add_session", "add_session"], preview
    assert preview["applicable"], preview["new_issues"]
    assert preview["dropped"] == []
    r = s.apply(plan["id"], preview)
    assert r.status_code == 200, r.text

    after = s.plan(plan["id"])
    extra = {x["date"]: x for x in s.sessions(after) if x["ad_hoc"] and x["status"] == "planned"}
    assert sorted(extra) == [tomorrow.isoformat(), later.isoformat()]
    assert all(len(x["prescriptions"]) >= 3 for x in extra.values())
    a, b = (extra[d.isoformat()] for d in (tomorrow, later))
    assert {p["exercise_id"] for p in a["prescriptions"]} != {
        p["exercise_id"] for p in b["prescriptions"]
    }, "two extra sessions in one week should vary"
    assert _regular_weeks(after) == _regular_weeks(plan), "the block itself doesn't move"
    assert s.report(plan["id"])["issues"] == []

    # The coach knows what day it is and what's coming up.
    assert today.strftime("%A") in _today_line()
    summary = _plan_summary(Plan.model_validate(after))
    assert "block starts" in summary and tomorrow.isoformat() in summary and "extra" in summary
    # ...with the ids a change needs, so it can propose one without reading the plan first.
    assert a["id"] in summary and a["prescriptions"][0]["id"] in summary

    # To the watch: each extra session has a Garmin workout, and the rolling window
    # pushes them first (they're the nearest upcoming sessions).
    for x in extra.values():
        workout = s.garmin_preview(plan["id"], x)
        assert workout["workoutSegments"][0]["workoutSteps"]
    push = s.coach_tool("sync_to_garmin", {"dry_run": True})
    assert push["ok"], push
    dates = [w["session_date"] for w in push["workouts"]]
    assert dates[:2] == [tomorrow.isoformat(), later.isoformat()], dates


def test_coach_explains_instead_of_faking_a_change_it_cannot_make(scenario):
    s: Scenario = scenario("steady_intermediate")
    plan = _plan_two_weeks_out(s)
    today = date.today()
    beyond = today + timedelta(weeks=8)

    preview = s.coach_tool("propose_plan_change", {"ops": [
        {"action": "add_session", "date": (today - timedelta(days=2)).isoformat()},
        {"action": "add_session", "date": beyond.isoformat()},
    ]})

    assert preview["ok"] and preview["ops"] == []
    assert len(preview["dropped"]) == 2
    assert "past" in preview["dropped"][0]
    assert "after the current block" in preview["dropped"][1]
    assert s.plan(plan["id"])["version"] == plan["version"]


def test_extra_session_next_to_a_workout_spares_the_muscles_it_trained(scenario):
    s: Scenario = scenario("steady_intermediate")
    plan = _plan_two_weeks_out(s)
    today = date.today()
    s.coach_tool("log_extra_workout", {"date": today.isoformat(), "exercises": YESTERDAY_WORKOUT})

    preview = s.coach_tool("propose_plan_change", {"ops": [
        {"action": "add_session", "date": (today + timedelta(days=1)).isoformat()},
    ]})

    # Back-to-back days: the planner builds around today's muscles, so the ~48h recovery
    # invariant holds and the validator accepts it.
    assert preview["ops"], preview["dropped"]
    assert preview["applicable"], preview["new_issues"]
    assert s.apply(plan["id"], preview).status_code == 200
    assert s.report(plan["id"])["issues"] == []


def test_coach_names_days_and_the_dates_come_out_right(scenario):
    """The live failure on 0.4.0: on a Wednesday the model sent "Thursday" as Nov 27 (a
    Friday) and "Saturday" as Nov 29, and wrote a reply that called the sessions added and
    asked for "apply it". Days are now worked out in code from what the athlete said, and
    the reply is written from the tool results so it matches the card."""
    s: Scenario = scenario("steady_intermediate")
    plan = _plan_two_weeks_out(s)
    today = date.today()
    tomorrow, later = today + timedelta(days=1), today + timedelta(days=3)

    log = s.coach_tool("log_extra_workout", {"day": "yesterday", "exercises": YESTERDAY_WORKOUT})
    assert log["ok"], log
    assert log["date"] == (today - timedelta(days=1)).isoformat()

    # The model names the days and also passes its own (wrong, one-day-late) dates.
    preview = s.coach_tool("propose_plan_change", {"ops": [
        {"action": "add_session", "day": tomorrow.strftime("%A"),
         "date": (tomorrow + timedelta(days=1)).isoformat()},
        {"action": "add_session", "day": later.strftime("%A"),
         "date": (later + timedelta(days=1)).isoformat()},
    ]})
    assert preview["applicable"], preview
    assert [op["new_date"] for op in preview["ops"]] == [tomorrow.isoformat(), later.isoformat()]
    assert all("not" in note for note in preview["dropped"]), preview["dropped"]

    reply = _schedule_reply(preview, [log])
    for d in (tomorrow, later):
        assert f"**{d.strftime('%A')} {d.day} {d.strftime('%b')}**" in reply, reply
    wrong = tomorrow + timedelta(days=1)
    assert not re.search(rf"{tomorrow.strftime('%A')} {wrong.day}\b", reply), reply
    assert "tap **Apply**" in reply and "apply it" not in reply.lower()
    assert "Logged your workout" in reply
    # The card lists the sessions' exercises; the reply doesn't repeat them.
    log_names = {e["exercise"] for e in log["logged"]}
    for op in preview["ops"]:
        assert op["new_display_name"] not in reply
        assert all(p["display_name"] not in reply for p in op["new_session"]["prescriptions"]
                   if p["display_name"] not in log_names)

    # The two extras build around yesterday's workout instead of repeating it.
    done = {p["exercise_id"] for x in s.sessions(s.plan(plan["id"])) if x["id"] == log["session_id"]
            for p in x["prescriptions"]}
    extra_ids = {p["exercise_id"] for op in preview["ops"] for p in op["new_session"]["prescriptions"]}
    assert not done & extra_ids


def test_an_extra_workout_without_a_day_asks_which_day_first(scenario):
    """Coach eval extra_no_day (2026-12-03): "Add an extra workout this week" got a card
    for a day the coach picked. The athlete decides when they train: the coach asks once;
    a day from either of them, or a second try, goes through."""
    from app.coach import tools
    from app.coach.orchestrator import _latest_plan
    from app.models import SINGLE_USER_ID

    s: Scenario = scenario("steady_intermediate")
    s.declare_intake()
    s.build_plan(started_weeks_ago=1)
    c = s.container
    op = {"ops": [{"action": "add_session", "day": "saturday", "focus": "full_body"}]}

    def ctx(message: str, coach_words: str = ""):
        return tools.ToolContext(
            repo=c.repo, catalog=c.catalog, memory=c.memory, user_id=SINGLE_USER_ID,
            conversation_id="main", garmin=c.garmin,
            plan_provider=lambda: _latest_plan(c.repo, SINGLE_USER_ID),
            athlete_words=message, message=message, coach_words=coach_words)

    turn = ctx("Add an extra workout this week")
    out = tools.execute_tool("propose_plan_change", op, turn)
    assert out["ok"] is False and "which day" in out["detail"], out
    assert tools.execute_tool("propose_plan_change", op, turn).get("needs_detail") is None
    for said in (ctx("Add an extra workout on Saturday"),
                 ctx("Yes please", coach_words="Saturday would suit, want it?")):
        assert tools.execute_tool("propose_plan_change", op, said).get("needs_detail") is None
