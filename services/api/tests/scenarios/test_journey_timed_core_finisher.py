"""Journey — "add a timed core finisher: 1 min leg raises, 30 s pause, 1 min Russian twist,
30 s pause, 1 min plank" (DESIGN.md §7 short loop, §10 rest, Garmin push).

On 0.9.0 the coach could only say sets × reps: anything without reps became a 40 s
"hold", rests were always re-derived (60 s for core), supersets were pairs, so the best
it could do was write "Core: 8-10 min (time-based)" as a placeholder. Now an exercise can
be timed (`work_seconds`), carry the pause the coach stated (`rest_seconds`), and any run
of exercises sharing a superset letter is a circuit done in rounds. The session time, the
proposal card, the watch workout and the import all follow it.
"""

from __future__ import annotations

from datetime import date

import pytest

from .harness import Scenario

CIRCUIT = [
    ("Lying Leg Raise", "LYING_STRAIGHT_LEG_RAISE"),
    ("Russian Twist", "RUSSIAN_TWIST"),
    ("Plank", "PLANK"),
]


def _setup(s: Scenario) -> tuple[dict, dict]:
    s.connect_garmin()
    s.declare_intake()
    plan = s.build_plan()
    today = date.today().isoformat()
    session = next(x for x in s.sessions(plan) if x["date"] >= today)
    return plan, session


def _finisher(session: dict, *, rounds: int = 3, pause: int = 30) -> dict:
    return {
        "action": "add_exercise", "session_id": session["id"],
        "exercises": [
            {"exercise": name, "work_seconds": 60, "rest_seconds": pause,
             "superset": "C", "sets": rounds}
            for name, _ in CIRCUIT
        ],
    }


def test_the_coach_adds_a_timed_core_circuit(scenario):
    s: Scenario = scenario("steady_intermediate")
    plan, session = _setup(s)

    out = s.coach_tool("propose_plan_change", {"ops": [_finisher(session)]})
    assert out["ok"] and out["applicable"], out
    assert out["dropped"] == []
    (op,) = out["ops"]
    new = op["new_prescriptions"]
    core = new[-3:]
    assert [p["display_name"] for p in core] == [n for n, _ in CIRCUIT]
    for p in core:
        assert p["work_seconds"] == 60
        assert p["rep_low"] is None and p["rep_high"] is None
        assert p["intensity_type"] not in ("rir", "rpe"), "a time target, not RIR"
        assert p["superset_group"] == "C" and p["sets"] == 3
    # the stated 30 s pause sits between the exercises of a round and between rounds
    assert [p["rest_after_seconds"] for p in core[:-1]] == [30, 30]
    assert core[-1]["rest_seconds"] == 30
    assert core[-1]["rest_after_seconds"] is None, "the finisher ends the session"
    # the card says it in the athlete's words
    assert "Lying Leg Raise (3×60s, rest 30s)" in op["rationale"]

    # The coach reads it back as timed work, not reps.
    seen = s.coach_tool("get_plan", {})
    (mine,) = [x for x in seen["upcoming"]["sessions"] if x["session_id"] == session["id"]]
    assert mine["prescriptions"]  # not yet applied: still the old session
    assert s.apply(plan["id"], out).status_code == 200
    seen = s.coach_tool("get_plan", {})
    (mine,) = [x for x in seen["upcoming"]["sessions"] if x["session_id"] == session["id"]]
    doses = [p["dose"] for p in mine["prescriptions"][-3:]]
    assert doses == ["3×60s, rest 30s"] * 3
    assert all(p.get("superset") == "C" for p in mine["prescriptions"][-3:])

    applied = next(x for x in s.sessions(s.plan(plan["id"])) if x["id"] == session["id"])
    # 3 rounds × (3 × 60 s + 2 × 30 s) + 2 × 30 s between rounds = 13 min, plus the
    # transition into the finisher
    grew = applied["estimated_minutes"] - session["estimated_minutes"]
    assert 13 <= grew <= 16, grew
    assert s.report(plan["id"])["issues"] == []


def test_a_finisher_plank_replaces_the_shorter_plank_already_planned(scenario):
    """Live run 2026-11-28: on a 75-min plan (90 now that the warm-up counts) the next workout already ends its superset
    with a 3×40 s plank. The coach added the finisher, the server answered "Plank is
    already in that session" and dropped the athlete's 1 min plank, so the card showed
    leg raises and twists only. Now the plank moves into the finisher with the athlete's
    dose, and the finisher's letter never merges with the superset it lands next to."""
    s: Scenario = scenario("steady_intermediate")
    s.connect_garmin()
    s.declare_intake(session_minutes=90)
    plan = s.build_plan()
    today = date.today().isoformat()
    session = next(x for x in s.sessions(plan) if x["date"] >= today)
    (old_plank,) = [p for p in session["prescriptions"] if p["display_name"] == "Plank"]
    assert old_plank["work_seconds"] == 40 and old_plank["superset_group"]

    finisher = _finisher(session)
    for e in finisher["exercises"]:
        e["superset"] = old_plank["superset_group"]  # the model reuses the letter
    out = s.coach_tool("propose_plan_change", {"ops": [finisher]})
    assert out["ok"] and out["applicable"], out
    (op,) = out["ops"]
    new = op["new_prescriptions"]
    assert [p["display_name"] for p in new].count("Plank") == 1
    core = new[-3:]
    assert [p["display_name"] for p in core] == [n for n, _ in CIRCUIT]
    assert all(p["work_seconds"] == 60 and p["sets"] == 3 for p in core)
    assert len({p["superset_group"] for p in core}) == 1
    assert core[-1]["id"] == old_plank["id"], "the plank keeps its slot id"
    before = new[-4]
    assert before["superset_group"] != core[0]["superset_group"], "no merged circuit"
    assert s.apply(plan["id"], out).status_code == 200
    assert s.report(plan["id"])["issues"] == []


def test_a_full_session_list_with_the_old_plank_and_the_finisher_plank(scenario):
    """Live run 2026-11-28 (second shape): the coach rewrote the whole session, keeping
    the planned 40 s plank by its id and adding the finisher with a 1 min plank. The
    server kept the first plank and dropped the athlete's. The one with the new dose wins
    now, in the finisher."""
    s: Scenario = scenario("steady_intermediate")
    s.connect_garmin()
    s.declare_intake(session_minutes=90)
    plan = s.build_plan()
    today = date.today().isoformat()
    session = next(x for x in s.sessions(plan) if x["date"] >= today)
    (old_plank,) = [p for p in session["prescriptions"] if p["display_name"] == "Plank"]

    keep = [{"prescription_id": p["id"]} for p in session["prescriptions"]]
    finisher = [{"exercise": name, "work_seconds": 60, "rest_seconds": 30,
                 "superset": "C", "sets": 3} for name, _ in CIRCUIT]
    out = s.coach_tool("propose_plan_change", {"ops": [{
        "action": "set_exercises", "session_id": session["id"],
        "exercises": keep + finisher,
    }]})
    assert out["ok"] and out["applicable"], out
    new = out["ops"][0]["new_prescriptions"]
    assert [p["display_name"] for p in new].count("Plank") == 1
    core = new[-3:]
    assert [p["display_name"] for p in core] == [n for n, _ in CIRCUIT]
    assert all(p["work_seconds"] == 60 and p["superset_group"] == "C" for p in core)
    assert core[-1]["id"] == old_plank["id"]
    assert s.apply(plan["id"], out).status_code == 200
    assert s.report(plan["id"])["issues"] == []


def test_a_finisher_written_as_the_whole_session_is_added_at_the_end(scenario):
    """Live run 2026-11-30: the coach sent the finisher as set_exercises with only the
    three timed exercises. That list replaces the session, so the workout lost all its
    loaded work, the week after looked like a jump, the card couldn't be applied and the
    reply made up a reason. A list of only new timed work goes at the end instead."""
    s: Scenario = scenario("steady_intermediate")
    s.connect_garmin()
    s.declare_intake(session_minutes=90)
    plan = s.build_plan()
    today = date.today().isoformat()
    session = next(x for x in s.sessions(plan) if x["date"] >= today)
    loaded = [p["id"] for p in session["prescriptions"] if not p["work_seconds"]]
    assert loaded

    out = s.coach_tool("propose_plan_change", {"ops": [_finisher(session) | {
        "action": "set_exercises"}]})
    assert out["ok"] and out["applicable"], out
    (op,) = out["ops"]
    new = op["new_prescriptions"]
    assert [p["id"] for p in new if not p["work_seconds"]] == loaded, "the workout stays"
    core = new[-3:]
    assert [p["display_name"] for p in core] == [n for n, _ in CIRCUIT]
    assert all(p["work_seconds"] == 60 and p["sets"] == 3 for p in core)
    assert s.apply(plan["id"], out).status_code == 200
    assert s.report(plan["id"])["issues"] == []


def test_a_real_rewrite_with_set_exercises_still_replaces_the_list(scenario):
    """Keeping one exercise, or one untimed entry, is a real rewrite: not an add."""
    s: Scenario = scenario("steady_intermediate")
    _, session = _setup(s)
    first = session["prescriptions"][0]
    out = s.coach_tool("propose_plan_change", {"ops": [{
        "action": "set_exercises", "session_id": session["id"],
        "exercises": [{"prescription_id": first["id"]},
                      {"exercise": "Plank", "work_seconds": 60, "sets": 3}],
    }]})
    assert out["ok"], out
    names = [p["display_name"] for p in out["ops"][0]["new_prescriptions"]]
    assert names == [first["display_name"], "Plank"], names


def test_the_watch_gets_timed_steps_and_rounds(scenario):
    s: Scenario = scenario("steady_intermediate")
    plan, session = _setup(s)
    out = s.coach_tool("propose_plan_change", {"ops": [_finisher(session)]})
    assert s.apply(plan["id"], out).status_code == 200
    session = next(x for x in s.sessions(s.plan(plan["id"])) if x["id"] == session["id"])

    workout = s.garmin_preview(plan["id"], session)
    steps = workout["workoutSegments"][0]["workoutSteps"]
    circuit = steps[-1]
    assert circuit["type"] == "RepeatGroupDTO"
    assert circuit["numberOfIterations"] == 3
    assert circuit["skipLastRestStep"] is True
    kinds = [
        (c["stepType"]["stepTypeKey"], c["endCondition"]["conditionTypeKey"],
         int(c["endConditionValue"]), c.get("exerciseName"))
        for c in circuit["workoutSteps"]
    ]
    assert kinds == [
        ("interval", "time", 60, CIRCUIT[0][1]),
        ("rest", "time", 30, None),
        ("interval", "time", 60, CIRCUIT[1][1]),
        ("rest", "time", 30, None),
        ("interval", "time", 60, CIRCUIT[2][1]),
        ("rest", "time", 30, None),  # between rounds, skipped after the last one
    ]
    # The watch gets the working part; the warm-up isn't pushed yet.
    assert workout["estimatedDurationInSecs"] == pytest.approx(
        session["estimated_minutes"] * 60 - session["warm_up_seconds"], abs=60
    )

    # Done on the watch and imported: each interval comes back with how long it lasted.
    s.train_on_watch(session, workout)
    day = date.fromisoformat(session["date"])
    report = s.import_from_garmin(plan["id"], day, day)
    assert report["matched_sessions"] == 1, report
    done = next(x for x in s.sessions(s.plan(plan["id"])) if x["id"] == session["id"])
    for p in done["prescriptions"][-3:]:
        assert [a["duration_seconds"] for a in p["actuals"]] == [60, 60, 60], p


def test_timing_carries_over_and_can_be_retuned(scenario):
    s: Scenario = scenario("steady_intermediate")
    plan, session = _setup(s)
    op = _finisher(session) | {"apply_to": "rest_of_block"}
    out = s.coach_tool("propose_plan_change", {"ops": [op]})
    assert out["applicable"], out
    assert len(out["ops"]) > 1, "the same finisher goes to the later sessions"
    for o in out["ops"]:
        core = o["new_prescriptions"][-3:]
        assert all(p["work_seconds"] == 60 for p in core), o["rationale"]
        assert [p["rest_after_seconds"] for p in core[:-1]] == [30, 30]
    assert s.apply(plan["id"], out).status_code == 200

    # "Make the plank 90 s and skip the pause after the twist"
    applied = next(x for x in s.sessions(s.plan(plan["id"])) if x["id"] == session["id"])
    twist, plank = applied["prescriptions"][-2:]
    out = s.coach_tool("propose_plan_change", {"ops": [
        {"action": "adjust", "prescription_id": plank["id"], "work_seconds": 90},
        {"action": "adjust", "prescription_id": twist["id"], "rest_seconds": 0},
    ]})
    assert out["applicable"], out
    (o,) = out["ops"]
    twist, plank = o["new_prescriptions"][-2:]
    assert plank["work_seconds"] == 90 and twist["rest_after_seconds"] == 0
    assert "Plank 3×60s, rest 30s → 3×90s, rest 30s" in o["rationale"]

    # Back to reps clears the timing.
    out = s.coach_tool("propose_plan_change", {"ops": [
        {"action": "adjust", "prescription_id": plank["id"], "rep_low": 10, "rep_high": 12},
    ]}, athlete_words="Make the plank 10 to 12 reps instead")
    (o,) = out["ops"]
    assert o["new_prescriptions"][-1]["work_seconds"] is None
    assert o["new_prescriptions"][-1]["rep_low"] == 10


ASK = ("Add a core finisher at the end of my next workout: 1 min leg raises, 30s pause, "
       "1 min russian twist, 30s pause, 1 min plank, 3 rounds")


def test_a_named_step_the_workout_already_has_moves_into_the_finisher(scenario):
    """Live runs 2026-11-28: the coach added leg raises and twists only, because the
    workout already had a 40 s plank, and kept doing so after the tool result and an extra
    round told it. The athlete listed a 1 min plank in the finisher, so code moves the
    workout's plank into it at the finisher's dose."""
    s: Scenario = scenario("steady_intermediate")
    s.connect_garmin()
    s.declare_intake(session_minutes=90)
    plan = s.build_plan()
    today = date.today().isoformat()
    session = next(x for x in s.sessions(plan) if x["date"] >= today)
    assert any(p["display_name"] == "Plank" for p in session["prescriptions"])

    finisher = _finisher(session)
    finisher["exercises"] = finisher["exercises"][:2]  # no plank
    out = s.coach_tool("propose_plan_change", {"ops": [finisher]}, message=ASK)
    assert out["ok"] and out["applicable"], out
    assert "named_but_unchanged" not in out
    (op,) = out["ops"]
    new = op["new_prescriptions"]
    assert [p["display_name"] for p in new[-3:]] == [n for n, _ in CIRCUIT]
    assert [p["display_name"] for p in new].count("Plank") == 1
    for p in new[-3:]:
        assert (p["work_seconds"], p["sets"], p["superset_group"]) == (60, 3, "C")
    assert [p["rest_after_seconds"] for p in new[-3:-1]] == [30, 30]
    assert new[-1]["rest_seconds"] == 30 and new[-1]["rest_after_seconds"] is None
    assert "moved Plank into it (3×60s)" in op["rationale"]

    # Not named in this message: nothing is moved into the finisher.
    out = s.coach_tool("propose_plan_change", {"ops": [finisher]},
                       message="Add 1 min leg raises and 1 min russian twists, 3 rounds")
    (op,) = out["ops"]
    assert op["new_prescriptions"][-1]["display_name"] == "Russian Twist"
    assert "moved" not in op["rationale"]


def test_an_ordinary_add_is_not_second_guessed(scenario):
    """Only a timed block is checked: "add curls after my bench" leaves bench alone."""
    s: Scenario = scenario("steady_intermediate")
    _, session = _setup(s)
    named = session["prescriptions"][0]["display_name"]
    out = s.coach_tool("propose_plan_change", {"ops": [{
        "action": "add_exercise", "session_id": session["id"],
        "exercises": [{"exercise": "Dumbbell Bicep Curl", "sets": 3}],
    }]}, message=f"add some curls after the {named}")
    assert out["ok"] and "named_but_unchanged" not in out, out


@pytest.mark.parametrize("nth", [0, 1, 2, 3, 4])
def test_a_finisher_fits_any_upcoming_workout(scenario, nth):
    """Live run 2026-11-28: a finisher on a week-2 workout came back not applicable
    ("abdominals jumps 9→15 sets from week 1 to 2"), and the coach still told the athlete
    to tap Apply. Timed core work isn't the loaded overload the week-to-week cap guards."""
    s: Scenario = scenario("steady_intermediate")
    plan, _ = _setup(s)
    today = date.today().isoformat()
    session = [x for x in s.sessions(plan) if x["date"] >= today][nth]
    out = s.coach_tool("propose_plan_change", {"ops": [_finisher(session)]})
    assert out["ok"] and out["applicable"], out
