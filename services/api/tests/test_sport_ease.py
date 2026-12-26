"""A run or a match outside the plan eases the next workout for the muscles it worked
(app/coach/sport_ease.py, rule events.ease_after_sport.v1), and workouts a provider sends
fold into the plan as they arrive (pull_sync.fold_arrived).

No mocks: the real container, plan service, repository and Undo.
"""

from __future__ import annotations

from datetime import UTC, date, datetime, timedelta

from app import clock
from app.coach import change_commit, pull_sync, sport_ease
from app.coach.athlete_state import sport_muscles
from app.container import get_container
from app.data.observation import activity_to_observations
from app.models import ActivityKind, ActivitySummary, SessionStatus

from .sources import client  # noqa: F401 (fixture)
from .test_phone_health import U, _plan

RULE = sport_ease.RULE


def _legs_ahead(cont, plan):
    for s in plan.all_sessions():
        if s.date > clock.today() and s.status == SessionStatus.planned:
            muscles = {m for p in s.prescriptions if (ex := cont.catalog.get(p.exercise_id))
                       for m in ex.primary_muscles or []}
            if "quadriceps" in muscles:
                return s
    raise AssertionError("no legs workout ahead")


def _run(day: date, minutes: int, ext: str = "run-1") -> ActivitySummary:
    return ActivitySummary(provider="garmin", external_id=ext, kind=ActivityKind.other,
                           start=datetime(day.year, day.month, day.day, 7, tzinfo=UTC), day=day,
                           name="Morning run", sport="running", duration_seconds=minutes * 60)


def _legs_lifts(cont, session):
    """The lifts a 40-min run eases: every muscle the run loads, not only the quads."""
    loaded = sport_muscles("running", "Morning run", 40)
    return {p.id: p for p in session.prescriptions
            if (ex := cont.catalog.get(p.exercise_id)) and loaded & set(ex.primary_muscles or [])
            and ex.category not in ("cardio", "mobility", "balance")}


def test_a_run_eases_the_next_legs_workout_once_and_undo_puts_it_back(client):  # noqa: F811
    cont = get_container()
    plan = _plan(cont)
    legs = _legs_ahead(cont, plan)
    before = _legs_lifts(cont, legs)
    others = {p.id: (p.sets, p.intensity_value) for p in legs.prescriptions if p.id not in before}
    eve = legs.date - timedelta(days=1)

    notes = sport_ease.ease_after(cont, U, [_run(eve, 40)], today=eve)
    assert len(notes) == 1 and "Morning run" in notes[0]
    after = next(s for s in cont.repo.get_plan(plan.id).all_sessions() if s.id == legs.id)
    for p in after.prescriptions:
        if p.id in before:
            b = before[p.id]
            assert p.sets == b.sets  # 40 min: a rep in the tank, no set taken
            if b.intensity_value is not None:
                assert p.intensity_value == b.intensity_value + 1
        else:
            assert (p.sets, p.intensity_value) == others[p.id]  # other muscles untouched
    trace = next(w for w in after.why if w.rule == RULE)
    assert trace.facts["activity_id"] == "run-1" and trace.facts["activity"] == "Morning run"
    assert "Morning run" in trace.text and "stop each set one rep earlier" in trace.text and trace.text.startswith("Lighter")

    # The feed says which workout it made lighter, and how to undo it.
    cont.repo.add_observations(activity_to_observations(_run(eve, 40), U))
    feed = client.get("/activities", params={"start": eve.isoformat(), "end": legs.date.isoformat(),
                                             "plan_id": plan.id}).json()["activities"]
    eased = next(a for a in feed if a["id"] == "garmin:run-1")["eased"]
    assert eased["session_id"] == legs.id and eased["undo_version"] == trace.facts["version"]
    assert "Morning run" in eased["text"]

    # Once per workout: a second run doesn't stack.
    assert sport_ease.ease_after(cont, U, [_run(eve, 90, "run-2")], today=eve) == []

    restored = change_commit.undo(cont.repo, U, plan.id, int(trace.facts["version"]))
    back = next(s for s in restored.all_sessions() if s.id == legs.id)
    assert all(w.rule != RULE for w in back.why)
    assert {p.id: p.intensity_value for p in back.prescriptions if p.id in before} == \
        {k: v.intensity_value for k, v in before.items()}


def test_deleting_the_run_puts_the_workout_it_eased_back(client):  # noqa: F811
    cont = get_container()
    plan = _plan(cont)
    legs = _legs_ahead(cont, plan)
    before = [(p.id, p.sets, p.intensity_value) for p in legs.prescriptions]
    eve = legs.date - timedelta(days=1)
    cont.repo.add_observations(activity_to_observations(_run(eve, 75), U))
    assert sport_ease.ease_after(cont, U, [_run(eve, 75)], today=eve)
    assert client.delete("/activities/garmin:run-1").status_code == 204
    after = cont.repo.get_plan(plan.id).find_session(legs.id)
    assert all(w.rule != RULE for w in after.why)
    assert [(p.id, p.sets, p.intensity_value) for p in after.prescriptions] == before


def test_a_long_run_also_takes_a_set_and_short_or_old_ones_change_nothing(client):  # noqa: F811
    cont = get_container()
    plan = _plan(cont)
    legs = _legs_ahead(cont, plan)
    eve = legs.date - timedelta(days=1)
    # A short jog, a run two days before, and a run long ago change nothing.
    assert sport_ease.ease_after(cont, U, [_run(eve, 15)], today=eve) == []
    assert sport_ease.ease_after(cont, U, [_run(eve - timedelta(days=1), 60)], today=eve) == []
    before = _legs_lifts(cont, legs)
    assert sport_ease.ease_after(cont, U, [_run(eve, 75)], today=eve)
    after = next(s for s in cont.repo.get_plan(plan.id).all_sessions() if s.id == legs.id)
    for p in after.prescriptions:
        if p.id in before:
            assert p.sets == (before[p.id].sets - 1 if before[p.id].sets > 2 else before[p.id].sets)
    assert "one set fewer" in next(w for w in after.why if w.rule == RULE).text


def test_workouts_a_provider_sends_count_straight_away(client):  # noqa: F811
    cont = get_container()
    plan = _plan(cont)
    session = next(s for s in plan.all_sessions() if s.date < clock.today())
    lift = ActivitySummary(provider="garmin", external_id="g-lift", kind=ActivityKind.strength,
                           start=datetime(session.date.year, session.date.month, session.date.day, 18, tzinfo=UTC),
                           day=session.date, name="Strength", duration_seconds=3000)
    assert pull_sync.fold_arrived(cont, U, [lift]) == 1
    done = next(s for s in cont.repo.get_plan(plan.id).all_sessions() if s.id == session.id)
    assert done.status is SessionStatus.done and done.activity_id == "g-lift"
    # Sent again (Garmin resends a corrected workout): counted once.
    assert pull_sync.fold_arrived(cont, U, [lift]) == 0


def test_workouts_sent_while_sync_automatically_is_off_wait_for_a_tap(client):  # noqa: F811
    from app.integrations.registry import integrations_of

    cont = get_container()
    plan = _plan(cont)
    session = next(s for s in plan.all_sessions() if s.date < clock.today())
    integrations_of(cont).set_auto_sync(U, "garmin", False)
    lift = ActivitySummary(provider="garmin", external_id="g-lift", kind=ActivityKind.strength,
                           start=datetime(session.date.year, session.date.month, session.date.day, 18, tzinfo=UTC),
                           day=session.date, name="Strength", duration_seconds=3000)
    assert pull_sync.fold_arrived(cont, U, [lift]) == 0
    still = next(s for s in cont.repo.get_plan(plan.id).all_sessions() if s.id == session.id)
    assert still.status is not SessionStatus.done
