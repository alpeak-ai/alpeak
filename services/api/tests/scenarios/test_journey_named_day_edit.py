"""Journey — "push harder tomorrow on upper body" (DESIGN.md §7 short loop).

Live, 2026-12-01 (a Tuesday): "I'd like extra upper body tomorrow" got "there's already a
session tomorrow, pick another day", and "I just want to push harder tomorrow on upper
body" came back as a card adding sets to *Monday's* workout, chest-supported row
included, for an athlete who prefers the row machine. A change for a named day edits that
day's workout; more work on a day that has a workout goes into it; an exercise they'd
rather not do doesn't stay in a session the coach reshapes.
"""

from __future__ import annotations

from datetime import date, timedelta

import pytest

from app.coach import ad_hoc, day_check, plan_service
from app.coach.orchestrator import _latest_plan
from app.models import SINGLE_USER_ID, SessionStatus

from .harness import Scenario

TUESDAY = date(2026, 12, 1)


@pytest.mark.parametrize(("message", "days"), [
    ("I just want to push harder tomorrow on upper body", {TUESDAY + timedelta(days=1)}),
    ("I'd like to extra upper body tomorrow", {TUESDAY + timedelta(days=1)}),
    ("Make today's workout shorter", {TUESDAY}),
    ("Can I train tonight instead?", {TUESDAY}),
    ("More arms on Friday please", {date(2026, 12, 4)}),
    ("Make Monday lighter", {date(2026, 12, 7)}),
    ("next wednesday can be harder", {date(2026, 12, 9)}),
    ("Plus de bras demain stp", {TUESDAY + timedelta(days=1)}),
    ("Allège la séance d'aujourd'hui", {TUESDAY}),
    ("vendredi prochain plus court", {date(2026, 12, 11)}),
    ("the day after tomorrow, more legs", {TUESDAY + timedelta(days=2)}),
    # A day in a sentence about the past isn't the day to change.
    ("Monday was rough. Make the next one lighter", set()),
    ("I skipped Wednesday, add some arms", set()),
    ("More arms please", set()),
    # A day they take back isn't the day to change.
    ("Sorry, I meant Sunday, not tomorrow", {date(2026, 12, 6)}),
    ("Do it on Friday instead of tomorrow", {date(2026, 12, 4)}),
    ("Pas demain, vendredi", {date(2026, 12, 4)}),
])
def test_named_days_reads_the_day_the_athlete_points_at(message, days):
    assert day_check.named_days(message, TUESDAY) == days


def _tomorrow_and_later(s: Scenario) -> tuple[str, str]:
    """A plan with a workout tomorrow and the next one a few days on (the shape of Thib's
    week). Returns (tomorrow's session id, the later session id)."""
    s.declare_intake()
    plan = s.build_plan(started_weeks_ago=1)
    today = date.today()
    ids: dict[str, str] = {}

    def _mut(p) -> None:
        upcoming = sorted((x for x in p.all_sessions()
                           if x.status == SessionStatus.planned and x.date > today),
                          key=lambda x: x.date)
        first, second = upcoming[0], upcoming[1]
        clear = {today + timedelta(days=k) for k in range(1, 5)}
        for x in [*[y for y in p.all_sessions() if y.date in clear], first, second]:
            ad_hoc.remove_session(p, x.id)
        first.date, second.date = today + timedelta(days=1), today + timedelta(days=4)
        ad_hoc.place_session(p, first)
        ad_hoc.place_session(p, second)
        ids["tomorrow"], ids["later"] = first.id, second.id

    plan_service.update_plan(s.container.repo, plan["id"], _mut)
    return ids["tomorrow"], ids["later"]


def _ctx(s: Scenario, message: str):
    """One coach turn's tool context (the checks speak once per turn)."""
    from app.coach import tools

    c = s.container
    return tools.ToolContext(
        repo=c.repo, catalog=c.catalog, memory=c.memory, user_id=SINGLE_USER_ID,
        conversation_id="main", garmin=c.garmin,
        plan_provider=lambda: _latest_plan(c.repo, SINGLE_USER_ID),
        athlete_words=message, message=message,
    )


def _more_sets(s: Scenario, session_id: str, skip: str | None = None) -> dict:
    session = next(x for x in s.sessions(s.plan(_latest_plan(
        s.container.repo, SINGLE_USER_ID).id)) if x["id"] == session_id)
    return {"ops": [
        {"action": "adjust", "session_id": session_id, "prescription_id": p["id"],
         "sets": p["sets"] + 1}
        for p in session["prescriptions"][:2] if p["display_name"] != skip
    ]}


def test_harder_tomorrow_on_another_day_goes_back_to_the_model(scenario):
    from app.coach import tools

    s: Scenario = scenario("steady_intermediate")
    tomorrow, later = _tomorrow_and_later(s)
    ctx = _ctx(s, "I just want to push harder tomorrow on upper body")

    out = tools.execute_tool("propose_plan_change", _more_sets(s, later), ctx)
    assert out["ok"] is False and out["wrong_day"], out
    assert tomorrow in out["detail"] and "(tomorrow)" in out["detail"]
    assert "add_exercise on that session_id" in out["detail"]

    # The same turn, the day the athlete named: a card.
    out = tools.execute_tool("propose_plan_change", _more_sets(s, tomorrow), ctx)
    assert out["ok"] and out["applicable"], out


def test_a_second_proposal_for_the_other_day_is_taken_as_meant(scenario):
    from app.coach import tools

    s: Scenario = scenario("steady_intermediate")
    _, later = _tomorrow_and_later(s)
    ctx = _ctx(s, "Make tomorrow harder")
    assert tools.execute_tool("propose_plan_change", _more_sets(s, later), ctx)["ok"] is False
    out = tools.execute_tool("propose_plan_change", _more_sets(s, later), ctx)
    assert out["ok"] and out["applicable"], out


def test_a_named_day_change_spread_to_other_days_is_kept_to_that_day(scenario):
    """Live evals, 2026-12-03: "Add some core work on Sunday" came back adding core to
    every Sunday of the block. A named day is that one workout unless they say every; the
    other days' edits are left out (refusing made the coach loop until it ran out)."""
    from app.coach import tools

    s: Scenario = scenario("steady_intermediate")
    tomorrow, later = _tomorrow_and_later(s)
    both = {"ops": _more_sets(s, tomorrow)["ops"] + _more_sets(s, later)["ops"]}
    out = tools.execute_tool("propose_plan_change", both, _ctx(s, "Make tomorrow harder"))
    assert out["ok"] and out["applicable"], out
    assert {op["session_id"] for op in out["ops"]} == {tomorrow}, out
    assert any("kept to" in d and "the day the athlete named" in d for d in out["dropped"])


def test_a_yes_to_the_coachs_question_keeps_the_day_asked_about(scenario):
    """"Tomorrow's workout feels long" ... "Yes, cut it down a bit": the yes names no day,
    but the request is still about tomorrow."""
    from app.coach import tools

    s: Scenario = scenario("steady_intermediate")
    tomorrow, later = _tomorrow_and_later(s)
    both = {"ops": _more_sets(s, tomorrow)["ops"] + _more_sets(s, later)["ops"]}
    ctx = _ctx(s, "Yes, cut it down a bit")
    ctx.athlete_words = "Tomorrow's workout feels long Yes, cut it down a bit"
    out = tools.execute_tool("propose_plan_change", both, ctx)
    assert {op["session_id"] for op in out["ops"]} == {tomorrow}, out


def test_a_named_day_change_for_every_week_is_taken_as_asked(scenario):
    from app.coach import tools

    s: Scenario = scenario("steady_intermediate")
    tomorrow, later = _tomorrow_and_later(s)
    both = {"ops": _more_sets(s, tomorrow)["ops"] + _more_sets(s, later)["ops"]}
    out = tools.execute_tool("propose_plan_change", both,
                             _ctx(s, "Make tomorrow harder, and every week from now on"))
    assert out["ok"] and out["applicable"], out


def test_a_change_without_a_named_day_is_not_checked(scenario):
    from app.coach import tools

    s: Scenario = scenario("steady_intermediate")
    _, later = _tomorrow_and_later(s)
    out = tools.execute_tool("propose_plan_change", _more_sets(s, later),
                             _ctx(s, "A bit more volume please"))
    assert out["ok"] and out["applicable"], out


def test_extra_work_on_a_day_with_a_workout_goes_into_it(scenario):
    s: Scenario = scenario("steady_intermediate")
    tomorrow, _ = _tomorrow_and_later(s)
    out = s.coach_tool(
        "propose_plan_change",
        {"ops": [{"action": "add_session", "day": "tomorrow", "focus": "upper_body"}]},
        message="I'd like to extra upper body tomorrow",
    )
    note = " ".join(out.get("dropped") or [])
    assert tomorrow in note and "into that workout" in note, out
    assert "another day" in note  # …told not to send them there


def test_a_reshaped_session_does_not_keep_an_exercise_they_would_rather_skip(scenario):
    from app.coach import log_correction, tools

    s: Scenario = scenario("steady_intermediate")
    tomorrow, _ = _tomorrow_and_later(s)
    session = next(x for x in s.sessions(s.plan(_latest_plan(
        s.container.repo, SINGLE_USER_ID).id)) if x["id"] == tomorrow)
    disliked = session["prescriptions"][-1]["display_name"]
    log_correction.record_preference(s.container.repo, s.container.catalog, SINGLE_USER_ID,
                                     prefer=[], avoid=[disliked], reason="feels unstable")

    ctx = _ctx(s, "Push harder tomorrow")
    out = tools.execute_tool("propose_plan_change", _more_sets(s, tomorrow, skip=disliked), ctx)
    assert out["ok"] is False and out["disliked_kept"], out
    assert disliked in out["detail"]

    # Asked for by name, it stays.
    out = tools.execute_tool("propose_plan_change", _more_sets(s, tomorrow, skip=disliked),
                             _ctx(s, f"Push harder tomorrow, more {disliked.lower()} too"))
    assert out["ok"] and out["applicable"], out


def test_an_id_copied_with_a_typo_reaches_the_real_one(scenario):
    """Live evals 2026-12-03: the model sent "...288516dfd8b5" for "...288516afd8b5", and
    the change was refused as an unknown id. One character off a real id is that id."""
    from app.coach import tools

    s: Scenario = scenario("steady_intermediate")
    tomorrow, _ = _tomorrow_and_later(s)
    op = _more_sets(s, tomorrow)
    real = op["ops"][0]["prescription_id"]
    op["ops"][0]["prescription_id"] = real[:-3] + ("0" if real[-3] != "0" else "1") + real[-2:]
    out = tools.execute_tool("propose_plan_change", op, _ctx(s, "Make tomorrow harder"))
    assert out["ok"] and out["applicable"], out
    assert not any("unknown" in d for d in out["dropped"]), out
