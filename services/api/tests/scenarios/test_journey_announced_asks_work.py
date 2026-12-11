"""Journey: what a "New in Alpeak" card asks for works.

An announcement's button can send a message to the coach (`Announcement.starter`,
app/news.py). The stretching card sent "I'd like a few stretches at the end of my workouts."
and the coach answered "Sorry, I couldn't turn that into a change to your plan": it had no
way to add stretches in the middle of a programme, and its exercise search skipped every
stretch. Every coach ask an announcement sends must have a change the coach can make;
every other announcement must open a screen that exists.
"""

from __future__ import annotations

from datetime import date

import pytest

from app import news
from app.coach import mobility, stretch_edit, tools
from app.coach.orchestrator import _latest_plan
from app.models import SINGLE_USER_ID

from .harness import Scenario
from .test_journey_named_day_edit import _ctx

#: The change the coach makes for each announced coach ask (the model picks it in chat;
#: the live eval cases in the maintainers' evals check that it does).
_COACH_CHANGE = {
    "stretching": {"ops": [{"action": "stretches", "stretches": "end_of_workouts"}],
                   "scope": "block"},
}
_ROUTES = {"/today", "/plan", "/coach", "/profile", "/settings"}


def _to_do(s: Scenario):
    plan = _latest_plan(s.container.repo, SINGLE_USER_ID)
    assert plan is not None
    return stretch_edit.workouts_to_do(plan, date.today())


def _stretch_ids(session) -> list[str]:
    return [p.exercise_id for p in session.prescriptions
            if p.exercise_id in mobility.stretch_ids()]


def test_every_announcement_opens_a_screen_or_asks_something_the_coach_can_do():
    for a in news.ANNOUNCEMENTS:
        if a.starter:
            assert a.route == "/coach", a.id
            assert a.id in _COACH_CHANGE or a.id in _LATER, (
                f"{a.id}: its coach ask has no change the coach can make")
        else:
            assert a.route.split("?")[0] in _ROUTES, (a.id, a.route)


#: Announced asks the programme takes from the next one on (the card says so).
_LATER = {"hard_efforts"}


@pytest.mark.parametrize("persona", ["steady_intermediate", "home_light_kit", "upper_body_gym_goer"])
def test_the_stretching_ask_adds_stretches_to_every_workout_left(scenario, persona):
    s: Scenario = scenario(persona)
    s.declare_intake()
    s.build_plan()
    a = next(a for a in news.ANNOUNCEMENTS if a.id == "stretching")
    out = tools.execute_tool("propose_plan_change", _COACH_CHANGE["stretching"],
                             _ctx(s, str(a.starter)))
    assert out["ok"] and out["applicable"], out
    assert not out["dropped"], out["dropped"]
    from app.coach import change_commit
    from app.coach.schemas import AdaptPreviewOut

    preview = AdaptPreviewOut(**{k: v for k, v in out.items() if k in AdaptPreviewOut.model_fields})
    saved = change_commit.commit(s.container.repo, s.container.catalog, SINGLE_USER_ID, preview)
    assert saved is not None and saved.applied
    user = s.container.repo.get_user_model(SINGLE_USER_ID)
    for session in _to_do(s):
        ids = _stretch_ids(session)
        assert ids, f"{session.date}: no stretches"
        # At the end, one hold per side, and the workout stays about its usual length.
        assert [p.exercise_id for p in session.prescriptions[-len(ids):]] == ids
        assert all(p.sets == 1 and p.work_seconds for p in session.prescriptions[-len(ids):])
        if user.session_minutes:
            from app.coach import session_length

            assert not session_length.is_over(session.estimated_minutes, user.session_minutes), (
                session.date, session.estimated_minutes)
    # The next programme does the same.
    assert any(n.focus == mobility.FOCUS for n in user.coach_notes)


def test_someone_whose_workouts_already_end_with_stretches_is_told_so(scenario):
    # From 60 the programme already ends every workout with stretches.
    s: Scenario = scenario("older_beginner")
    s.declare_intake()
    s.build_plan()
    out = tools.execute_tool("propose_plan_change", _COACH_CHANGE["stretching"],
                             _ctx(s, "I'd like a few stretches at the end of my workouts."))
    assert not out.get("ops")
    assert any("already ends with stretches" in d for d in out["dropped"]), out


def test_stretches_come_out_again_when_asked(scenario):
    s: Scenario = scenario("steady_intermediate")
    s.declare_intake()
    s.build_plan()
    from app.coach import change_commit
    from app.coach.schemas import AdaptPreviewOut

    def make(change: str, message: str) -> dict:
        out = tools.execute_tool("propose_plan_change", {
            "ops": [{"action": "stretches", "stretches": change}]}, _ctx(s, message))
        assert out["ok"] and out["applicable"], out
        preview = AdaptPreviewOut(**{k: v for k, v in out.items()
                                     if k in AdaptPreviewOut.model_fields})
        assert change_commit.commit(s.container.repo, s.container.catalog, SINGLE_USER_ID,
                                    preview) is not None
        return out

    make("end_of_workouts", "Add some stretches at the end please")
    make("none", "No more stretches please")
    assert all(not _stretch_ids(x) for x in _to_do(s))
    user = s.container.repo.get_user_model(SINGLE_USER_ID)
    assert not any(n.focus == mobility.FOCUS for n in user.coach_notes)
    # Nothing left to take out: said so to the model, no change.
    out = tools.execute_tool("propose_plan_change", {
        "ops": [{"action": "stretches", "stretches": "none"}]}, _ctx(s, "no stretches"))
    assert not out.get("ops") and out["dropped"]


def test_a_named_stretch_can_be_found_and_added(scenario):
    s: Scenario = scenario("steady_intermediate")
    s.declare_intake()
    s.build_plan()
    message = "Add a hamstring stretch to my next workout"
    found = tools.execute_tool("find_exercises", {"query": "hamstring stretch"}, _ctx(s, message))
    names = [e["exercise"] for e in found["exercises"]]
    assert names and all("Hamstring" in n for n in names), found
    # Breathing and pelvic-floor work aren't stretches.
    every = tools.execute_tool("find_exercises", {"pattern": "mobility", "limit": 30},
                               _ctx(s, message))
    assert every["exercises"]
    assert not any("Pelvic" in e["exercise"] for e in every["exercises"])
    nxt = _to_do(s)[0]
    out = tools.execute_tool("propose_plan_change", {"ops": [{
        "action": "add_exercise", "session_id": nxt.id,
        "exercises": [{"exercise": names[0]}]}]}, _ctx(s, message))
    assert out["ok"] and out["applicable"], out
    added = out["ops"][0]["new_prescriptions"][-1]
    assert added["display_name"] == names[0]
    assert added["sets"] == 1 and added["work_seconds"] == mobility.RULE["hold_seconds"]
