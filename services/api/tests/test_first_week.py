"""The first week someone sees before signing in is the one they get (app/coach/first_week.py)."""

from __future__ import annotations

from types import SimpleNamespace

import pytest

from app import clock
from app.coach import first_week, plan_service, planner, programme_jobs, week_jobs
from app.coach import programme_writer as pw
from app.coach.consent import CURRENT_VERSION
from app.data.exercise_db import get_catalog
from app.data.repository import InMemoryRepository
from app.models import UserModel
from app.routers import setup
from tests.test_planned_events import client  # noqa: F401  (fixture)
from tests.test_programme_writer import PEOPLE, _as_answer
from tests.test_setup_form import ANSWERS

CATALOG = get_catalog()


class Model:
    """Hands out its answers by what is asked for."""

    def __init__(self, **answers):
        self.answers, self.asked = answers, []

    def complete_json(self, *, schema, messages, system, **_kw):
        self.asked.append((schema.__name__, system + messages[0]["content"]))
        return self.answers.get(schema.__name__), SimpleNamespace(cost_usd=0.01)


def _draft(user):
    repo = InMemoryRepository()
    repo.save_user_model(user)
    return plan_service.draft_plan(repo, CATALOG, user, from_day=clock.today())


def _week(b: pw._Brief, extra: tuple[str, ...] = ()) -> first_week.PickedWeek:
    """Other exercises than the draft's, a different set each day."""
    drafted = {p.exercise_id for s in b.draft.all_sessions() for p in s.prescriptions}
    others = [ex.name for ex in b.names.values() if ex.id not in drafted
              and ex.category == "strength" and ex.force != "static"]
    return first_week.PickedWeek(idea="A week built around you.", workouts=[
        first_week.PickedWorkout(day=planner.WEEKDAYS[d].capitalize(), builds="Strong legs",
                                 exercises=[*others[i * 4:i * 4 + 4], *extra])
        for i, d in enumerate(b.schedule)])


@pytest.mark.parametrize("user", PEOPLE.values(), ids=PEOPLE)
def test_the_week_shown_is_the_week_kept(user):
    draft = _draft(user)
    b = pw._brief(CATALOG, user, draft, None, [])
    model = Model(PickedWeek=_week(b, ("No Such Exercise", "Goblet Squat")))
    shown, plan = first_week.pick(model, CATALOG, user, draft, words="for my hike")
    assert "for my hike" in model.asked[0][1]
    assert len(shown.workouts) == len(b.schedule) and set(shown.builds.values()) == {"Strong legs"}
    assert all(s.id in shown.builds for s in plan.all_sessions()), "a workout without its line"
    for s in plan.all_sessions():
        assert not pw._over(b, s)
    again = first_week.kept(CATALOG, user, draft, shown.workouts)
    assert [[p.exercise_id for p in s.prescriptions] for s in again.all_sessions()] \
        == [[p.exercise_id for p in s.prescriptions] for s in plan.all_sessions()]


def test_nothing_they_cant_do_yet():
    user = UserModel(user_id="u", goals=["do my first pull-up"], goal_kind="strength")
    draft = _draft(user)
    day = planner.WEEKDAYS[pw._brief(CATALOG, user, draft, None, []).schedule[0]]
    model = Model(PickedWeek=first_week.PickedWeek(idea="Go", workouts=[first_week.PickedWorkout(
        day=day, builds="pulling", exercises=["Pull-Up", "Band Assisted Pull-Up", "Lat Pulldown"])]))
    shown, _ = first_week.pick(model, CATALOG, user, draft)
    assert shown.workouts[0].exercises == ["band_assisted_pull_up", "lat_pulldown"]


def test_nothing_usable_shows_no_week():
    user = PEOPLE["glutes"]
    draft = _draft(user)
    empty = first_week.PickedWeek(idea="x", workouts=[
        first_week.PickedWorkout(day="Someday", builds="x", exercises=["Nope"])])
    assert first_week.pick(Model(PickedWeek=empty), CATALOG, user, draft) is None
    assert first_week.pick(Model(), CATALOG, user, draft) is None


def test_the_writer_keeps_the_week_they_saw():
    user = PEOPLE["glutes"]
    draft = _draft(user)
    b = pw._brief(CATALOG, user, draft, None, [])
    shown, plan = first_week.pick(Model(PickedWeek=_week(b)), CATALOG, user, draft)
    other = Model(WrittenProgramme=_as_answer(b))
    with pytest.raises(pw.WriterGaveUp, match="they were shown Monday"):
        pw.write(other, CATALOG, user, plan, shown=shown.workouts)
    assert "They have seen their first week" in other.asked[0][1]
    same = Model(WrittenProgramme=_as_answer(pw._brief(CATALOG, user, plan, None, [])))
    w = pw.write(same, CATALOG, user, plan, shown=shown.workouts)
    names = {CATALOG.get(x).name for d in shown.workouts for x in d.exercises}
    assert {p.display_name for p in w.plan.all_sessions()[0].prescriptions} <= names


def test_an_exercise_they_cannot_do_after_all_is_replaced():
    user = PEOPLE["glutes"]
    b = pw._brief(CATALOG, user, _draft(user), None, [])
    pw.keep_shown(b, [first_week.ShownWorkout(weekday=b.schedule[0],
                                              exercises=["goblet_squat", "gone"])])
    assert b.shown == {b.schedule[0]: ([CATALOG.get("goblet_squat").name], 2)}
    assert "and 1 you choose" in pw._system(b)


def test_from_the_setup_screen_to_the_programme(client, monkeypatch):  # noqa: F811
    from app.container import get_container

    c = get_container()
    monkeypatch.setattr(type(c.settings), "llm_offline", property(lambda _s: False))
    monkeypatch.setattr(programme_jobs, "available", lambda _c: True)
    setup.reset_week_limit()

    class Coach(Model):
        def complete_json(self, *, schema, messages, system, **kw):
            if schema is first_week.PickedWeek:
                return _week(self.b), None
            return super().complete_json(schema=schema, messages=messages, system=system, **kw)

    model = Coach()
    real = pw._brief

    def brief(*a):
        model.b = real(*a)
        return model.b

    monkeypatch.setattr(pw, "_brief", brief)
    monkeypatch.setattr(c, "gateway", model)
    seen = client.post("/setup/first-week", json={
        "answers": ANSWERS, "dumbbell_max_kg": 3, "agreed": CURRENT_VERSION}).json()
    assert seen["first_week"]["idea"] == "A week built around you."
    shown = [[p["exercise_id"] for p in s["prescriptions"]] for s in seen["week"]]

    # Signed in: the answers go in with the week, and the model has nothing usable to say.
    r = client.post("/chat", json={"message": "", "onboarding": {
        "kind": "form", "answers": ANSWERS, "dumbbell_max_kg": 3,
        "first_week": seen["first_week"]["workouts"]}})
    assert r.json()["created_plan"]
    week_jobs.wait()
    [plan] = c.repo.list_plans(c.repo.get_user_model("00000000-0000-0000-0000-000000000001").user_id)
    kept = [[p.exercise_id for p in s.prescriptions]
            for s in sorted(plan.all_sessions(), key=lambda s: s.date)]
    assert kept[:len(shown)] == shown
    assert any(kind == "WrittenProgramme" and "They have seen their first week" in asked
               for kind, asked in model.asked)


def test_past_the_cap_the_days_come_without_a_picked_week(client, monkeypatch):  # noqa: F811
    from app.container import get_container

    c = get_container()
    monkeypatch.setattr(type(c.settings), "llm_offline", property(lambda _s: False))
    monkeypatch.setattr(first_week, "pick", lambda *a, **kw: pytest.fail("asked the model"))
    setup.reset_week_limit()
    monkeypatch.setattr(setup, "PICKED_PER_CLIENT", 0)
    r = client.post("/setup/first-week", json={
        "answers": ANSWERS, "dumbbell_max_kg": 3, "agreed": CURRENT_VERSION}).json()
    assert r["recap"] and r["week"] and r["first_week"] is None
