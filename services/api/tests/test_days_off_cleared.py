"""A day they said they can't train never keeps a workout (app/coach/event_service.py
clear_days_off / fit_now): every way on the card clears those days, and a day off saved
before that rule is fitted the moment it's seen."""

from __future__ import annotations

from datetime import date, timedelta

from app import clock
from app.coach import event_service, events
from app.models import PlanDiff, SessionStatus
from tests.test_planned_events import _api_plan, catalog, client  # noqa: F401  (fixtures)


def _open_on(plan, first: date, last: date):
    return [s for s in plan.all_sessions() if first <= s.date <= last
            and s.status in (SessionStatus.planned, SessionStatus.synced)]


def test_every_way_for_a_long_trip_off_clears_its_days(client):  # noqa: F811
    from app.coach import adaptation
    from app.container import get_container

    c = get_container()
    plan = _api_plan(3)
    start = clock.today() + timedelta(days=(5 - clock.today().weekday()) % 7 or 7)
    end = start + timedelta(days=8)
    r = client.post(f"/plans/{plan.id}/events", json={
        "activity": "travel", "date": start.isoformat(), "end_date": end.isoformat(),
        "unavailable": True})
    assert r.status_code == 200, r.text
    card = r.json()["preview"]
    assert card["options"]
    saved = c.repo.get_plan(plan.id)
    assert saved is not None
    for o in card["options"]:
        from app.models import DiffOp
        diff = PlanDiff(ops=[DiffOp.model_validate(op) for op in o["ops"]])
        done = adaptation.validate_and_apply(saved, diff, c.catalog,
                                             accepted=set(o["accepted"]))
        assert done.applied, (o["label"], done.new_issues)
        assert not _open_on(done.plan, start, end), o["label"]


def test_a_day_off_left_with_a_workout_is_fitted_with_undo(client):  # noqa: F811
    from app.container import get_container

    c = get_container()
    plan = _api_plan(3)
    s = min((x for x in plan.all_sessions() if x.date > clock.today()), key=lambda x: x.date)
    ev = events.make_event(activity="travel", iso=s.date.isoformat(), unavailable=True,
                           today=clock.today())
    stored = c.repo.get_plan(plan.id)
    assert stored is not None
    stored.events.append(ev)  # as saved before every way cleared its days
    c.repo.save_plan(stored)
    assert event_service.stranded(stored, clock.today())

    r = client.post(f"/plans/{plan.id}/events/{ev.id}/fit")
    assert r.status_code == 200, r.text
    card = r.json()
    assert card["applied"] and card["options"]
    after = c.repo.get_plan(plan.id)
    assert after is not None and not event_service.stranded(after, clock.today())
    undo = client.post(f"/plans/{plan.id}/undo?version={card['expected_version']}")
    assert undo.status_code == 200, undo.text
