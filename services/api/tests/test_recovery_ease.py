"""Sleep and recovery data ease today's workout on their own (app/coach/recovery_ease.py,
rule readiness.ease_from_data.v1), the check-in's Sleep row comes filled in from the
data (GET /readiness/synced), and the low-recovery check-in waits for a lasting streak.

No mocks: the real container, plan service, repository and Undo.
"""

from __future__ import annotations

from datetime import UTC, date, datetime, timedelta

from app import clock, features, i18n
from app.coach import (
    change_commit,
    check_ins,
    plan_service,
    readiness_ease,
    recovery_ease,
    session_length,
)
from app.container import get_container
from app.models import Observation, ObservationKind, SessionStatus
from app.models.readiness import ReadinessEntry

from .sources import client  # noqa: F401 (fixture)
from .test_phone_health import U, _plan

RULE = recovery_ease.RULE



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
    plan = _plan(cont)
    s, day = _workout_day(plan)
    before = {p.id: (p.sets, p.intensity_value) for p in s.prescriptions}
    _health(cont, day, "sleep_hours", 5.67)

    note = recovery_ease.adjust_from_data(cont, U, today=day)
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
    assert recovery_ease.adjust_from_data(cont, U, today=day) is None
    user = cont.repo.get_user_model(U)
    entry = ReadinessEntry(user_id=U, day=day, sleep=1, energy=1)
    assert readiness_ease.ease_today(cont.repo, cont.catalog, user, entry, day) is None

    restored = change_commit.undo(cont.repo, U, plan.id, int(trace.facts["version"]))
    back = next(x for x in restored.all_sessions() if x.id == s.id)
    assert all(w.rule != RULE for w in back.why)
    assert {p.id: (p.sets, p.intensity_value) for p in back.prescriptions} == before


def test_two_signs_also_take_a_set_and_the_line_is_in_french(client):  # noqa: F811
    cont = get_container()
    plan = _plan(cont)
    user = cont.repo.get_user_model(U)
    user.locale = "fr"
    cont.repo.save_user_model(user)
    s, day = _workout_day(plan)
    before = {p.id: p.sets for p in s.prescriptions}
    _health(cont, day, "sleep_hours", 5.0, source="garmin")
    _health(cont, day, "body_battery", 18, source="garmin")

    note = recovery_ease.adjust_from_data(cont, U, today=day)
    assert note is not None and note.startswith("Nuit courte (5h00)")
    after = _session(cont, plan.id, s.id)
    min_sets = 2
    for p in recovery_ease._lifts(after, cont.catalog):
        assert p.sets == (before[p.id] - 1 if before[p.id] > min_sets else before[p.id])
    assert next(w for w in after.why if w.rule == RULE).variant == "both"


def test_a_fine_night_or_no_data_changes_nothing(client):  # noqa: F811
    cont = get_container()
    plan = _plan(cont)
    s, day = _workout_day(plan)
    assert recovery_ease.adjust_from_data(cont, U, today=day) is None  # no data
    _health(cont, day - timedelta(days=5), "sleep_hours", 4.0)  # an old night doesn't count
    _health(cont, day, "sleep_hours", 7.8)
    assert recovery_ease.adjust_from_data(cont, U, today=day) is None

    assert all(w.rule != RULE for w in _session(cont, plan.id, s.id).why)


def test_low_recovery_without_sleep_reads_as_not_fully_recovered(client):  # noqa: F811
    cont = get_container()
    plan = _plan(cont)
    _s, day = _workout_day(plan)
    _health(cont, day, "body_battery", 12, source="garmin")
    note = recovery_ease.adjust_from_data(cont, U, today=day)
    assert note is not None and note.startswith("You haven't fully recovered yet")


def test_the_check_in_gets_last_nights_sleep_as_stars(client):  # noqa: F811
    cont = get_container()
    _health(cont, clock.today(), "sleep_hours", 6.5)
    assert client.get("/readiness/synced").json() == {"sleep_hours": 6.5, "sleep_stars": 3,
                                                      "morning": None}
    assert [recovery_ease.sleep_stars(h) for h in (4.5, 5.0, 6.2, 7.5, 8.0, 9.5)] == [1, 2, 3, 4, 5, 5]


def test_the_low_recovery_check_in_waits_for_a_lasting_streak(client):  # noqa: F811
    cont = get_container()
    plan = _plan(cont)
    user = cont.repo.get_user_model(U)
    today = clock.today()
    for back in range(3):  # three short nights in a row
        _health(cont, today - timedelta(days=back), "sleep_hours", 4.5)
    assert check_ins._recovery(cont.repo, user, today) is None
    for back in range(3, 7):
        _health(cont, today - timedelta(days=back), "sleep_hours", 4.5)
    assert check_ins._recovery(cont.repo, user, today) == {"signal": "device"}
    assert plan is not None


def test_every_line_has_its_french():
    from app import rulebook

    for rule_id in (RULE, recovery_ease.PUSH_RULE):
        rule = rulebook.get().rule(rule_id)
        assert isinstance(rule.why, dict)
        with i18n.use("fr"):
            for template in rule.why.values():
                assert i18n.pgettext("rulebook", template) != template


# ------------------------------------------------------------------ good days

def _good_day_plan(cont, done: int = 6):
    """The current plan, `done` workouts already done in an earlier one, and the good-day
    switch on."""
    features.set_everyone(cont.repo, recovery_ease.GOOD_DAYS, "on")
    earlier = _plan(cont, days_ago=60)

    def _done(p):
        for s in sorted(p.all_sessions(), key=lambda s: s.date)[:done]:
            s.status = SessionStatus.done

    plan_service.update_plan(cont.repo, earlier.id, _done)
    return _plan(cont)


def _normal_workout_day(plan):
    """The next planned workout outside a lighter week (where nothing is pushed), and its day:
    whatever weekday the tests run on, the next one may open the lighter week."""
    lighter = {s.id for b in plan.blocks for w in b.weeks if w.is_deload for s in w.sessions}
    s = next(s for s in sorted(plan.all_sessions(), key=lambda s: s.date)
             if s.date >= clock.today() and s.status == SessionStatus.planned
             and s.prescriptions and s.id not in lighter)
    return s, s.date


def _good_night(cont, day: date) -> None:
    _health(cont, day, "sleep_hours", 7.83, source="garmin")
    _health(cont, day, "body_battery", 82, source="garmin")


def test_a_good_day_makes_today_a_little_harder_once_and_undo_puts_it_back(client):  # noqa: F811
    cont = get_container()
    plan = _good_day_plan(cont)
    s, day = _normal_workout_day(plan)
    before = {p.id: (p.sets, p.intensity_value) for p in s.prescriptions}
    _good_night(cont, day)

    note = recovery_ease.adjust_from_data(cont, U, today=day)
    assert note is not None and note.startswith("You slept 7h50 and recovered well")
    assert note.endswith(f"one more set of {recovery_ease._lifts(s, cont.catalog)[0].display_name}.")
    after = _session(cont, plan.id, s.id)
    first = recovery_ease._lifts(after, cont.catalog)[0]
    for p in after.prescriptions:
        sets, rir = before[p.id]
        assert p.intensity_value == rir  # effort stays: nobody is pushed nearer failure
        assert p.sets == (sets + 1 if p.id == first.id else sets)
    trace = next(w for w in after.why if w.rule == recovery_ease.PUSH_RULE)
    assert trace.variant == "sleep"

    # Once per workout, and never again once undone.
    assert recovery_ease.adjust_from_data(cont, U, today=day) is None
    restored = change_commit.undo(cont.repo, U, plan.id, int(trace.facts["version"]))
    back = next(x for x in restored.all_sessions() if x.id == s.id)
    assert all(w.rule != recovery_ease.PUSH_RULE for w in back.why)
    assert {p.id: (p.sets, p.intensity_value) for p in back.prescriptions} == before
    assert recovery_ease.adjust_from_data(cont, U, today=day) is None


def test_a_rough_check_in_after_a_good_day_push_still_eases_it(client):  # noqa: F811
    cont = get_container()
    plan = _good_day_plan(cont)
    _s, day = _normal_workout_day(plan)
    _good_night(cont, day)
    assert recovery_ease.adjust_from_data(cont, U, today=day) is not None
    user = cont.repo.get_user_model(U)
    entry = ReadinessEntry(user_id=U, day=day, sleep=1, energy=1)
    assert readiness_ease.ease_today(cont.repo, cont.catalog, user, entry, day) is not None


def test_no_push_in_the_first_workouts(client):  # noqa: F811
    cont = get_container()
    plan = _good_day_plan(cont, done=5)  # one workout short of the rule's minimum
    _s, day = _normal_workout_day(plan)
    _good_night(cont, day)
    assert recovery_ease.adjust_from_data(cont, U, today=day) is None


def test_a_good_night_alone_is_not_enough_and_the_switch_off_changes_nothing(client):  # noqa: F811
    cont = get_container()
    plan = _good_day_plan(cont)
    s, day = _normal_workout_day(plan)
    _health(cont, day, "sleep_hours", 8.2)
    assert recovery_ease.adjust_from_data(cont, U, today=day) is None
    _health(cont, day, "body_battery", 85, source="garmin")
    features.set_everyone(cont.repo, recovery_ease.GOOD_DAYS, "off")
    assert recovery_ease.adjust_from_data(cont, U, today=day) is None
    assert all(w.rule != recovery_ease.PUSH_RULE for w in _session(cont, plan.id, s.id).why)


def test_no_push_while_sick_in_a_lighter_week_or_after_a_rough_check_in(client):  # noqa: F811
    cont = get_container()
    plan = _good_day_plan(cont)
    s, day = _normal_workout_day(plan)
    _good_night(cont, day)

    # A rough check-in first: it eases the workout, and the data never pushes it back.
    user = cont.repo.get_user_model(U)
    readiness_ease.ease_today(cont.repo, cont.catalog, user,
                              ReadinessEntry(user_id=U, day=day, sleep=2), day)
    assert recovery_ease.adjust_from_data(cont, U, today=day) is None

    plan = _good_day_plan(cont)
    s, day = _normal_workout_day(plan)
    _good_night(cont, day)

    def _sick(p):
        p.sick_since = day - timedelta(days=1)

    plan_service.update_plan(cont.repo, plan.id, _sick)
    assert recovery_ease.adjust_from_data(cont, U, today=day) is None

    def _lighter_week(p):
        p.sick_since = None
        for b in p.blocks:
            for w in b.weeks:
                if any(x.id == s.id for x in w.sessions):
                    w.is_deload = True

    plan_service.update_plan(cont.repo, plan.id, _lighter_week)
    assert recovery_ease.adjust_from_data(cont, U, today=day) is None


def test_a_good_day_never_runs_past_the_time_they_have(client):  # noqa: F811
    cont = get_container()
    plan = _good_day_plan(cont)
    s, day = _normal_workout_day(plan)
    user = cont.repo.get_user_model(U)
    # The workout already fills their time, up to the minutes a workout may run over.
    user.session_minutes = s.estimated_minutes - session_length.GRACE_MINUTES
    cont.repo.save_user_model(user)
    _good_night(cont, day)
    assert recovery_ease.adjust_from_data(cont, U, today=day) is None
    assert [p.sets for p in _session(cont, plan.id, s.id).prescriptions] == \
        [p.sets for p in s.prescriptions]


def test_a_data_easing_taken_back_after_keep_my_usual_workout_still_undoes(client):  # noqa: F811
    """After Undo then its toast's Undo (change_commit.redo), the workout's Why names the
    new version, so the card's "Keep my usual workout" works again, even after a reload."""
    cont = get_container()
    plan = _plan(cont)
    s, day = _workout_day(plan)
    _health(cont, day, "sleep_hours", 5.67)
    assert recovery_ease.adjust_from_data(cont, U, today=day) is not None
    trace = next(w for w in _session(cont, plan.id, s.id).why if w.rule == RULE)
    change_commit.undo(cont.repo, U, plan.id, int(trace.facts["version"]))
    again = change_commit.redo(cont.repo, U, plan.id)
    trace = next(w for w in _session(cont, plan.id, s.id).why if w.rule == RULE)
    assert int(trace.facts["version"]) == again.version
    change_commit.undo(cont.repo, U, plan.id, int(trace.facts["version"]))
