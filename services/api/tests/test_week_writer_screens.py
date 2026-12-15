"""The Plan screen and Today go through the week writer when it's theirs (switch
`week_writer`): the sheet's answer is the newest note about their days, the card is the
weeks it wrote, and when it can't write them nothing is saved and the answer says so.

The model's answer is given here as the plain data it returns (a stand-in gateway); the
model itself is exercised by the live scenarios (tag life_days)."""

from __future__ import annotations

from datetime import date, timedelta

import pytest

from app.coach import week_writer
from app.coach.week_writer import WriterDay, WriterOut, WriterWorkout
from app.models import PlannedEvent, SessionStatus
from tests.test_planned_events import _api_plan, catalog, client  # noqa: F401  (fixtures)


class Model:
    """Answers like the writer's model: `answer(pool, asked)` builds its WriterOut."""

    def __init__(self, answer):
        self.answer = answer
        self.asked: list[str] = []

    def is_offline(self, _feature) -> bool:
        return False

    def complete_json(self, **kw):
        self.asked.append(kw["messages"][-1]["content"])
        return self.answer(), None


@pytest.fixture
def writer(client, monkeypatch):  # noqa: F811
    from app.container import get_container

    c = get_container()
    monkeypatch.setattr(week_writer, "is_on", lambda _repo, _user: True)

    def use(answer):
        m = Model(answer)
        monkeypatch.setattr(c, "gateway", m)
        return m
    return use


def _pool(plan):
    today = date.today()
    first = today - timedelta(days=today.weekday())
    last = first + timedelta(days=7 * week_writer.WEEKS - 1)
    return week_writer._pool(plan, first, last, today)


def _target(plan):
    """An open workout a few days ahead (not today: the day must be ahead)."""
    today = date.today()
    return min((s for s in _pool(plan).values() if s.date > today), key=lambda s: s.date)


def _off_answer(plan, s):
    pool = _pool(plan)
    return lambda: WriterOut(
        days=[WriterDay(date=s.date.isoformat(), kind="off", label="Trip")],
        workouts=[WriterWorkout(id=x.id, date=None if x.id == s.id else x.date.isoformat())
                  for x in pool.values()],
        summary="Your week is set around your trip.")


def test_a_day_off_from_the_plan_screen_is_written_by_the_writer(client, writer):  # noqa: F811
    from app.container import get_container

    plan = _api_plan(4)
    s = _target(plan)
    m = writer(_off_answer(plan, s))
    r = client.post(f"/plans/{plan.id}/events", json={
        "activity": "Trip", "date": s.date.isoformat(), "unavailable": True})
    assert r.status_code == 200, r.text
    out = r.json()
    # The sheet's answer reached the model as their words, dates spelled out.
    assert f"I can't train on {s.date:%A} {s.date.isoformat()}" in m.asked[-1]
    saved = get_container().repo.get_plan(plan.id)
    assert saved is not None
    assert saved.day_notes[-1].said.startswith("(on the Plan screen) I can't train")
    assert [e["activity"] for e in out["added"]] == ["Trip"]
    # One way: the weeks as written, the workout on the trip day skipped.
    [option] = out["preview"]["options"]
    assert option["kind"] == "writer"
    assert any(op["session_id"] == s.id and op.get("new_status") == "skipped"
               for op in option["ops"])


def test_when_the_writer_gives_up_nothing_is_saved_and_it_says_so(client, writer):  # noqa: F811
    from app.container import get_container

    plan = _api_plan(4)
    s = _target(plan)
    pool = _pool(plan)
    # Every answer keeps a workout on the day they can't train.
    writer(lambda: WriterOut(
        days=[WriterDay(date=s.date.isoformat(), kind="off")],
        workouts=[WriterWorkout(id=x.id, date=x.date.isoformat()) for x in pool.values()],
        summary="x"))
    r = client.post(f"/plans/{plan.id}/events", json={
        "activity": "Trip", "date": s.date.isoformat(), "unavailable": True})
    assert r.status_code == 503
    assert "nothing has changed" in r.text
    saved = get_container().repo.get_plan(plan.id)
    assert saved is not None and saved.version == plan.version
    assert not saved.events and not saved.day_notes


def test_taking_back_written_days_writes_the_weeks_again(client, writer):  # noqa: F811
    from app.container import get_container

    c = get_container()
    plan = _api_plan(4)
    s = _target(plan)
    writer(_off_answer(plan, s))
    out = client.post(f"/plans/{plan.id}/events", json={
        "activity": "Trip", "date": s.date.isoformat(), "unavailable": True}).json()
    p = client.post(f"/plans/{plan.id}/adapt/apply", json={
        "ops": out["preview"]["options"][0]["ops"], "scope": "session",
        "expected_version": out["preview"]["expected_version"],
        "accepted": out["preview"]["options"][0]["accepted"]})
    assert p.status_code == 200, p.text
    now = c.repo.get_plan(plan.id)
    assert now is not None
    assert next(x for x in now.all_sessions() if x.id == s.id).status == SessionStatus.skipped
    [trip] = now.events
    # "I'm not away after all": the newest note takes the day back; the model puts the
    # workout back on its day.
    pool = _pool(now)
    m = writer(lambda: WriterOut(
        workouts=[WriterWorkout(id=x.id, date=(x.base_date or x.date).isoformat())
                  for x in pool.values()], summary="Back to your usual week."))
    r = client.delete(f"/plans/{plan.id}/events/{trip.id}")
    assert r.status_code == 200, r.text
    assert "Forget what I said about Trip" in m.asked[-1]
    after = c.repo.get_plan(plan.id)
    assert after is not None and not after.events
    back = next(x for x in after.all_sessions() if x.id == s.id)
    assert (back.status, back.date) == (SessionStatus.planned, s.date)


def test_days_saved_before_the_writer_become_notes(client, writer):  # noqa: F811
    from app.coach import plan_service
    from app.container import get_container

    c = get_container()
    plan = _api_plan(4)
    s = _target(plan)

    def _add(p):
        p.events.append(PlannedEvent(date=s.date, activity="Wedding", unavailable=True))
        p.version += 1
    plan = plan_service.update_plan(c.repo, plan.id, _add)
    old = plan.events[0]
    m = writer(_off_answer(plan, s))
    r = client.post(f"/plans/{plan.id}/events/{old.id}/fit")
    assert r.status_code == 200, r.text
    # The old day is one of their notes now, so the model writes it again.
    assert f"I can't train on {s.date:%A} {s.date.isoformat()} (Wedding)" in m.asked[-1]
    saved = c.repo.get_plan(plan.id)
    assert saved is not None
    assert all(e.note == "written" for e in saved.events)
    assert next(x for x in saved.all_sessions() if x.id == s.id).status \
        == SessionStatus.skipped


def test_a_trip_further_ahead_makes_it_write_that_far():
    plan_day = date.today()
    first = plan_day - timedelta(days=plan_day.weekday())
    far = first + timedelta(days=7 * 6 + 2)
    e = PlannedEvent(date=far, end_date=far + timedelta(days=3), activity="Lyon",
                     equipment=["dumbbells"])
    assert week_writer.note_for(e) == (
        f"(on the Plan screen) I'm away, training with: dumbbells from {far:%A} "
        f"{far.isoformat()} to {far + timedelta(days=3):%A} "
        f"{(far + timedelta(days=3)).isoformat()} (Lyon).")


def test_in_chat_a_writer_that_gives_up_changes_nothing(client, writer):  # noqa: F811
    """No fallback to the old day rules: the tool says the week couldn't be written, and
    the reply says nothing changed."""
    from app.coach.tools import ToolContext, _tool_plan_event
    from app.container import get_container
    from app.models import SINGLE_USER_ID

    c = get_container()
    plan = _api_plan(4)
    s = _target(plan)
    pool = _pool(plan)
    m = writer(lambda: WriterOut(
        days=[WriterDay(date=s.date.isoformat(), kind="off")],
        workouts=[WriterWorkout(id=x.id, date=x.date.isoformat()) for x in pool.values()],
        summary="x"))
    ctx = ToolContext(repo=c.repo, catalog=c.catalog, memory=None, user_id=SINGLE_USER_ID,
                      conversation_id="main", plan_provider=lambda: plan, gateway=m,
                      message=f"I can't train on {s.date:%A}")
    out = _tool_plan_event({"activity": "busy", "date": s.date.isoformat(),
                            "unavailable": True}, ctx)
    assert out["ok"] is False and out["writer_gave_up"] is True
    saved = c.repo.get_plan(plan.id)
    assert saved is not None and saved.version == plan.version and not saved.events
