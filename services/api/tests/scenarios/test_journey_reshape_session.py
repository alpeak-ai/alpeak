"""Journey — "a bit more focus on arms and shoulders" (DESIGN.md §7 short loop, §8 chat spine).

The live failure on 0.6.1: the coach had proposed two extra full-body sessions (Thu, Sat)
and the athlete asked for "a bit more focus on arms and shoulders". The coach swapped a
barbell bench for a dumbbell bench, a push-up for a dumbbell bench and a seated press for
a cable press: no arm or shoulder volume added, and the same bench on both days.

That was the tools, not the ask: the coach could only swap one exercise for a like-for-like
one, nudge RIR, skip, move or add a server-built session. It couldn't add or remove an
exercise ("remove" quietly eased it), couldn't change sets or reps, never saw sets, reps or
weekly volume in the plan it read (and that plan reached it cut off past 4,000 characters).

Now the coach says what a session should be (set_exercises: keep / add / drop / re-dose,
optionally for the rest of the block), and the server screens and validates it.
"""

from __future__ import annotations

import json
from datetime import timedelta

from app import clock
from app.coach import tools
from app.coach.orchestrator import TOOL_RESULT_MAX_CHARS, _schedule_reply
from app.models import Plan
from app.models.user import SINGLE_USER_ID

from .harness import Scenario


def _names(s: Scenario, muscle: str, n: int = 2) -> list[str]:
    found = s.coach_tool("find_exercises", {"muscle": muscle, "limit": 10})
    assert found["ok"] and found["exercises"], found
    return [e["exercise"] for e in found["exercises"][:n]]


def _sets_for(s: Scenario, prescriptions: list[dict], muscle: str) -> int:
    return sum(
        p["sets"] for p in prescriptions
        if muscle in (s.exercise(p["exercise_id"]).primary_muscles or [])
    )


def _setup(s: Scenario, **plan_kw) -> dict:
    s.connect_garmin()
    s.declare_intake()
    return s.build_plan(**plan_kw)


def test_more_arms_and_shoulders_on_a_proposed_session_adds_direct_work(scenario):
    s: Scenario = scenario("steady_intermediate")
    plan = _setup(s, starts_in_weeks=2)
    today = clock.today()
    first = s.coach_tool("propose_plan_change", {"ops": [
        {"action": "add_session", "date": (today + timedelta(days=1)).isoformat()},
        {"action": "add_session", "date": (today + timedelta(days=3)).isoformat()},
    ]})
    assert first["applicable"], first
    thursday = first["ops"][0]["new_session"]
    old = thursday["prescriptions"]

    # The coach sees doses and weekly sets per muscle, not just names.
    seen = s.coach_tool("get_plan", {})
    (pending,) = [x for x in seen["upcoming"]["sessions"] if x["session_id"] == thursday["id"]]
    assert all("×" in p["dose"] for p in pending["prescriptions"])
    assert seen["upcoming"]["hard_sets_per_muscle_by_week"]
    assert seen["upcoming"]["limits"]["max_hard_sets_per_muscle_per_week"] == 22

    # "More arms and shoulders": keep the first three lifts, drop the rest, add a curl, a
    # triceps extension and a lateral raise, and an extra set on the first lift.
    curl, = _names(s, "biceps", 1)
    triceps, = _names(s, "triceps", 1)
    delts, = _names(s, "shoulders", 1)
    revised = s.coach_tool("propose_plan_change", {"ops": [{
        "action": "set_exercises", "session_id": thursday["id"],
        "exercises": [
            {"prescription_id": old[0]["id"], "sets": old[0]["sets"] + 1},
            {"prescription_id": old[1]["id"]},
            {"prescription_id": old[2]["id"]},
            {"exercise": delts, "sets": 3, "rep_low": 12, "rep_high": 15},
            {"exercise": curl, "sets": 3, "rep_low": 10, "rep_high": 12, "superset": "a"},
            {"exercise": triceps, "sets": 3, "rep_low": 10, "rep_high": 12, "superset": "a"},
        ],
    }]})
    assert revised["ok"] and revised["applicable"], revised
    assert revised["dropped"] == []
    assert [op["op"] for op in revised["ops"]] == ["add_session", "add_session"]
    new = revised["ops"][0]["new_session"]["prescriptions"]
    names = [p["display_name"] for p in new]
    assert names[:3] == [p["display_name"] for p in old[:3]]
    assert names[3:] == [delts, curl, triceps]
    assert new[0]["id"] == old[0]["id"] and new[0]["sets"] == old[0]["sets"] + 1
    assert new[4]["superset_group"] == new[5]["superset_group"] == "A"
    assert all(p["rest_seconds"] for p in new), "rests are re-derived"
    for muscle in ("biceps", "triceps", "shoulders"):
        assert _sets_for(s, new, muscle) > _sets_for(s, old, muscle), muscle
    revision = revised["revised"][0]
    assert "added" in revision and curl in revision and "removed" in revision

    reply = _schedule_reply(revised, [])
    assert reply.startswith("Done: ") and curl in reply and "Apply" not in reply

    assert s.apply(plan["id"], revised).status_code == 200
    (applied,) = [x for x in s.sessions(s.plan(plan["id"])) if x["id"] == thursday["id"]]
    assert [p["display_name"] for p in applied["prescriptions"]] == names
    assert s.report(plan["id"])["issues"] == []


def test_reshaping_a_plan_session_for_the_rest_of_the_block(scenario):
    s: Scenario = scenario("steady_intermediate")
    plan = _setup(s, weeks=4)
    sessions = [x for x in s.sessions(plan) if x["date"] >= clock.today().isoformat()]
    target = sessions[0]
    template = [p["exercise_id"] for p in target["prescriptions"]]
    twins = [
        x for x in sessions[1:] if [p["exercise_id"] for p in x["prescriptions"]] == template
    ]
    assert twins, "the planner repeats each day of the program every week"
    curl, = _names(s, "biceps", 1)
    last = target["prescriptions"][-1]

    out = s.coach_tool("propose_plan_change", {"ops": [{
        "action": "add_exercise", "session_id": target["id"], "apply_to": "rest_of_block",
        "exercises": [{"exercise": curl, "sets": 3, "rep_low": 10, "rep_high": 12}],
    }, {
        "action": "remove", "prescription_id": last["id"], "apply_to": "rest_of_block",
    }]})
    assert out["applicable"], out
    assert out["dropped"] == []
    by_session = {op["session_id"]: op for op in out["ops"]}
    assert set(by_session) == {target["id"], *(x["id"] for x in twins)}
    assert all(op["op"] == "set_exercises" for op in out["ops"])
    mine = by_session[target["id"]]["new_prescriptions"]
    assert curl in [p["display_name"] for p in mine]
    assert last["display_name"] not in [p["display_name"] for p in mine]
    assert "added" in by_session[target["id"]]["rationale"]

    weeks = s.weeks(plan)
    deload_ids = {x["id"] for w in weeks if w["is_deload"] for x in w["sessions"]}
    for twin in twins:
        new = by_session[twin["id"]]["new_prescriptions"]
        names = [p["display_name"] for p in new]
        assert curl in names and last["display_name"] not in names
        kept = {p["id"] for p in twin["prescriptions"]} & {p["id"] for p in new}
        assert len(kept) == len(twin["prescriptions"]) - 1, "a kept lift keeps its id"
        if twin["id"] in deload_ids:
            assert next(p for p in new if p["display_name"] == curl)["sets"] == 2

    assert s.apply(plan["id"], out).status_code == 200
    after = {x["id"]: x for x in s.sessions(s.plan(plan["id"]))}
    for sid in by_session:
        assert curl in [p["display_name"] for p in after[sid]["prescriptions"]]
    assert s.report(plan["id"])["issues"] == []


def test_an_exercise_listed_as_a_bare_name_still_makes_a_card(scenario):
    """Live run 2026-11-27: Mistral listed one exercise of a set_exercises op as a bare
    string ("Dumbbell Lateral Raise") instead of an object, and the whole proposal failed
    validation: no card, "Sorry, I couldn't turn that into a change". A bare name now means
    that exercise; the name of one already in the session keeps its slot."""
    s: Scenario = scenario("steady_intermediate")
    plan = _setup(s, weeks=4)
    target = next(x for x in s.sessions(plan) if x["date"] >= clock.today().isoformat())
    first, second, *rest = target["prescriptions"]
    have = {p["display_name"] for p in target["prescriptions"]}
    delts = next(n for n in _names(s, "shoulders", 10) if n not in have)

    out = s.coach_tool("propose_plan_change", {"ops": [{
        "action": "set_exercises", "session_id": target["id"],
        "exercises": [
            {"prescription_id": first["id"]}, second["display_name"],
            *({"prescription_id": p["id"]} for p in rest), delts,
        ],
    }]})
    assert out["applicable"], {k: v for k, v in out.items() if k != "ops"}
    new = out["ops"][0]["new_prescriptions"]
    names = [p["display_name"] for p in new]
    assert names[:2] == [first["display_name"], second["display_name"]]
    assert delts in names
    assert new[1]["id"] == second["id"], "a bare name of a kept lift keeps its slot"


def test_an_entry_without_an_exercise_is_explained_not_a_crash(scenario):
    """Live run 2026-11-28: one set_exercises entry carried only numbers (no
    prescription_id, no exercise) and the tool crashed. Now it's left out with a note."""
    s: Scenario = scenario("steady_intermediate")
    plan = _setup(s, weeks=4)
    target = next(x for x in s.sessions(plan) if x["date"] >= clock.today().isoformat())
    out = s.coach_tool("propose_plan_change", {"ops": [{
        "action": "set_exercises", "session_id": target["id"],
        "exercises": [{"prescription_id": p["id"]} for p in target["prescriptions"]]
        + [{"work_seconds": 60, "sets": 3, "superset": "C"}],
    }]})
    assert out["ok"], out
    assert any("neither prescription_id nor exercise" in d for d in out["dropped"]), out


def test_what_the_coach_picks_is_screened_and_explained(scenario):
    s: Scenario = scenario("home_dumbbell_beginner")
    plan = _setup(s, weeks=4)
    target = next(x for x in s.sessions(plan) if x["date"] >= clock.today().isoformat())
    first = target["prescriptions"][0]

    out = s.coach_tool("propose_plan_change", {"ops": [{
        "action": "add_exercise", "session_id": target["id"],
        "exercises": [
            {"exercise": "Cable Crossover"},   # no cable at home
            {"exercise": "Zorblax Wiggle"},  # not a real exercise
            {"exercise": _names(s, "biceps", 1)[0], "sets": 15},  # clamped to the cap
        ],
    }, {
        "action": "adjust", "prescription_id": first["id"], "rep_low": 8, "rep_high": 10,
    }]})
    assert out["applicable"], out
    dropped = " | ".join(out["dropped"])
    assert "Cable Crossover" in dropped and "equipment" in dropped
    assert "Zorblax Wiggle" in dropped and "catalog" in dropped
    assert "15 sets" in dropped
    (op,) = out["ops"]
    new = {p["id"]: p for p in op["new_prescriptions"]}
    assert (new[first["id"]]["rep_low"], new[first["id"]]["rep_high"]) == (8, 10)
    assert max(p["sets"] for p in op["new_prescriptions"]) <= 10


def test_a_swap_the_coach_names_is_never_silently_replaced(scenario):
    s: Scenario = scenario("home_dumbbell_beginner")
    plan = _setup(s, weeks=4)
    target = next(x for x in s.sessions(plan) if x["date"] >= clock.today().isoformat())
    out = s.coach_tool("propose_plan_change", {"ops": [{
        "action": "swap", "prescription_id": target["prescriptions"][0]["id"],
        "swap_to": "Cable Crossover",
    }]})
    assert out["ops"] == []
    assert "Cable Crossover" in out["dropped"][0] and "equipment" in out["dropped"][0]


def test_an_unsafe_reshape_comes_back_as_a_version_that_works(scenario):
    """30 sets of curls in one go is over the weekly limit for biceps: the card is the same
    change with fewer sets (app/coach/plan_fix.py), says so in plain words, and the coach
    still reads what the checks refused (never a blocked card)."""
    s: Scenario = scenario("steady_intermediate")
    plan = _setup(s, weeks=4)
    target = next(x for x in s.sessions(plan) if x["date"] >= clock.today().isoformat())
    curls = _names(s, "biceps", 3)
    out = s.coach_tool("propose_plan_change", {"ops": [{
        "action": "add_exercise", "session_id": target["id"],
        "exercises": [{"exercise": n, "sets": 10} for n in curls],
    }]})
    assert out["ok"] and out["applicable"], out.get("new_issues")
    assert any("biceps" in i for i in out["refused_as_asked"]), out["refused_as_asked"]
    assert out["adjusted"].startswith("The full version would mean more work in one week "
                                      "for your biceps than they can recover from, so I've "
                                      "used fewer sets: ")
    (op,) = out["ops"]
    added = [p for p in op["new_prescriptions"] if p["display_name"] in curls]
    assert len(added) == 3 and sum(p["sets"] for p in added) < 30
    assert all(p["sets"] >= 2 for p in added)

    # What goes back to the model: the verdict and the change in lines, within budget.
    fed = json.dumps(tools.for_model("propose_plan_change", out), default=str)
    assert len(fed) < TOOL_RESULT_MAX_CHARS
    back = json.loads(fed)
    assert back["adjusted"] and back["changes"] and "ops" not in back
    assert "refused_as_asked" not in back and "new_issues" not in back  # plain words only
    assert s.plan(plan["id"])["version"] == plan["version"]


def test_get_plan_fits_the_budget_and_shows_any_week_on_request(scenario):
    from app.coach.orchestrator import TOOL_RESULT_MAX_CHARS_BY_TOOL

    s: Scenario = scenario("steady_intermediate")
    _setup(s, weeks=6)
    seen = s.coach_tool("get_plan", {})
    assert len(json.dumps(seen, default=str)) < TOOL_RESULT_MAX_CHARS_BY_TOOL["get_plan"]
    up = seen["upcoming"]
    assert up["sessions"] and up["later_sessions"]
    week = up["later_sessions"][-1]["week"]
    one = s.coach_tool("get_plan", {"week": week})
    assert {x["week"] for x in one["upcoming"]["sessions"]} == {week}
    assert all("dose" in p for x in one["upcoming"]["sessions"] for p in x["prescriptions"])


def test_the_coach_can_build_the_extra_session_it_wants(scenario):
    s: Scenario = scenario("steady_intermediate")
    plan = _setup(s, starts_in_weeks=2)
    picks = _names(s, "shoulders", 2) + _names(s, "biceps", 1) + _names(s, "triceps", 1)
    out = s.coach_tool("propose_plan_change", {"ops": [{
        "action": "add_session", "day": "tomorrow",
        "exercises": [{"exercise": n} for n in picks],
    }]})
    assert out["applicable"] and out["dropped"] == [], out
    session = out["ops"][0]["new_session"]
    assert [p["display_name"] for p in session["prescriptions"]] == picks
    assert session["focus"] == "upper_body" and session["ad_hoc"]
    assert all(p["sets"] and p["rest_seconds"] for p in session["prescriptions"])
    assert s.apply(plan["id"], out).status_code == 200
    user = s.container.repo.get_user_model(SINGLE_USER_ID)
    assert (user.pending_proposal or {}).get("applied_at"), "only the applied note is left"
    assert Plan.model_validate(s.plan(plan["id"])).version == plan["version"] + 1
