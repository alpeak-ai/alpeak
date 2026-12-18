"""Journey — "my first workout tells me what to lift" (DESIGN.md §7 first workout, §9
calibration bridge; onboarding plan PR D).

- A new athlete (nothing connected, nothing logged) taps through onboarding and opens the
  first workout: every exercise says what to lift. A weighted lift with nothing measured
  gets a plain cue for choosing a weight from its reps in reserve ("Pick a weight you could
  lift 2 to 3 more times than the reps shown"); bodyweight moves say "Bodyweight"; holds
  say how long. Nothing the athlete reads says "RIR", "e1RM" or other app internals.
- "I know my weights": the usual weight × reps on the plan's main lifts are stored as the
  athlete's own word and set the starting weights of the workouts ahead. The plan's
  exercises, sets, reps and days don't change.
- The first logged workout (no effort entered, as most people log) sets the next
  workouts' weights, and the next workout says so once: "Weights set from your last
  workout". Sets logged after "I know my weights" win over it.
"""

from __future__ import annotations

import re

from .harness import Scenario

# Words the athlete never reads on the way from onboarding to the first workout.
INTERNAL = re.compile(
    r"\b(rir|rpe|e1rm|1rm|api key|server|trait|profile|llm|model|session|sessions|block|"
    r"blocks|deload|import job)\b",
    re.IGNORECASE,
)

TAPS: list[tuple[str, tuple[str, ...]]] = [
    ("goal", ("build_muscle",)),
    ("experience", ("new",)),
    ("activity", ("inactive",)),
    ("age", ("30_44",)),
    ("sex", ("unsaid",)),
    ("body", ("skip",)),
    ("days_per_week", ("3",)),
    ("training_days", ("monday", "wednesday", "friday")),
    ("session_minutes", ("60",)),
    ("equipment", ("full_gym",)),
    ("injuries", ("none",)),
]


def _new_athlete(s: Scenario) -> tuple[str, dict]:
    """Tap through onboarding (no model), which builds: (plan id, the reply)."""
    s.onboarding()
    for step, values in TAPS:
        built = s.tap(step, *values)  # the last answer builds the plan
    assert built["created_plan"] is True, built
    return built["plan_id"], built


def _open(plan: dict) -> list[dict]:
    from datetime import date

    today = date.today().isoformat()
    return sorted((x for b in plan["blocks"] for w in b["weeks"] for x in w["sessions"]
                   if x["status"] in ("planned", "synced") and x["date"] >= today),
                  key=lambda x: x["date"])


def _shape(plan: dict) -> list[tuple]:
    return [(x["date"], [(p["exercise_id"], p["sets"], p["rep_low"], p["rep_high"],
                          p["intensity_value"]) for p in x["prescriptions"]])
            for b in plan["blocks"] for w in b["weeks"] for x in w["sessions"]]


def _athlete_reads(session: dict) -> list[str]:
    """Everything the workout view shows about a workout."""
    out = [session.get("load_note") or ""]
    out += [w["text"] for w in session.get("why") or []]
    for p in session["prescriptions"]:
        out += [p["cue"], p.get("effort") or "", p.get("notes") or ""]
        out += [w["text"] for w in p.get("why") or []]
    return out


def _assert_plain(texts: list[str]) -> None:
    for text in texts:
        hit = INTERNAL.search(text)
        assert hit is None, f"internal word {hit.group(0)!r} in what the athlete reads: {text!r}"


def test_a_new_athletes_first_workout_says_what_to_lift_on_every_exercise(scenario):
    s: Scenario = scenario("steady_intermediate")  # nothing connected: no history at all
    plan_id, built = _new_athlete(s)
    first = _open(s.plan(plan_id))[0]

    assert first["prescriptions"]
    for p in first["prescriptions"]:
        ex = s.exercise(p["exercise_id"])
        assert p["cue"], f"{p['display_name']} shows nothing to lift"
        assert p["start_kg"] is None  # nothing measured, nothing declared
        timed = p["work_seconds"] is not None or (p["rep_low"] is None and p["rep_high"] is None)
        if timed:
            assert p["cue"].startswith(("Hold steady", "Pick a weight you can keep moving"))
        elif ex.equipment in (None, "body only"):
            assert p["cue"].startswith("Bodyweight")
            assert not p["needs_weight"]
        else:
            # A light first guess to try (load.first_guess.v1), with the effort to aim for;
            # still no starting weight, so "Set starting weights" stays on offer.
            n = int(p["intensity_value"])
            assert p["guess_kg"], p["display_name"]
            # Said the way it's picked up: one dumbbell or kettlebell, a pair, or a barbell
            # with the bar counted.
            kg = f"{p['guess_kg']:g}"
            weight = (rf"a {kg} kg {p['load_per']}" if p["one_implement"]
                      else rf"{kg} kg per {p['load_per']}" if p["load_per"]
                      else rf"{kg} kg(, bar included)?")
            assert re.fullmatch(rf"Try {weight} · stop when you could do {n} to {n + 1} more",
                                p["cue"]), p["cue"]
            assert p["needs_weight"]
        if p["intensity_type"] == "rir" and p["intensity_value"]:
            n = int(p["intensity_value"])
            assert p["effort"] == f"stop when you could do {n} to {n + 1} more"

    _assert_plain(_athlete_reads(first) + [built["reply"]]
                  + [q["label"] for q in built["quick_replies"]])


def test_i_know_my_weights_sets_the_starting_weights_and_keeps_the_plan(scenario):
    s: Scenario = scenario("steady_intermediate")
    plan_id, _ = _new_athlete(s)
    before = s.plan(plan_id)

    lifts = s.client.get("/weights").json()["lifts"]
    assert 1 <= len(lifts) <= 6
    assert all(x["source"] is None and x["start_kg"] is None for x in lifts)
    bench = next(x for x in lifts if "bench press" in x["display_name"].lower())

    r = s.client.post("/weights", json={"lifts": [
        {"exercise_id": bench["exercise_id"], "weight_kg": 60, "reps": 8}]})
    assert r.status_code == 200, r.text
    out = r.json()
    assert out["updated"] >= 1
    given = next(x for x in out["lifts"] if x["exercise_id"] == bench["exercise_id"])
    assert (given["weight_kg"], given["reps"], given["source"]) == (60, 8, "declared")

    after = s.plan(plan_id)
    assert _shape(after) == _shape(before), "same exercises, sets, reps, effort and days"
    benches = [p for x in _open(after) for p in x["prescriptions"]
               if p["exercise_id"] == bench["exercise_id"]]
    assert benches
    for p in benches:
        assert p["start_from"] == "declared"
        # 60 kg × 8 ≈ 75 kg best single; at the bottom of the range plus the reps in
        # reserve it starts a little under 60 kg, never above what was given.
        assert 45 <= p["start_kg"] <= 60, p["start_kg"]
        assert p["cue"].startswith(f"Start at {p['start_kg']:g} kg")
        assert not p["needs_weight"]
        assert any(w["rule"] == "load.e1rm_start.v1" and "told me" in w["text"]
                   for w in p["why"])
    # Only the lift given changed: the others still say how to pick a weight.
    others = [p for x in _open(after) for p in x["prescriptions"]
              if p["exercise_id"] != bench["exercise_id"] and p["needs_weight"]]
    assert others and all(p["start_kg"] is None for p in others)
    # Stored as the athlete's own word.
    t = s.trait(next(k for k in s.traits() if k.startswith("known_weight:")))
    assert t is not None and t["source"] == "declared"
    _assert_plain([w for x in _open(after) for w in _athlete_reads(x)])


def test_the_first_logged_workout_sets_the_next_weights_and_says_so_once(scenario):
    s: Scenario = scenario("steady_intermediate")
    plan_id, _ = _new_athlete(s)
    sessions = _open(s.plan(plan_id))
    first = sessions[0]
    weighted = [p for p in first["prescriptions"] if p["needs_weight"]]
    assert weighted

    # Logged by hand from the log sheet: sets, reps, weight; no effort entered.
    entries = [{"prescription_id": p["id"], "sets": p["sets"], "reps": p["rep_low"],
                "weight_kg": 40.0} for p in weighted]
    r = s.client.post(f"/plans/{plan_id}/sessions/{first['id']}/log", json={"entries": entries})
    assert r.status_code == 200, r.text

    plan = s.plan(plan_id)
    ahead = _open(plan)
    logged = {p["exercise_id"] for p in weighted}
    nxt_with = [x for x in ahead if any(p["exercise_id"] in logged for p in x["prescriptions"])]
    assert nxt_with, "a logged lift comes up again"
    for x in nxt_with:
        for p in x["prescriptions"]:
            if p["exercise_id"] in logged and p["intensity_type"] == "rir":
                assert p["start_from"] == "last_workout", p
                assert p["start_kg"] and 30 <= p["start_kg"] <= 50, p["start_kg"]
    # Said once, on the next workout with a weight set from the log, and nowhere else.
    notes = [x["id"] for b in plan["blocks"] for w in b["weeks"] for x in w["sessions"]
             if x.get("load_note")]
    assert notes == [nxt_with[0]["id"]]
    assert nxt_with[0]["load_note"] == "Weights set from your last workout"

    # The next log moves the weights again, but the note isn't repeated.
    second = nxt_with[0]
    entries = [{"prescription_id": p["id"], "sets": p["sets"], "reps": p["rep_high"] or 10,
                "weight_kg": p["start_kg"] or 40.0}
               for p in second["prescriptions"] if p["start_kg"] or p["needs_weight"]]
    r = s.client.post(f"/plans/{plan_id}/sessions/{second['id']}/log", json={"entries": entries})
    assert r.status_code == 200, r.text
    plan = s.plan(plan_id)
    assert not any(x.get("load_note") for x in _open(plan))


def test_sets_logged_after_i_know_my_weights_win_over_it(scenario):
    s: Scenario = scenario("steady_intermediate")
    plan_id, _ = _new_athlete(s)
    first = _open(s.plan(plan_id))[0]
    lift = next(p for p in first["prescriptions"] if p["needs_weight"])
    r = s.client.post("/weights", json={"lifts": [
        {"exercise_id": lift["exercise_id"], "weight_kg": 100, "reps": 5}]})
    assert r.status_code == 200, r.text
    declared = next(p for p in _open(s.plan(plan_id))[0]["prescriptions"]
                    if p["id"] == lift["id"])
    assert declared["start_from"] == "declared" and declared["start_kg"] >= 70

    # The real workout was lighter: the next workouts start from it.
    r = s.client.post(f"/plans/{plan_id}/sessions/{first['id']}/log", json={"entries": [
        {"prescription_id": lift["id"], "sets": 3, "reps": lift["rep_low"], "weight_kg": 40}]})
    assert r.status_code == 200, r.text
    later = [p for x in _open(s.plan(plan_id)) for p in x["prescriptions"]
             if p["exercise_id"] == lift["exercise_id"] and p["intensity_type"] == "rir"]
    assert later
    assert all(p["start_from"] == "last_workout" and p["start_kg"] < 60 for p in later)


def test_known_weights_refuses_nonsense(scenario):
    s: Scenario = scenario("steady_intermediate")
    assert s.client.get("/weights").json() == {"lifts": [], "updated": 0}
    assert s.client.post("/weights", json={"lifts": [
        {"exercise_id": "barbell_bench_press", "weight_kg": 60, "reps": 8}]}).status_code == 404
    _new_athlete(s)
    for bad in ({"exercise_id": "barbell_bench_press", "weight_kg": 0, "reps": 8},
                {"exercise_id": "barbell_bench_press", "weight_kg": 60, "reps": 0},
                {"exercise_id": "barbell_bench_press", "weight_kg": 60, "reps": 31},
                {"exercise_id": "no_such_lift", "weight_kg": 60, "reps": 8}):
        assert s.client.post("/weights", json={"lifts": [bad]}).status_code == 422, bad
    assert not any(k.startswith("known_weight:") for k in s.traits())


def test_deleting_the_log_takes_back_the_weights_it_set(scenario):
    s: Scenario = scenario("steady_intermediate")
    plan_id, _ = _new_athlete(s)
    before = s.plan(plan_id)
    first = _open(before)[0]
    weighted = [p for p in first["prescriptions"] if p["needs_weight"]]
    r = s.client.post(f"/plans/{plan_id}/sessions/{first['id']}/log", json={"entries": [
        {"prescription_id": p["id"], "sets": p["sets"], "reps": p["rep_high"] or 12,
         "weight_kg": 30} for p in weighted]})
    assert r.status_code == 200, r.text
    assert any(p["start_from"] == "last_workout"
               for x in _open(s.plan(plan_id)) for p in x["prescriptions"])

    assert s.client.delete(f"/plans/{plan_id}/sessions/{first['id']}/log").status_code == 200
    after = s.plan(plan_id)
    ahead = [x for x in _open(after) if x["id"] != first["id"]]
    assert not any(p["start_kg"] or p["start_from"] for x in ahead for p in x["prescriptions"])
    assert not any(x.get("load_note") for x in _open(after))
