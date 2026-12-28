"""Journey — "I've updated the proposal" always comes with a card (DESIGN.md §7, §8).

The live failure on 0.9.0 (Mistral): with a two-session proposal still on screen, the
athlete wrote "I prefer dumbells or machines over barbells. And I also prefer a time-based
core routine at the end of the workout…". The coach answered "I've updated the proposal to
use dumbbells/machines only…", listed revised Thursday/Saturday sessions and ended with
"Nothing changes until you tap Apply", but no Proposed change card came with it: no
propose_plan_change succeeded that turn, so there was nothing to apply. The equipment
preference wasn't kept anywhere the planner or the coach's exercise search reads either.

Now:
- when the model's reading says the athlete asked for a change and no card came, the
  model gets one more round to propose it (app/coach/reply_guard.py `ASKED_NUDGE`);
- the proposal on screen stays addressable after a background write to the plan (a Garmin
  pull or a logged workout bumps the version), so a revision has the ids it needs;
- "I prefer dumbbells or machines over barbells" is a declared, lasting
  preferred_equipment trait that the planner and find_exercises pick first.

Whether the model then *uses* the extra round well is LLM behaviour (live eval layer);
what the server does with the reply is not.
"""

from __future__ import annotations

from datetime import timedelta

from app import clock
from app.coach import reply_guard, session_edit
from app.coach.heard import Heard
from app.coach.pending_proposal import extra_sessions
from app.coach.profile import ProfileService
from app.coach.profile_refiner import ProfileRefiner
from app.models import Plan
from app.models.user import SINGLE_USER_ID

from .harness import Scenario

STATED_MESSAGE = (
    "I prefer dumbells or machines over barbells. And I also prefer a time-based core "
    "routine at the end of the workout with a few different exercises for like 8-10 mins"
)

def _user(s: Scenario):
    return s.container.repo.get_user_model(SINGLE_USER_ID)


def test_a_card_that_cant_be_applied_says_why_in_plain_words():
    """Live run 2026-11-28: the card failed a safety check, and the coach still wrote "Tap
    **Apply** on the card". A card that can't be applied is never shown; the coach reads
    why only in plain words (`blocked_why`), and the fixed reply says the same."""
    from app import i18n
    from app.coach.safety import Issue
    from app.coach.tools import for_model

    issue = Issue("Week 2: glutes has 26 hard sets (> 24/wk ceiling).", "weekly",
                  muscle="glutes")
    from app.coach import plan_fix

    out = {"applicable": False, "new_issues": [issue],
           "blocked_why": plan_fix.blocked_words([issue])}
    honest = reply_guard.blocked_reply(out)
    assert honest == ("I can't make that change as it is: it would mean more work in one "
                      "week for your glutes than they can recover from. Tell me what matters "
                      "most to you here and I'll find another way.")
    assert "Apply" not in honest
    # The checks' own words never reach the model, so they never reach the athlete.
    seen = for_model("propose_plan_change", {**out, "ok": True, "ops": []})
    assert "new_issues" not in seen and seen["blocked_why"] == out["blocked_why"]
    with i18n.use("fr"):
        out["blocked_why"] = plan_fix.blocked_words([issue])
        assert reply_guard.blocked_reply(out) == (
            "Je ne peux pas faire ce changement tel quel : cela reviendrait à donner à tes "
            "muscles (fessiers) plus de travail dans la semaine qu’ils ne peuvent en "
            "récupérer. Dis-moi ce qui compte le plus pour toi ici, et je trouverai une "
            "autre solution.")


def test_the_proposal_on_screen_survives_a_background_write_to_the_plan(scenario):
    s: Scenario = scenario("upper_body_gym_goer")
    s.connect_garmin()
    s.declare_intake()
    plan = s.build_plan(starts_in_weeks=2)
    today = clock.today()
    first = s.coach_tool("propose_plan_change", {"ops": [
        {"action": "add_session", "date": (today + timedelta(days=1)).isoformat()},
        {"action": "add_session", "date": (today + timedelta(days=3)).isoformat()},
    ]})
    assert first["applicable"] and len(first["ops"]) == 2, first
    thursday = first["ops"][0]["new_session"]

    # A workout from yesterday gets logged (a Garmin pull writes the plan the same way):
    # the plan's version moves while the card is still on screen.
    logged = s.coach_tool("log_extra_workout", {
        "day": "yesterday", "exercises": [{"name": "Dumbbell Bench Press", "sets": 3, "reps": 10}],
    })
    assert logged["ok"], logged
    moved = s.plan(plan["id"])
    assert moved["version"] > plan["version"]

    # The card's sessions are still the ones the coach can address.
    current = Plan.model_validate(moved)
    assert [op.new_session.id for op in extra_sessions(_user(s), current)] == [
        op["new_session"]["id"] for op in first["ops"]
    ]
    # So a reshape of the proposed Thursday comes back as a revised card on the new version.
    target = thursday["prescriptions"][-1]
    revised = s.coach_tool("propose_plan_change", {"ops": [
        {"action": "swap", "session_id": thursday["id"], "prescription_id": target["id"]},
    ]})
    assert revised["ok"] and revised["applicable"] and revised["revised"], revised
    assert revised["expected_version"] == moved["version"]
    assert s.apply(plan["id"], revised).status_code == 200
    assert (_user(s).pending_proposal or {}).get("applied_at"), "only the applied note is left"


def test_dumbbells_or_machines_over_barbells_is_a_lasting_preference(scenario):
    s: Scenario = scenario("upper_body_gym_goer")
    s.declare_intake(equipment=["barbell", "dumbbell", "machine", "cable"])
    # The barbell isn't what they prefer, it's what they prefer it *over*.
    refiner = ProfileRefiner(ProfileService(s.container.repo))
    refiner.record_heard([Heard(kind="like", quote=STATED_MESSAGE,
                                equipment="dumbbells or machines over barbells")],
                         STATED_MESSAGE, SINGLE_USER_ID)

    trait = s.trait("preferred_equipment")
    assert trait is not None and trait["value"] == ["dumbbell", "machine"]
    assert trait["source"] == "declared", "stated outright: not an inference to confirm"
    assert "preferred_equipment" not in {t["key"] for t in s.profile().get("to_confirm", [])}
    assert s.planning_inputs()["preferred_equipment"] == ["dumbbell", "machine"]

    # The planner picks them first wherever a pattern has them (first, not only: the rest of
    # the week mixes in the other equipment, tests/test_week_variety.py)…
    plan = s.build_plan()
    picked = [
        s.exercise(p["exercise_id"]).equipment for p in s.sessions(plan)[0]["prescriptions"]
    ]
    assert "barbell" not in picked, picked

    # …and so does the coach's exercise search.
    screen = session_edit.Screen.for_user(
        _user(s), inputs=ProfileService(s.container.repo).get_planning_inputs(SINGLE_USER_ID)
    )
    found = session_edit.find_exercises(s.container.catalog, screen, pattern="horizontal_push")
    assert found and found[0]["equipment"] in ("dumbbell", "machine"), found[:3]

    # A later change of mind replaces it.
    refiner.record_heard([Heard(kind="like", equipment="cables")],
                         "Actually I prefer cables now", SINGLE_USER_ID)
    assert s.value("preferred_equipment") == ["cable"]
