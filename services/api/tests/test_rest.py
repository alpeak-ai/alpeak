"""Rest prescription: the rules, timed work and circuits.

Real objects only: the seed exercise catalog and the real planner.
"""

from __future__ import annotations

from datetime import date

import pytest

from app.coach import rest
from app.coach.adaptation import apply_diff
from app.coach.planner import generate_plan
from app.data.exercise_db import ExerciseCatalog
from app.models import (
    Block,
    DiffOp,
    DiffOpType,
    Plan,
    PlanDiff,
    Prescription,
    Session,
    UserModel,
    Week,
)
from app.models.plan import WarmUpStyle

CATALOG = ExerciseCatalog.load()


def _presc(ex_id: str, **kw) -> Prescription:
    ex = CATALOG.get(ex_id)
    assert ex is not None, ex_id
    return Prescription(exercise_id=ex.id, display_name=ex.name, rep_low=6, rep_high=10, **kw)


class TestRestRules:
    @pytest.mark.parametrize(
        "goal,band",
        [("get stronger", "strength"), ("Strength", "strength"), ("build muscle", "hypertrophy"),
         ("general fitness", "conditioning"), ("lose fat", "conditioning"), (None, "conditioning"),
         ("run my first 5K", "conditioning")],
    )
    def test_goal_band(self, goal, band):
        assert rest.goal_band(goal) == band

    def test_heavy_barbell_squat_rests_longest_for_strength(self):
        p = _presc("barbell_back_squat")
        sq = CATALOG.get("barbell_back_squat")
        assert rest.rest_between_sets(sq, p, goal="get stronger", main=False) == 180
        assert rest.rest_between_sets(sq, p, goal="build muscle", main=False) == 150
        assert rest.rest_between_sets(sq, p, goal="general fitness", main=False) == 120

    def test_isolation_and_holds_rest_less(self):
        ext = CATALOG.get("leg_extensions")
        p = _presc("leg_extensions")
        assert rest.rest_between_sets(ext, p, goal="build muscle", main=False) == 75
        plank = Prescription(exercise_id="plank", display_name="Plank")
        assert rest.rest_between_sets(CATALOG.get("plank"), plank, goal="build muscle",
                                      main=False) == 60

    def test_low_reps_count_as_heavy_and_easy_sets_recover_faster(self):
        bench = CATALOG.get("dumbbell_bench_press") or CATALOG.get("barbell_bench_press")
        heavy = _presc(bench.id, intensity_value=1)
        heavy.rep_low = 3
        assert rest.lift_class(bench, heavy, main=False) == "heavy"
        easy = _presc(bench.id, intensity_value=3)
        normal = _presc(bench.id, intensity_value=1)
        assert (
            rest.rest_between_sets(bench, easy, goal="build muscle", main=False)
            < rest.rest_between_sets(bench, normal, goal="build muscle", main=False)
        )

    def test_assign_rests_transitions_and_supersets(self):
        s = Session(date=date(2026, 1, 5), prescriptions=[
            _presc("barbell_back_squat"),
            _presc("leg_extensions"),
            _presc("leg_extensions", superset_group="A"),
            _presc("leg_extensions", superset_group="A"),
        ])
        rest.assign_rests(s, CATALOG, "build muscle")
        sq, ext, a, b = s.prescriptions
        assert sq.rest_seconds == 150 and sq.rest_after_seconds == 150
        assert ext.rest_seconds == 75 and ext.rest_after_seconds == 90  # floor for setup
        assert a.rest_seconds == b.rest_seconds == rest.SUPERSET_ROUND_REST["hypertrophy"]
        assert a.rest_after_seconds == 0 and b.rest_after_seconds is None
        assert rest.rest_issues(s) == []

    def test_estimated_minutes_counts_sets_and_rests(self):
        s = Session(date=date(2026, 1, 5), prescriptions=[
            _presc("barbell_back_squat", sets=3, rest_seconds=120, rest_after_seconds=120),
            _presc("leg_extensions", sets=2, rest_seconds=60),
        ])
        # work: 3×32 + 2×32 = 160 s; rest: 2×120 + 120 + 1×60 = 420 s → 580 s, plus the
        # 5-minute warm-up (no warm-up sets before moderate sets), rounded up to the minute
        assert s.warm_up_seconds >= 300
        assert s.estimated_minutes == -(-(580 + s.warm_up_seconds) // 60)
        s.warm_up_style = WarmUpStyle(skip=True)
        assert s.estimated_minutes == 10

    def test_generated_plan_has_rests_everywhere(self):
        user = UserModel(goals=["get stronger"], days_per_week=3,
                         equipment=["barbell", "dumbbell", "cable", "machine", "body only"])
        plan = generate_plan(user, CATALOG, weeks=4, start=date(2026, 1, 5))
        for s in plan.all_sessions():
            assert rest.rest_issues(s) == []

    def test_swap_rederives_the_session_rests(self):
        user = UserModel(goals=["get stronger"], days_per_week=3,
                         equipment=["barbell", "dumbbell", "cable", "machine", "body only"])
        plan = generate_plan(user, CATALOG, weeks=4, start=date(2026, 1, 5))
        s = plan.all_sessions()[0]
        main = s.prescriptions[0]
        assert main.rest_seconds == 180
        diff = PlanDiff(ops=[DiffOp(
            op=DiffOpType.swap_exercise, session_id=s.id, prescription_id=main.id,
            new_exercise_id="leg_extensions", new_display_name="Leg Extensions",
        )])
        out = apply_diff(plan, diff, CATALOG)
        swapped = out.all_sessions()[0].prescriptions[0]
        assert swapped.rest_seconds == 90  # isolation, strength band


def test_plan_json_roundtrip_keeps_rests():
    p = _presc("barbell_back_squat", rest_seconds=180, rest_after_seconds=150)
    plan = Plan(title="t", blocks=[Block(name="b", goal="g", weeks=[
        Week(index=1, sessions=[Session(date=date(2026, 1, 5), prescriptions=[p])])])])
    back = Plan.model_validate(plan.model_dump(mode="json"))
    q = back.all_sessions()[0].prescriptions[0]
    assert (q.rest_seconds, q.rest_after_seconds) == (180, 150)
    assert back.all_sessions()[0].estimated_minutes == plan.all_sessions()[0].estimated_minutes


# ------------------------------------------------------------ timed work and circuits


def _timed(ex_id: str, secs: int, **kw) -> Prescription:
    ex = CATALOG.get(ex_id)
    assert ex is not None, ex_id
    return Prescription(exercise_id=ex.id, display_name=ex.name, work_seconds=secs, **kw)


class TestTimedCircuits:
    def test_a_circuit_keeps_the_stated_pause_and_rests_once_per_round(self):
        session = Session(date=date(2026, 1, 5), prescriptions=[
            _presc("barbell_back_squat", sets=3),
            *(_timed(x, 60, sets=3, superset_group="C", rest_override_seconds=30)
              for x in ("lying_leg_raise", "russian_twist", "plank")),
        ])
        rest.assign_rests(session, CATALOG, "build muscle")
        squat, raise_, twist, plank = session.prescriptions
        assert squat.rest_after_seconds == 150  # transition into the circuit
        assert [raise_.rest_after_seconds, twist.rest_after_seconds] == [30, 30]
        assert plank.rest_seconds == 30 and plank.rest_after_seconds is None
        assert rest.rest_issues(session) == []
        # 3 × 150 s squat rests... the circuit: 3 rounds × (180 s work + 60 s pauses)
        # + 2 × 30 s between rounds = 780 s
        squat_part = 3 * 4 * 8 + 2 * squat.rest_seconds + 150
        assert session.estimated_minutes == -(-(squat_part + 780 + session.warm_up_seconds) // 60)

    def test_without_a_stated_pause_a_circuit_goes_straight_on(self):
        session = Session(date=date(2026, 1, 5), prescriptions=[
            _timed(x, 45, sets=2, superset_group="A")
            for x in ("bicycle_crunch", "side_plank", "dead_bug")
        ])
        rest.assign_rests(session, CATALOG, "build muscle")
        a, b, c = session.prescriptions
        assert a.rest_after_seconds == b.rest_after_seconds == 0
        assert c.rest_seconds == rest.SUPERSET_ROUND_REST["hypertrophy"]

    def test_short_interval_rests_pass_the_validator(self):
        session = Session(date=date(2026, 1, 5), prescriptions=[
            _timed("mountain_climbers", 40, sets=6, rest_override_seconds=20),
        ])
        rest.assign_rests(session, CATALOG, None)
        assert session.prescriptions[0].rest_seconds == 20
        assert rest.rest_issues(session) == []
