"""Calendar changes go through the week writer when it's theirs (app/coach/calendar_read.py
with app/coach/week_jobs.py): the whole calendar at once, in the background, with a review
pass; the app is told it's on it, and the result comes in the chat with one Undo and a
notification. Without the writer: every clash at once, one note, one Undo.

The model's answer is given here as the plain data it returns (a stand-in gateway, as in
tests/test_week_writer_screens.py); the model itself is exercised by the live scenarios."""

from __future__ import annotations

from datetime import timedelta

from app import clock
from app.coach import calendar_read, week_writer
from app.coach.week_writer import ReviewOut, WriterDay, WriterOut, WriterWorkout
from app.models import SINGLE_USER_ID, CalendarBlock
from tests.test_calendar_read import EVENING, _at, _first_workout, _messages, _plan, _put, client  # noqa: F401
from tests.test_week_writer_screens import _pool


class Model:
    """The writer's model and its reviewer: `answers` are WriterOut, `verdicts` ReviewOut,
    given in order (the last one repeats)."""

    def __init__(self, answers, verdicts=()):
        self.answers, self.verdicts = list(answers), list(verdicts)
        self.asked: list[tuple[str, str]] = []

    def is_offline(self, _feature) -> bool:
        return False

    def complete_json(self, *, schema, messages, **_kw):
        self.asked.append((schema.__name__, messages[-1]["content"]))
        pick = self.verdicts if schema is ReviewOut else self.answers
        return (pick.pop(0) if len(pick) > 1 else pick[0]), None


def _use(monkeypatch, model):
    from app.container import get_container

    monkeypatch.setattr(week_writer, "is_on", lambda _repo, _user: True)
    monkeypatch.setattr(get_container(), "gateway", model)


def _off(plan, day, summary="Thursday is busy, so your workout moved to Friday."):
    pool = _pool(plan)
    return WriterOut(days=[WriterDay(date=day.isoformat(), kind="off", label="Busy")],
                     workouts=[WriterWorkout(id=x.id, date=None if x.date == day
                                             else x.date.isoformat()) for x in pool.values()],
                     summary=summary)


def _same(plan):
    return WriterOut(workouts=[WriterWorkout(id=x.id, date=x.date.isoformat())
                               for x in _pool(plan).values()], summary="Nothing to change.")


def _block(day, a, b, kind="busy"):
    return {"start": _at(day, a), "end": _at(day, b), "kind": kind}


def test_what_matters_is_only_what_can_change_training():
    today = clock.today()
    d = today + timedelta(days=2)
    blocks = [CalendarBlock.model_validate(x) for x in (
        _block(d, 9, 11),                                   # a morning meeting
        _block(d + timedelta(days=1), 18, 20),              # over the usual evening
        _block(d + timedelta(days=2), 7, 9, "travel"),      # a flight
        _block(d + timedelta(days=3), 10, 12, "sport"),     # a match
        _block(today - timedelta(days=1), 18, 20),          # gone already
    )]
    assert calendar_read.what_matters(blocks, EVENING, today) == sorted([
        f"busy:{(d + timedelta(days=1)).isoformat()}",
        f"travel:{(d + timedelta(days=2)).isoformat()}",
        f"sport:{(d + timedelta(days=3)).isoformat()}:1000-1200"])
    # Without a usual time only a full day counts.
    full = [CalendarBlock.model_validate(_block(d, 8, 19))]
    assert calendar_read.what_matters(full, None, today) == [f"full:{d.isoformat()}"]
    assert calendar_read.what_matters(blocks[:1], None, today) == []


def test_a_calendar_change_is_written_in_the_background_with_one_undo(client, monkeypatch):  # noqa: F811
    from app.coach import week_jobs

    cont, plan = _plan(window=EVENING)
    first = _first_workout(plan)
    m = Model([_off(plan, first.date)], [ReviewOut(ok=True)])
    _use(monkeypatch, m)
    r = _put(client, [_block(first.date, 17, 21)])
    assert r.status_code == 200, r.text
    out = r.json()
    # The app is told at once; nothing is said or undone from the answer itself.
    assert out["working"] is True and out["note"] == "" and out["undo_version"] is None
    week_jobs.wait()
    # The writer saw the calendar as plain lines (no titles exist), then the review read it.
    kinds = [k for k, _ in m.asked]
    assert kinds == ["WriterOut", "ReviewOut"]
    assert "Their phone calendar now:" in m.asked[0][1]
    assert first.date.isoformat() in m.asked[0][1]
    said = _messages(cont)[-1]
    assert said.content.startswith("Thursday is busy")
    assert said.card is not None and said.card["applied"] is True
    after = cont.repo.get_plan(plan.id)
    assert after is not None
    moved = next(s for s in after.all_sessions() if s.id == first.id)
    assert moved.date != first.date or moved.status.value == "skipped"
    # The same calendar again writes nothing.
    again = _put(client, [_block(first.date, 17, 21)]).json()
    assert again["working"] is False
    week_jobs.wait()
    assert len(m.asked) == 2


def test_the_review_sends_it_back_once_with_what_to_change(client, monkeypatch):  # noqa: F811
    from app.coach import week_jobs

    cont, plan = _plan(window=EVENING)
    first = _first_workout(plan)
    m = Model([_off(plan, first.date, "first"), _off(plan, first.date, "second")],
              [ReviewOut(ok=False, problems="Friday was free: move it there.")])
    _use(monkeypatch, m)
    _put(client, [_block(first.date, 17, 21)])
    week_jobs.wait()
    assert [k for k, _ in m.asked] == ["WriterOut", "ReviewOut", "WriterOut"]
    assert "a review of your answer found: Friday was free" in m.asked[2][1]
    assert _messages(cont)[-1].content == "second"


def test_a_calendar_change_that_changes_nothing_says_nothing(client, monkeypatch):  # noqa: F811
    from app.coach import week_jobs

    cont, plan = _plan(window=EVENING)
    first = _first_workout(plan)
    _use(monkeypatch, Model([_same(plan)], [ReviewOut(ok=True)]))
    before = len(_messages(cont))
    assert _put(client, [_block(first.date, 17, 21)]).json()["working"] is True
    week_jobs.wait()
    assert len(_messages(cont)) == before


def test_when_the_writer_gives_up_on_a_calendar_change_it_says_nothing(client, monkeypatch):  # noqa: F811
    from app.coach import week_jobs

    cont, plan = _plan(window=EVENING)
    first = _first_workout(plan)
    # Always leaves a workout on the day off: the code checks never pass.
    pool = _pool(plan)
    bad = WriterOut(days=[WriterDay(date=first.date.isoformat(), kind="off")],
                    workouts=[WriterWorkout(id=x.id, date=x.date.isoformat())
                              for x in pool.values()], summary="x")
    _use(monkeypatch, Model([bad], [ReviewOut(ok=True)]))
    before = len(_messages(cont))
    _put(client, [_block(first.date, 17, 21)])
    week_jobs.wait()
    assert len(_messages(cont)) == before
    kept = cont.repo.get_plan(plan.id)
    assert kept is not None and kept.version == plan.version


def test_without_the_writer_every_clash_is_one_change_with_one_undo(client):  # noqa: F811
    from app.coach import change_commit

    cont, plan = _plan(window=EVENING)
    days = sorted({s.date for s in plan.all_sessions()})[:2]
    r = _put(client, [_block(days[0], 17, 21), _block(days[1], 17, 21)]).json()
    assert r["working"] is False
    assert r["note"] == "I moved your week around 2 days in your calendar."
    after = cont.repo.get_plan(plan.id)
    assert after is not None
    assert {e.date for e in after.events if e.unavailable} >= set(days)
    # One Undo puts both back.
    change_commit.undo(cont.repo, SINGLE_USER_ID, plan.id, r["undo_version"])
    back = cont.repo.get_plan(plan.id)
    assert back is not None
    assert sorted(s.date for s in back.all_sessions()) == sorted(
        s.date for s in plan.all_sessions())
