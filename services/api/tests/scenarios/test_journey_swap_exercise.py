"""Journey: "I don't want this exercise" (one-tap swap in the app).

The athlete taps an exercise, says why, and picks what instead from a short list: "not for
me" swaps it in every workout still to do and no plan picks it again; "just this workout"
changes only that workout. The list is the planner's: same movement, inside their equipment
and level, not already in the workout.
"""

from __future__ import annotations

from .harness import Scenario


def _path(plan: dict, session: dict, presc: dict) -> str:
    return f"/plans/{plan['id']}/sessions/{session['id']}/prescriptions/{presc['id']}/swap"


def _repeated(s: Scenario, plan: dict) -> tuple[dict, dict, list[dict]]:
    """A workout to do and an exercise in it that comes back in later workouts."""
    todo = [x for x in s.sessions(plan) if x["status"] == "planned"]
    for session in todo:
        for p in session["prescriptions"]:
            again = [x for x in todo if x["id"] != session["id"]
                     and any(q["exercise_id"] == p["exercise_id"] for q in x["prescriptions"])]
            if again:
                return session, p, again
    raise AssertionError("no exercise comes back in the plan")


def test_not_for_me_swaps_it_everywhere_and_it_never_comes_back(scenario):
    s: Scenario = scenario("steady_intermediate")
    s.declare_intake()
    plan = s.build_plan()
    session, presc, again = _repeated(s, plan)
    r = s.client.get(_path(plan, session, presc))
    assert r.status_code == 200, r.text
    options = r.json()["options"]
    assert 1 <= len(options) <= 4
    old = s.exercise(presc["exercise_id"])
    in_workout = {p["exercise_id"] for p in session["prescriptions"]}
    for o in options:
        ex = s.exercise(o["exercise_id"])
        assert ex.movement_pattern == old.movement_pattern and ex.mechanic == old.mechanic
        assert o["exercise_id"] not in in_workout

    pick = options[0]["exercise_id"]
    r = s.client.post(_path(plan, session, presc), json={"exercise_id": pick, "reason": "not_for_me"})
    assert r.status_code == 200, r.text
    out = r.json()
    assert old.name in out["message"] and "from now on" in out["message"] and "come back" in out["message"]
    after = {x["id"]: x for x in s.sessions(out["plan"])}
    for x in [session, *again]:
        ids = [p["exercise_id"] for p in after[x["id"]]["prescriptions"]]
        assert old.id not in ids and pick in ids
    # Remembered: the next programme doesn't pick it.
    assert old.name.lower() in {d.lower() for d in _dislikes(s)}
    nxt = s.build_plan()
    assert old.id not in {p["exercise_id"] for x in s.sessions(nxt) for p in x["prescriptions"]}


def _dislikes(s: Scenario) -> list[str]:
    from app.auth import SINGLE_USER_ID

    return s.container.repo.get_user_model(SINGLE_USER_ID).dislikes


def test_just_this_workout_changes_only_that_one(scenario):
    s: Scenario = scenario("steady_intermediate")
    s.declare_intake()
    plan = s.build_plan()
    session, presc, again = _repeated(s, plan)
    pick = s.client.get(_path(plan, session, presc)).json()["options"][0]["exercise_id"]
    r = s.client.post(_path(plan, session, presc), json={"exercise_id": pick, "reason": "this_workout"})
    assert r.status_code == 200, r.text
    after = {x["id"]: x for x in s.sessions(r.json()["plan"])}
    assert pick in [p["exercise_id"] for p in after[session["id"]]["prescriptions"]]
    for x in again:
        assert presc["exercise_id"] in [p["exercise_id"] for p in after[x["id"]]["prescriptions"]]
    assert s.exercise(presc["exercise_id"]).name not in _dislikes(s)


def test_only_a_listed_exercise_can_be_swapped_in(scenario):
    s: Scenario = scenario("steady_intermediate")
    s.declare_intake()
    plan = s.build_plan()
    session, presc, _ = _repeated(s, plan)
    r = s.client.post(_path(plan, session, presc),
                      json={"exercise_id": "barbell_deadlift", "reason": "this_workout"})
    assert r.status_code == 422
    assert s.client.get(f"/plans/nope/sessions/{session['id']}/prescriptions/x/swap").status_code == 404


def test_the_new_exercise_does_not_keep_the_old_weight(scenario):
    """A barbell squat at 80 kg swapped for leg extensions used to keep 80 kg. The new
    exercise starts from what is known of it, or else from the first guess its option
    showed."""
    s: Scenario = scenario("steady_intermediate")
    s.declare_intake()
    plan = s.build_plan()
    lift = s.client.get("/weights").json()["lifts"][0]
    r = s.client.post("/weights", json={"lifts": [
        {"exercise_id": lift["exercise_id"], "weight_kg": 80, "reps": 5}]})
    assert r.status_code == 200, r.text
    plan = s.plan(plan["id"])
    todo = [x for x in s.sessions(plan) if x["status"] == "planned"]
    session, presc = next((x, p) for x in todo for p in x["prescriptions"]
                          if p["exercise_id"] == lift["exercise_id"] and p.get("start_kg"))
    options = s.client.get(_path(plan, session, presc)).json()["options"]
    weighted = [o for o in options if o["weighted"]]
    assert weighted, options
    pick = weighted[0]
    r = s.client.post(_path(plan, session, presc),
                      json={"exercise_id": pick["exercise_id"], "reason": "this_workout"})
    assert r.status_code == 200, r.text
    after = next(x for x in s.sessions(r.json()["plan"]) if x["id"] == session["id"])
    new = next(p for p in after["prescriptions"] if p["id"] == presc["id"])
    assert new["exercise_id"] == pick["exercise_id"]
    # Only the old lift's weight was given: nothing is known of the new one.
    assert new.get("start_kg") is None and new.get("start_from") is None, new
    assert new.get("guess_kg") == pick["guess_kg"]
    assert not any(w.get("rule") == "load.e1rm_start.v1" for w in new.get("why", []))


def _with_leg_curl(s: Scenario) -> tuple[dict, dict, dict]:
    """A plan whose next workout to do holds a Seated Leg Curl."""
    from app.auth import SINGLE_USER_ID

    repo = s.container.repo
    built = s.build_plan()
    plan = repo.get_plan(built["id"])
    session = next(x for x in plan.all_sessions() if x.status.value == "planned")
    presc = session.prescriptions[-1]
    presc.exercise_id, presc.display_name = "seated_leg_curl", "Seated Leg Curl"
    repo.save_plan(plan)
    user = repo.get_user_model(SINGLE_USER_ID)
    user.equipment = sorted({e.equipment for e in s.container.catalog.all() if e.equipment})
    repo.save_user_model(user)
    return {"id": plan.id}, {"id": session.id}, {"id": presc.id}


def test_an_empty_swap_list_says_which_of_their_limits_empties_it(scenario):
    """2026-12-18: Seated Leg Curl said "No close swap for this one." When something of the
    athlete's own empties the list, the sheet says what, in plain words: here an injury
    that keeps every hamstring exercise out, then exercises they said they'd rather not
    do. With options, there is no reason."""
    from app.auth import SINGLE_USER_ID

    s: Scenario = scenario("steady_intermediate")
    s.declare_intake()
    path = _path(*_with_leg_curl(s))
    out = s.client.get(path).json()
    assert out["options"] and out["none_reason"] is None

    repo = s.container.repo
    user = repo.get_user_model(SINGLE_USER_ID)
    user.injuries = ["sore hip"]
    repo.save_user_model(user)
    out = s.client.get(path).json()
    assert out["options"] == [] and out["none_reason"] == \
        "The other options don't suit your injury."

    user.injuries = []
    for _ in range(40):  # say no to each option in turn until none is left
        options = s.client.get(path).json()["options"]
        if not options:
            break
        user.dislikes += [o["display_name"] for o in options]
        repo.save_user_model(user)
    out = s.client.get(path).json()
    assert out["options"] == [] and out["none_reason"] == \
        "The other options are ones you'd rather not do."
    fr = s.client.get(path, headers={"Accept-Language": "fr"}).json()
    assert fr["none_reason"] == "Les autres exercices sont ceux que tu préfères éviter."
