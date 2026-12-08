"""Warm-ups (warmup.general.v1, warmup.lighter_sets.v1, warmup.who.v1): what each workout
starts with, the lighter sets before its lifts, and the time both take."""
from datetime import date

from app.data.exercise_db import ExerciseCatalog
from app.models import Prescription, Session, warm_up
from app.models.plan import WarmUpStyle

CATALOG = ExerciseCatalog.load()


def _presc(ex_id: str, **kw) -> Prescription:
    ex = CATALOG.get(ex_id)
    assert ex is not None, ex_id
    kw.setdefault("rep_low", 8)
    kw.setdefault("rep_high", 10)
    return Prescription(exercise_id=ex.id, display_name=ex.name, sets=3, **kw)


def _session(*ps: Prescription, **style) -> Session:
    return Session(date=date(2026, 1, 5), prescriptions=list(ps),
                   warm_up_style=WarmUpStyle(**style) if style else None)


def test_a_lifting_day_starts_with_cardio_then_moves_for_its_lifts():
    s = _session(_presc("barbell_back_squat"), _presc("barbell_bench_press"))
    warm = s.warm_up
    assert warm is not None and warm.minutes == 5
    kinds = [step.kind for step in warm.steps]
    assert kinds[0] == "cardio" and kinds[1:] == ["move"] * 3
    moves = {step.exercise_id for step in warm.steps[1:]}
    assert moves & set(warm_up.MOVES["lower"]) and moves & set(warm_up.MOVES["push"])
    assert sum(step.seconds for step in warm.steps) == 300


def test_no_warm_up_when_skipped_or_when_the_day_starts_with_cardio():
    assert _session(_presc("barbell_back_squat"), skip=True).warm_up is None
    assert _session(_presc("stationary_bike"), _presc("barbell_back_squat")).warm_up is None


def test_older_lifters_get_a_longer_gentler_warm_up():
    warm = _session(_presc("goblet_squat"), older=True).warm_up
    assert warm is not None and warm.minutes == 9
    assert not {s.exercise_id for s in warm.steps} & warm_up.FLOOR_MOVES
    assert any(w.variant == "older" for w in warm.why)


def test_after_birth_starts_with_breathing_unless_the_workout_ends_with_it():
    warm = _session(_presc("goblet_squat"), after_birth=True).warm_up
    assert warm is not None and warm.steps[0].exercise_id == warm_up.BREATHING
    ends = _session(_presc("goblet_squat"), _presc(warm_up.BREATHING), after_birth=True)
    assert ends.warm_up is not None
    assert warm_up.BREATHING not in {s.exercise_id for s in ends.warm_up.steps}


def test_heavy_first_lift_climbs_in_three_sets_and_a_new_region_gets_one():
    squat = _presc("barbell_back_squat", rep_low=4, rep_high=6, start_kg=80)
    bench = _presc("barbell_bench_press", start_kg=50)
    lunge = _presc("barbell_lunge", rep_low=4, rep_high=6, start_kg=40)
    sets = _session(squat, bench, lunge).lighter_sets
    assert [(x.kg, x.reps) for x in sets[squat.id]] == [(32.5, 8), (47.5, 5), (65.0, 3)]
    assert [(x.kg, x.reps) for x in sets[bench.id]] == [(30.0, 5)]
    # heavy, but the legs are already warm from the squat: one set
    assert [(x.kg, x.reps) for x in sets[lunge.id]] == [(25.0, 5)]


def test_lighter_sets_never_go_below_the_bar_and_can_be_cut_back():
    light = _presc("barbell_back_squat", rep_low=4, rep_high=6, start_kg=30)
    # 40% and 60% of 30 kg both round up to the empty bar: one set at 20, then 25
    assert [x.kg for x in _session(light).lighter_sets[light.id]] == [20.0, 25.0]
    squat = _presc("barbell_back_squat", rep_low=4, rep_high=6, start_kg=80)
    bench = _presc("barbell_bench_press", start_kg=50)
    heavy_only = _session(squat, bench, lighter="heavy").lighter_sets
    assert list(heavy_only) == [squat.id]
    assert _session(squat, bench, lighter="none").lighter_sets == {}


def test_the_warm_up_counts_in_the_workout_length():
    squat = _presc("barbell_back_squat", rep_low=4, rep_high=6, start_kg=80)
    s = _session(squat)
    # 5 min general + 3 lighter sets (8+5+3 reps x 4 s) + 2 x 30 s + 90 s before work
    assert s.warm_up_seconds == 300 + 16 * 4 + 60 + 90
    skipped = _session(squat, skip=True)
    assert s.estimated_minutes - skipped.estimated_minutes in (8, 9)


def test_the_log_keeps_whether_the_warm_up_was_done_but_not_its_lighter_sets():
    from app.coach import session_log
    from app.coach.planner import generate_plan
    from app.models import UserModel

    user = UserModel(goals=["get stronger"], days_per_week=3, equipment=["barbell", "body only"])
    plan = generate_plan(user, CATALOG, weeks=4, start=date(2026, 1, 5))
    s = plan.all_sessions()[0]
    assert s.warm_up_done is None
    session_log.log_session(plan, s.id, {}, warm_up="skipped")
    assert s.warm_up_done is False
    session_log.log_session(plan, s.id, {}, warm_up="done")
    assert s.warm_up_done is True
    assert all(not p.actuals for p in s.prescriptions)
