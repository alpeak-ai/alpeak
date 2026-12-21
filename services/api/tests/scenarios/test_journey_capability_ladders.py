"""Journey — "The coach knows what I can do, move by move" (DESIGN.md §5 capability model).

The coach used to gate hard skills on one word: an intermediate could be handed a one-arm
chin-up, a beginner who does ten strict pull-ups could not get a weighted one. Now the
athlete's Garmin history puts them on a rung of each movement family's ladder; the plan,
the coach's exercise search and every pick stay at or below it, with one deliberate,
flagged stretch; what they say ("I can do 10 pull-ups") wins over the data; and two rungs
up needs them to ask.
"""

from __future__ import annotations

from app.coach import capability

from .harness import Scenario


def _stretches(s: Scenario, plan: dict) -> set[str]:
    return {p["display_name"] for sess in s.sessions(plan) for p in sess["prescriptions"]
            if (p.get("notes") or "").startswith("A step harder than")}


def _gaps(s: Scenario, plan: dict) -> dict[str, int]:
    inputs = s.planning_inputs()
    levels = capability.levels_for(inputs["capabilities"], "intermediate")
    out = {}
    for sess in s.sessions(plan):
        for p in sess["prescriptions"]:
            v = capability.judge(s.exercise(p["exercise_id"]), levels)
            if v.placed:
                out[p["display_name"]] = v.gap
    return out


def test_garmin_history_puts_them_on_a_rung_and_the_plan_stretches_once(scenario):
    s: Scenario = scenario("steady_intermediate")  # 4x8 bodyweight pull-ups for 40 weeks
    s.declare_intake()
    s.connect_garmin()

    rungs = s.profile()["structured"]["capabilities"]["rungs"]
    assert rungs["source"] == "measured"
    pull = rungs["value"]["vertical_pull"]
    assert (pull["rung_name"], pull["best_reps"], pull["ready"]) == ("pull-up", 8, True)
    assert rungs["value"]["squat"]["rung_name"] == "barbell back squat"
    unknown = s.profile()["structured"]["capabilities"]["unknown_families"]["value"]
    assert "dip" in unknown and "vertical pull" not in unknown

    plan = s.build_plan()
    # Moderate push: exactly one stretch this block, in the family they own, flagged.
    assert _stretches(s, plan) == {"Weighted Pull Ups"}
    gaps = _gaps(s, plan)
    assert gaps["Weighted Pull Ups"] == 1
    assert all(g <= 0 for name, g in gaps.items() if name != "Weighted Pull Ups"), gaps

    # The coach's search never offers what's two rungs up; one up comes flagged.
    found = s.coach_tool("find_exercises", {"pattern": "vertical_pull", "limit": 30})
    names = {f["exercise"]: f for f in found["exercises"]}
    assert "One Arm Chin-Up" not in names and "Muscle Up" not in names
    assert names["Weighted Pull Ups"]["stretch"].startswith("one rung above their pull-up")


def test_two_rungs_up_only_when_they_ask_and_never_three(scenario):
    s: Scenario = scenario("steady_intermediate")
    s.declare_intake()
    s.connect_garmin()
    plan = s.build_plan()
    session = s.sessions(plan)[0]

    def add(name: str, words: str = "") -> dict:
        # The coach says which exercises they asked for by name (`asked_for`).
        return s.coach_tool("propose_plan_change", {"ops": [{
            "action": "add_exercise", "session_id": session["id"],
            "exercises": [{"exercise": name, "sets": 3, "rep_low": 3, "rep_high": 5}],
        }], "asked_for": [name] if words else []}, message=words)

    out = add("Muscle Up")
    assert not out["applicable"] or "Muscle Up" not in str(out["ops"])
    assert any("only if they ask" in d for d in out["dropped"]), out["dropped"]

    asked = add("Muscle Up", "I'd love to start working on a muscle up")
    assert asked["applicable"], asked
    assert any("they asked" in n for n in asked["stretches"]), asked

    far = add("One Arm Chin-Up", "give me one arm chin ups")
    assert any("too far" in d for d in far["dropped"]), far["dropped"]


def test_what_they_say_wins_and_push_low_means_no_stretch(scenario):
    s: Scenario = scenario("home_dumbbell_beginner")  # no pulling history at all
    s.declare_intake()
    s.connect_garmin()
    assert "vertical pull" in s.profile()["structured"]["capabilities"][
        "unknown_families"]["value"]

    # The coach asked how many pull-ups they can do; the answer is recorded as theirs.
    from app.coach.heard import Heard

    said = "I can do 10 pull-ups, my door frame has a bar"
    s.container.orchestrator.profile_refiner.record_heard(
        [Heard(kind="can_do", quote=said, exercise="pull-ups", reps=10)], said)
    rungs = s.profile()["structured"]["capabilities"]["rungs"]["value"]
    assert rungs["vertical_pull"]["source"] == "declared"
    assert rungs["vertical_pull"]["rung_name"] == "pull-up"
    assert s.planning_inputs()["capabilities"]["vertical_pull"] == {
        "rung": 3, "source": "declared", "ready": True}

    found = s.coach_tool("find_exercises", {"pattern": "vertical_pull", "limit": 30})
    names = {f["exercise"] for f in found["exercises"]}
    assert "Pull-Up" in names and "One Arm Chin-Up" not in names

    r = s.client.post("/profile/traits", json={"key": "coaching_push", "value": "low"})
    assert r.status_code == 200, r.text
    assert s.planning_inputs()["coaching_push"] == "low"
    plan = s.build_plan()
    assert _stretches(s, plan) == set()
