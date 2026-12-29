"""The morning nudge (app/coach/morning.py, switch `morning_nudge`): a line on Today from
last night's data, and a morning notification naming the workout, never the night.

No mocks: the real container, plan, repository and notification queue.
"""

from __future__ import annotations

import json
import re
from datetime import UTC, datetime, time, timedelta

from app import clock, features, i18n, push
from app.coach import morning, recovery_ease, start_loads
from app.container import get_container
from app.models import (
    Actual,
    Observation,
    ObservationKind,
    ProfileTrait,
    SessionStatus,
    TraitSource,
    UserModel,
)

from .sources import client  # noqa: F401 (fixture)
from .test_phone_health import U, _plan
from .test_push import RSA_KEY, _pem, google  # noqa: F401 (fixture)
from .test_recovery_ease import _good_day_plan, _good_night, _health, _normal_workout_day


def _on(cont) -> None:
    features.set_everyone(cont.repo, morning.FEATURE, "on")


def test_todays_line_follows_last_night(client):  # noqa: F811
    cont = get_container()
    plan = _plan(cont)
    _s, day = _normal_workout_day(plan)
    _health(cont, day, "sleep_hours", 7.33)
    assert morning.line(cont, U, day) is None  # switch off
    _on(cont)
    assert morning.line(cont, U, day) == "You slept 7h20. How do you feel?"
    rest = next(day + timedelta(days=n) for n in range(1, 8)
                if all(x.date != day + timedelta(days=n) for x in plan.all_sessions()))
    _health(cont, rest, "sleep_hours", 7.33)
    assert morning.line(cont, U, rest) is None  # a rest day

    # "Questions from your coach" off: nothing.
    user = cont.repo.get_user_model(U)
    user.push_questions = False
    cont.repo.save_user_model(user)
    assert morning.line(cont, U, day) is None


def test_a_good_night_says_ready_and_a_changed_workout_says_nothing_more(client):  # noqa: F811
    cont = get_container()
    _on(cont)
    plan = _good_day_plan(cont)
    _s, day = _normal_workout_day(plan)
    _good_night(cont, day)
    assert morning.line(cont, U, day) == "You slept 7h50 and recovered well. How do you feel?"
    with i18n.use("fr"):
        assert (morning.line(cont, U, day) or "").startswith("Tu as dormi 7h50 et tu as bien récupéré")
    # Once the good day made it harder, the workout's card says so: no second line.
    assert recovery_ease.adjust_from_data(cont, U, today=day) is not None
    assert morning.line(cont, U, day) is None


def test_a_rough_night_or_no_data_leaves_the_check_in_question(client):  # noqa: F811
    cont = get_container()
    _on(cont)
    plan = _plan(cont)
    _s, day = _normal_workout_day(plan)
    assert morning.line(cont, U, day) is None  # no data
    _health(cont, day, "body_battery", 12, source="garmin")
    assert morning.line(cont, U, day) is None


def test_the_notification_names_the_workout_not_the_night(google):  # noqa: F811
    from app.coach import plan_service
    from app.data.exercise_db import get_catalog
    from tests.test_tenancy import BOB, two_user_client

    account = json.dumps({"project_id": "p", "client_email": "push@p.iam.test",
                          "private_key": _pem(RSA_KEY), "token_uri": f"{google.url}/token"})
    for _client in two_user_client(env={"FCM_SERVICE_ACCOUNT": account, "FCM_HOST": google.url,
                                        "TZ": "Europe/Zurich"}):
        c = get_container()
        user = UserModel(user_id=BOB, days_per_week=3, goals=["hypertrophy"], locale="fr",
                         equipment=["barbell", "dumbbell", "cable", "machine", "body only"])
        push.add_device(user, "phone-1", "android", "Europe/Zurich")
        c.repo.save_user_model(user)
        plan = plan_service.create_plan(c.repo, get_catalog(), user)
        s = next(x for x in sorted(plan.all_sessions(), key=lambda x: x.date) if x.prescriptions)
        assert not morning.queue_push(c, BOB, s.date)  # switch off
        _on(c)
        assert morning.queue_push(c, BOB, s.date)
        waiting = next(p for p in c.repo.get_user_model(BOB).push_outbox if p.kind == push.MORNING)
        assert waiting.route == "/today"
        with i18n.use("fr"):
            assert waiting.text == morning.notification(s, c.repo.list_plans(BOB), {})
            assert waiting.text.startswith("C’est parti pour ta première séance\u00a0! Tout le corps aujourd’hui, ")


def _log(session, kg: float | None = None) -> None:
    session.status = SessionStatus.done
    if kg:
        session.prescriptions[0].actuals = [Actual(sets=3, reps=8, weight_kg=kg)]


def test_the_notification_says_what_makes_today_worth_it(client):  # noqa: F811
    plan = _plan(get_container())
    week = next(w for b in plan.blocks for w in b.weeks if len(w.sessions) >= 3)
    first, second, *rest = sorted(week.sessions, key=lambda s: s.date)
    for s in plan.all_sessions():
        for p in s.prescriptions:
            p.start_kg = None
    lead = second.prescriptions[0]
    lead.exercise_id, lead.display_name = "dumbbell_rear_lunge", "Dumbbell Rear Lunge"
    key = start_loads.norm(lead.display_name)

    def says(used: float | None = None) -> str:
        text = morning.notification(second, [plan], {key: used} if used else {})
        minutes = int(re.search(r"about (\d+) min", text)[1])  # type: ignore[index]
        assert minutes % 5 == 0 and abs(minutes - second.estimated_minutes) <= 2
        return text

    assert says().startswith("Day one, here we go! ")

    # Other days name the exercise it opens with, in two wordings by turns.
    _log(first)
    assert "today! You kick off with the rear lunge, and in about " in says()
    extra = second.model_copy(deep=True, update={"id": "extra", "ad_hoc": True})
    _log(extra)
    week.sessions.append(extra)
    assert says().startswith("Ready for today? ")
    assert says().endswith("and you're straight into the rear lunge.")

    # A weight above every one they used on it; not the same weight, nor a first try.
    lead.start_kg = 15
    assert "heaviest" not in says()
    assert "heaviest" not in says(15)
    assert says(12.5).startswith(
        "You've earned it: 15 kg on the rear lunge today, your heaviest yet! ")
    with i18n.use("fr"):
        assert morning.notification(second, [plan], {key: 12.5}).startswith(
            "C’est mérité\u00a0: 15 kg en fente ")

    # The only one left of the week; an extra workout doesn't count in the total.
    for s in rest:
        _log(s)
    n = len(rest) + 2
    assert says().startswith(f"One more workout and your week is complete, {n} out of {n}! ")
    rest[0].status = SessionStatus.skipped
    assert "week is complete" not in says()


def test_the_heaviest_weight_counts_logs_the_watch_and_what_they_said(client):  # noqa: F811
    cont = get_container()
    plan = _plan(cont)
    session = min(plan.all_sessions(), key=lambda s: s.date)
    session.prescriptions[0].display_name = "Goblet Squat"
    _log(session, 20)
    after = session.date + timedelta(days=1)

    def heaviest() -> float:
        return morning.heaviest_used(cont, U, [plan], after)["goblet_squat"]

    assert heaviest() == 20
    day = session.date - timedelta(days=400)
    at = datetime.combine(day, time(9), UTC)
    cont.repo.add_observation(Observation(
        user_id=U, source="garmin", external_id="set-1", kind=ObservationKind.activity, day=day,
        timestamp=at, payload={"type": "set", "exercise_name": "Goblet Squat", "reps": 8,
                               "weight_kg": 24}))
    assert heaviest() == 24
    now = clock.now()
    cont.repo.save_trait(ProfileTrait(
        user_id=U, key=start_loads.known_key("Goblet Squat"), value={"weight_kg": 28, "reps": 8},
        source=TraitSource.declared, first_seen=now, last_seen=now))
    assert heaviest() == 28


def test_exercises_go_by_their_everyday_name(client):  # noqa: F811
    from app.i18n_content import everyday_name

    for saved, said in {"Dumbbell Rear Lunge": "rear lunge", "Dumbbell Row": "dumbbell row",
                        "Barbell Bench Press - Medium Grip": "bench press",
                        "Romanian Deadlift": "Romanian deadlift", "T-Bar Row": "T-Bar row"}.items():
        assert everyday_name(None, saved) == said
    with i18n.use("fr"):
        assert everyday_name(None, "Squat arrière à la barre") == "squat arrière"
        assert everyday_name(None, "Curl à la barre") == "curl à la barre"
