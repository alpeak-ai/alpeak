"""Journey — "The coach knows me in fixed categories, and never means never" (DESIGN.md §5
structured profile, §9 calibration bridge, §10 planner).

The athlete connects Garmin and answers intake; the profile reads back in fixed categories
with each value's source. They put things on their never-lists and pick a gym preset on the
You screen; the next plan, the coach's exercise search and every swap respect it, and a
preference stays a preference.
"""

from __future__ import annotations

from app.coach import session_edit
from app.coach.profile import ProfileService
from app.models import SINGLE_USER_ID

from .harness import Scenario


def _names(s: Scenario, plan: dict) -> list[str]:
    return [p["display_name"] for sess in s.sessions(plan) for p in sess["prescriptions"]]


def _equipment(s: Scenario, plan: dict) -> set[str | None]:
    return {
        s.exercise(p["exercise_id"]).equipment
        for sess in s.sessions(plan) for p in sess["prescriptions"]
    }


def _declare(s: Scenario, key: str, value) -> dict:
    r = s.client.post("/profile/traits", json={"key": key, "value": value})
    assert r.status_code == 200, r.text
    return r.json()


def test_profile_reads_back_in_fixed_categories_with_sources(scenario):
    s: Scenario = scenario("upper_body_gym_goer")
    s.declare_intake()
    s.connect_garmin()

    sp = s.profile()["structured"]

    assert sp["goals"]["primary"] == {
        "value": "get stronger", "source": "declared", "trait_key": "goal", "confidence": 1.0,
    }
    assert sp["equipment"]["available"]["source"] == "declared"
    assert sp["equipment"]["preset"]["value"] == "custom"  # full gym minus kettlebells
    # Never told the coach their days: the schedule comes from the watch.
    assert sp["schedule"]["training_days"]["source"] == "measured"
    assert set(sp["schedule"]["training_days"]["value"]) == {"Tuesday", "Thursday", "Saturday"}
    # Comfort zone = what they did again and again in the last 6 months.
    comfort = sp["exercises"]["comfort_zone"]
    assert comfort["source"] == "measured"
    assert {"Dumbbell Bench Press", "Lat Pulldown"} <= set(comfort["value"])
    assert sp["history"]["weekly_sets_by_pattern"]["source"] == "measured"
    # Nobody chose a coaching style: moderate by default, and it says so.
    for dial in ("push", "novelty", "explanation"):
        assert sp["coaching_style"][dial] == {
            "value": "moderate", "source": "default", "trait_key": sp["coaching_style"][dial][
                "trait_key"], "confidence": None,
        }
    assert sp["exercises"]["never"]["source"] == "unknown"
    assert "body.age" in sp["unknown"]


def test_never_equipment_keeps_it_out_of_the_plan_and_the_coachs_picks(scenario):
    s: Scenario = scenario("steady_intermediate")  # a barbell lifter
    s.declare_intake()
    s.connect_garmin()
    _declare(s, "never_equipment", ["barbell"])

    sp = s.profile()["structured"]
    assert sp["equipment"]["never"]["value"] == ["barbell"]
    assert s.planning_inputs()["never_equipment"] == ["barbell"]

    plan = s.build_plan()
    assert "barbell" not in _equipment(s, plan), _names(s, plan)
    assert len(s.sessions(plan)[0]["prescriptions"]) >= 3  # still a full session

    # The coach's search and screen refuse it too, even when asked by name.
    repo = s.container.repo
    user = repo.get_user_model(SINGLE_USER_ID)
    inputs = ProfileService(repo).get_planning_inputs(SINGLE_USER_ID)
    screen = session_edit.Screen.for_user(user, inputs=inputs)
    squat = session_edit.resolve_name(s.container.catalog, "Barbell Back Squat")
    assert squat is not None
    assert "never" in (screen.why_not(squat) or "")
    found = session_edit.find_exercises(s.container.catalog, screen, pattern="squat", limit=20)
    assert found and all(f["equipment"] != "barbell" for f in found)


def test_never_exercise_rules_out_every_variation(scenario):
    s: Scenario = scenario("steady_intermediate")
    s.declare_intake()
    s.connect_garmin()
    _declare(s, "never_exercises", ["squats"])

    plan = s.build_plan()
    assert not [n for n in _names(s, plan) if "squat" in n.lower()], _names(s, plan)


def test_a_preference_is_not_a_never(scenario):
    s: Scenario = scenario("steady_intermediate")
    s.declare_intake()
    s.connect_garmin()
    _declare(s, "preferred_equipment", "dumbbells or machines over barbells")

    sp = s.profile()["structured"]
    assert sp["equipment"]["preferred"]["value"] == ["dumbbell", "machine"]
    assert sp["equipment"]["never"]["source"] == "unknown"
    assert s.planning_inputs()["never_equipment"] == []


def test_gym_preset_sets_what_the_planner_can_use(scenario):
    s: Scenario = scenario("steady_intermediate")
    s.declare_intake()
    s.connect_garmin()
    _declare(s, "equipment_preset", "Dumbbells only")

    sp = s.profile()["structured"]
    assert sp["equipment"]["preset"]["value"] == "dumbbells_only"
    assert sp["equipment"]["available"]["value"] == ["dumbbell", "body only"]

    plan = s.build_plan()
    assert _equipment(s, plan) <= {"dumbbell", "body only", None}, _names(s, plan)


def test_coaching_style_takes_only_known_levels(scenario):
    s: Scenario = scenario("steady_intermediate")
    s.declare_intake()

    assert _declare(s, "coaching_push", "high")["value"] == "high"
    assert s.profile()["structured"]["coaching_style"]["push"]["source"] == "declared"
    r = s.client.post("/profile/traits", json={"key": "novelty_appetite", "value": "banana"})
    assert r.status_code == 422
    r = s.client.post("/profile/traits", json={"key": "equipment_preset", "value": "spaceship"})
    assert r.status_code == 422
