"""Journey — the first plan is checked against what the athlete asked for (plan doc "Coach
that acts on everything athletes say", PR 5).

"I'd love a short core finisher at the end" in setup used to get a plan with no finisher
and a ready message that never mentioned it. Now one model call reads the built plan and
the setup words and proposes changes; code screens and validates each one, applies what
passes, and the ready message lists it (product decision, 2026-11-28: applied automatically).

What the model proposes is LLM behaviour (tests/integration, the `tailored_*` evals). Here
is what code does with a proposal: a good change is applied and listed, a change that
fails a check is dropped without touching the plan, and the count is capped.
"""

from __future__ import annotations

from datetime import date

from app import clock
from app.coach import tailoring
from app.coach.orchestrator import _plan_ready
from app.models import SINGLE_USER_ID, ChatMessage, ChatRole

from .harness import Scenario


def _ctx(s: Scenario, plan: dict, words: str = ""):
    c = s.container
    user = c.repo.get_user_model(SINGLE_USER_ID)
    return user, tailoring.context(c.repo, c.catalog, c.memory, user, "main",
                                   plan["id"], words)


def _first(s: Scenario, plan: dict) -> dict:
    today = clock.today().isoformat()
    return next(x for x in s.sessions(plan) if x["date"] >= today)


FINISHER = [
    {"exercise": n, "work_seconds": 60, "rest_seconds": 30, "superset": "C", "sets": 3}
    for n in ("Lying Leg Raise", "Russian Twist", "Plank")
]


def _reply(*changes: tuple[str, dict]) -> tailoring.TailorReply:
    return tailoring.TailorReply.model_validate(
        {"changes": [{"why": why, "op": op} for why, op in changes]})


def test_a_change_that_passes_is_applied_and_listed(scenario):
    s: Scenario = scenario("steady_intermediate")
    s.declare_intake()
    plan = s.build_plan()
    session = _first(s, plan)
    user, ctx = _ctx(s, plan, "I'd love a short core finisher at the end of my workouts")
    stored = s.container.repo.get_plan(plan["id"])
    assert stored is not None
    out = tailoring.apply_changes(ctx, s.container.repo, s.container.catalog, user, stored,
                                  _reply(("Added a 3-round core finisher.", {
                                      "action": "add_exercise", "session_id": session["id"],
                                      "exercises": FINISHER, "apply_to": "rest_of_block"})))
    day = date.fromisoformat(session["date"]).strftime("%A")
    assert len(out.lines) == 1
    assert out.lines[0].startswith(f"from **{day}** on: Added a 3-round core finisher")
    after = s.plan(plan["id"])
    mine = next(x for x in s.sessions(after) if x["id"] == session["id"])
    assert [p["display_name"] for p in mine["prescriptions"][-3:]] == [
        "Lying Leg Raise", "Russian Twist", "Plank"]
    assert after["version"] > plan["version"]
    assert s.report(plan["id"])["issues"] == []
    # Nothing waits on a card: the change is in the plan.
    assert not s.container.repo.get_user_model(SINGLE_USER_ID).pending_proposal

    ready = _plan_ready(out.plan, False, out.lines)
    assert "I also shaped it to what you asked for:" in ready
    assert f"- from **{day}** on: Added a 3-round core finisher" in ready


def test_a_change_makes_room_for_itself_and_says_what_it_replaced(scenario):
    """Nobody asked for a longer workout (time.session_window.v1): a change that would run
    past the athlete's length takes out an accessory to stay within it, never the main
    lift or what it adds, and the line says what it replaced (arm work added on every day
    of a 30-minute plan made each workout 36-40 minutes)."""
    from app.coach import session_length

    s: Scenario = scenario("steady_intermediate")
    s.declare_intake()
    plan = s.build_plan()
    session = _first(s, plan)
    user, ctx = _ctx(s, plan, "I'd love a short core finisher at the end of my workouts")
    stored = s.container.repo.get_plan(plan["id"])
    assert stored is not None
    window = user.session_minutes
    assert session["estimated_minutes"] + 8 > window  # the finisher can't just fit
    out = tailoring.apply_changes(ctx, s.container.repo, s.container.catalog, user, stored,
                                  _reply(("Added a 3-round core finisher.", {
                                      "action": "add_exercise", "session_id": session["id"],
                                      "exercises": FINISHER, "apply_to": "rest_of_block"})))
    assert len(out.lines) == 1 and "(in place of " in out.lines[0], out.lines
    replaced = out.lines[0].split("(in place of ")[1].split(",")[0]
    after = s.plan(plan["id"])
    mine = next(x for x in s.sessions(after) if x["id"] == session["id"])
    names = [p["display_name"] for p in mine["prescriptions"]]
    assert replaced not in names
    assert names[0] == session["prescriptions"][0]["display_name"]  # the main lift stays
    assert names[-3:] == ["Lying Leg Raise", "Russian Twist", "Plank"]
    assert not session_length.is_over(mine["estimated_minutes"], window)


def test_a_change_that_fails_a_check_is_dropped_and_the_plan_is_untouched(scenario):
    """A change the server can't make (an exercise that isn't in the catalog, an id that
    isn't in the plan) never reaches the plan."""
    s: Scenario = scenario("steady_intermediate")
    s.declare_intake()
    plan = s.build_plan()
    session = _first(s, plan)
    first = session["prescriptions"][0]
    user, ctx = _ctx(s, plan)
    stored = s.container.repo.get_plan(plan["id"])
    assert stored is not None
    out = tailoring.apply_changes(ctx, s.container.repo, s.container.catalog, user, stored,
                                  _reply(
        ("Easier.", {"action": "ease", "session_id": session["id"],
                     "prescription_id": first["id"] + "-made-up"}),
        ("A made-up exercise.", {"action": "add_exercise", "session_id": session["id"],
                                 "exercises": [{"exercise": "Moon Squat"}]}),
    ))
    assert out.lines == []
    assert s.plan(plan["id"])["version"] == plan["version"], "nothing applied"


def test_at_most_three_changes(scenario):
    s: Scenario = scenario("steady_intermediate")
    s.declare_intake()
    plan = s.build_plan()
    sessions = [x for x in s.sessions(plan) if x["date"] >= clock.today().isoformat()]
    user, ctx = _ctx(s, plan)
    stored = s.container.repo.get_plan(plan["id"])
    assert stored is not None
    changes = [(f"Easier {i}.", {"action": "ease", "session_id": x["id"],
                                 "prescription_id": x["prescriptions"][0]["id"]})
               for i, x in enumerate(sessions[:5])]
    out = tailoring.apply_changes(ctx, s.container.repo, s.container.catalog, user, stored,
                                  _reply(*changes))
    assert len(out.lines) == tailoring.MAX_CHANGES


def test_the_lines_carry_no_markup_or_instructions(scenario):
    """The model writes `why`; code cleans it like a coach note before the athlete sees it."""
    s: Scenario = scenario("steady_intermediate")
    s.declare_intake()
    plan = s.build_plan()
    session = _first(s, plan)
    user, ctx = _ctx(s, plan)
    stored = s.container.repo.get_plan(plan["id"])
    assert stored is not None
    out = tailoring.apply_changes(ctx, s.container.repo, s.container.catalog, user, stored,
                                  _reply(("<b>Easier</b> first lift", {
                                      "action": "ease", "session_id": session["id"],
                                      "prescription_id": session["prescriptions"][0]["id"]})))
    assert out.lines == [], "applied, but a line with markup isn't shown"


def test_no_model_means_the_planners_plan(scenario):
    """Keyless (as in every test here): the pass is skipped and the build goes on."""
    s: Scenario = scenario("steady_intermediate")
    s.declare_intake()
    plan = s.build_plan()
    c = s.container
    user = c.repo.get_user_model(SINGLE_USER_ID)
    c.memory.append_episodic(ChatMessage(conversation_id="main", role=ChatRole.user,
                                         content="I'd love a core finisher"))
    stored = c.repo.get_plan(plan["id"])
    assert stored is not None
    out = tailoring.tailor(gateway=c.gateway, repo=c.repo,
                           catalog=c.catalog, memory=c.memory, user=user,
                           conversation_id="main", plan=stored)
    assert out.lines == [] and out.plan.version == plan["version"]
