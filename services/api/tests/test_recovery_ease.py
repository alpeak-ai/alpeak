"""Sleep and recovery data ease today's workout on their own (app/coach/recovery_ease.py,
rule readiness.ease_from_data.v1), the check-in's Sleep row comes filled in from the
data (GET /readiness/synced), and the low-recovery check-in waits for a lasting streak.
All behind the feature switch `recovery_data`; off keeps the old behaviour.

No mocks: the real container, plan service, repository and Undo.
"""

from __future__ import annotations

from datetime import UTC, date, datetime, timedelta

from app import clock, features, i18n
from app.coach import change_commit, check_ins, readiness_ease, recovery_ease
from app.container import get_container
from app.models import Observation, ObservationKind, SessionStatus
from app.models.readiness import ReadinessEntry

from .sources import client  # noqa: F401 (fixture)
from .test_phone_health import U, _plan

RULE = recovery_ease.RULE


def _on(cont, mode: features.Mode = "on") -> None:
    features.set_everyone(cont.repo, recovery_ease.FEATURE, mode)


def _health(cont, day: date, metric: str, value: float, source: str = "health_connect") -> None:
    cont.repo.add_observations([Observation(
        user_id=U, kind=ObservationKind.health, source=source,
        external_id=f"{day}_{metric}_{source}",
        timestamp=datetime(day.year, day.month, day.day, 7, tzinfo=UTC), day=day,
        payload={"metric": metric, "value": value})])


def _workout_day(plan):
    """The next planned workout with lifts in it, and its day (the test's "today")."""
    s = next(s for s in sorted(plan.all_sessions(), key=lambda s: s.date)
             if s.date >= clock.today() and s.status == SessionStatus.planned and s.prescriptions)
    return s, s.date


def _session(cont, plan_id, sid):
    return next(s for s in cont.repo.get_plan(plan_id).all_sessions() if s.id == sid)


def test_a_short_night_eases_today_once_says_why_and_undo_puts_it_back(client):  # noqa: F811
    cont = get_container()
    _on(cont)
    plan = _plan(cont)
    s, day = _workout_day(plan)
    before = {p.id: (p.sets, p.intensity_value) for p in s.prescriptions}
    _health(cont, day, "sleep_hours", 5.67)

    note = recovery_ease.ease_from_data(cont, U, today=day)
    assert note is not None and note.startswith("Short night (5h40)")
    after = _session(cont, plan.id, s.id)
    lifts = {p.id for p in recovery_ease._lifts(after, cont.catalog)}
    for p in after.prescriptions:
        sets, rir = before[p.id]
        assert p.sets == sets  # one sign: no set taken
        if p.id in lifts and rir is not None:
            assert p.intensity_value == rir + 1
        else:
            assert p.intensity_value == rir
    trace = next(w for w in after.why if w.rule == RULE)
    assert trace.variant == "sleep" and trace.facts["slept"] == "5h40"

    # Once per workout, and the check-in won't ease it a second time.
    assert recovery_ease.ease_from_data(cont, U, today=day) is None
    user = cont.repo.get_user_model(U)
    entry = ReadinessEntry(user_id=U, day=day, sleep=1, energy=1)
    assert readiness_ease.ease_today(cont.repo, cont.catalog, user, entry, day) is None

    restored = change_commit.undo(cont.repo, U, plan.id, int(trace.facts["version"]))
    back = next(x for x in restored.all_sessions() if x.id == s.id)
    assert all(w.rule != RULE for w in back.why)
    assert {p.id: (p.sets, p.intensity_value) for p in back.prescriptions} == before


def test_two_signs_also_take_a_set_and_the_line_is_in_french(client):  # noqa: F811
    cont = get_container()
    _on(cont)
    plan = _plan(cont)
    user = cont.repo.get_user_model(U)
    user.locale = "fr"
    cont.repo.save_user_model(user)
    s, day = _workout_day(plan)
    before = {p.id: p.sets for p in s.prescriptions}
    _health(cont, day, "sleep_hours", 5.0, source="garmin")
    _health(cont, day, "body_battery", 18, source="garmin")

    note = recovery_ease.ease_from_data(cont, U, today=day)
    assert note is not None and note.startswith("Nuit courte (5h00)")
    after = _session(cont, plan.id, s.id)
    min_sets = 2
    for p in recovery_ease._lifts(after, cont.catalog):
        assert p.sets == (before[p.id] - 1 if before[p.id] > min_sets else before[p.id])
    assert next(w for w in after.why if w.rule == RULE).variant == "both"


def test_a_fine_night_no_data_or_the_switch_off_changes_nothing(client):  # noqa: F811
    cont = get_container()
    plan = _plan(cont)
    s, day = _workout_day(plan)
    _on(cont)
    assert recovery_ease.ease_from_data(cont, U, today=day) is None  # no data
    _health(cont, day - timedelta(days=5), "sleep_hours", 4.0)  # an old night doesn't count
    _health(cont, day, "sleep_hours", 7.8)
    assert recovery_ease.ease_from_data(cont, U, today=day) is None

    _health(cont, day, "body_battery", 10, source="garmin")
    _on(cont, "off")
    assert recovery_ease.ease_from_data(cont, U, today=day) is None
    assert client.get("/readiness/synced").json() == {"sleep_hours": None, "sleep_stars": None}
    assert all(w.rule != RULE for w in _session(cont, plan.id, s.id).why)


def test_low_recovery_without_sleep_reads_as_not_fully_recovered(client):  # noqa: F811
    cont = get_container()
    _on(cont)
    plan = _plan(cont)
    _s, day = _workout_day(plan)
    _health(cont, day, "body_battery", 12, source="garmin")
    note = recovery_ease.ease_from_data(cont, U, today=day)
    assert note is not None and note.startswith("You haven't fully recovered yet")


def test_the_check_in_gets_last_nights_sleep_as_stars(client):  # noqa: F811
    cont = get_container()
    _on(cont)
    _health(cont, clock.today(), "sleep_hours", 6.5)
    assert client.get("/readiness/synced").json() == {"sleep_hours": 6.5, "sleep_stars": 3}
    assert [recovery_ease.sleep_stars(h) for h in (4.5, 5.0, 6.2, 7.5, 8.0, 9.5)] == [1, 2, 3, 4, 5, 5]


def test_the_low_recovery_check_in_waits_for_a_lasting_streak_when_on(client):  # noqa: F811
    cont = get_container()
    plan = _plan(cont)
    user = cont.repo.get_user_model(U)
    today = clock.today()
    for back in range(3):  # three short nights in a row
        _health(cont, today - timedelta(days=back), "sleep_hours", 4.5)
    _on(cont, "off")
    assert check_ins._recovery(cont.repo, user, today) == {"signal": "device"}
    _on(cont)
    assert check_ins._recovery(cont.repo, user, today) is None
    for back in range(3, 7):
        _health(cont, today - timedelta(days=back), "sleep_hours", 4.5)
    assert check_ins._recovery(cont.repo, user, today) == {"signal": "device"}
    assert plan is not None


def test_every_line_has_its_french():
    from app import rulebook

    rule = rulebook.get().rule(RULE)
    assert isinstance(rule.why, dict)
    with i18n.use("fr"):
        for template in rule.why.values():
            assert i18n.pgettext("rulebook", template) != template
