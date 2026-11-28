"""The plan brief (app/coach/plan_brief.py): what the athlete told the coach, planned.

Plan doc "Coach that acts on everything athletes say", PR 4. "The deadlift matters most",
"Fridays I'm always wiped" and "I want to fix my posture" are kept as coach notes (PR 3)
with the typed fields the model read (exercise, weekday + effort, focus). Every build turns
them into planner inputs: the lift leads the days its pattern is trained, the tired day has
a set fewer per lift, and the focus area gets an exercise at the end of each workout.
"""

from __future__ import annotations

from datetime import date

import pytest

from app.coach import plan_brief, safety
from app.coach.plan_brief import PlanBrief
from app.coach.planner import generate_plan
from app.data.exercise_db import get_catalog
from app.models import CoachNote, UserModel
from app.models.user import ExperienceLevel

GYM = ["barbell", "dumbbell", "machine", "cable"]
START = date(2026, 1, 5)


def _user(**kw) -> UserModel:
    base = {"goals": ["build muscle"], "experience_level": ExperienceLevel.intermediate,
                "days_per_week": 3, "session_minutes": 60, "equipment": GYM}
    return UserModel(**{**base, **kw})


def _note(kind: str, text: str, **kw) -> CoachNote:
    return CoachNote(kind=kind, text=text, **kw)


def _full_weeks(plan):
    return [w for w in plan.blocks[0].weeks if not w.is_deload]


class TestFromNotes:
    def test_typed_fields_become_planner_inputs(self):
        brief = plan_brief.from_notes([
            _note("priority", "Deadlift matters most", exercise="deadlift"),
            _note("schedule_note", "Usually tired on Fridays", weekday="friday", effort="lighter"),
            _note("goal_detail", "Wants better posture", focus="posture"),
            _note("event", "Ski season starts in February", when="February"),
            _note("life_context", "New job"),
        ])
        assert brief == PlanBrief(priority=("deadlift",), lighter_days=frozenset({4}),
                                  focus=("posture",))

    def test_a_later_note_on_the_day_takes_the_lighter_day_back(self):
        brief = plan_brief.from_notes([
            _note("schedule_note", "Tired on Fridays", weekday="friday", effort="lighter"),
            _note("schedule_note", "Fridays are fine now", weekday="friday"),
        ])
        assert not brief.lighter_days

    def test_a_tired_weekday_read_as_life_context_still_counts(self):
        """Live eval heard_tired_fridays (2026-11-28): "by Friday I'm wiped from the work
        week" can come back as life context; the weekday and effort still plan it."""
        brief = plan_brief.from_notes([
            _note("life_context", "Wiped by Friday from work", weekday="friday",
                  effort="lighter"),
            _note("life_context", "Kids on Wednesdays", weekday="wednesday"),
        ])
        assert brief.lighter_days == frozenset({4})

    def test_no_notes_no_brief(self):
        assert not plan_brief.from_notes([])


class TestPlanned:
    def test_the_priority_lift_leads_a_workout_every_week(self):
        catalog = get_catalog()
        plan = generate_plan(_user(goals=["strength"]), catalog, weeks=4, start=START,
                             brief=PlanBrief(priority=("deadlift",)))
        for week in _full_weeks(plan):
            firsts = [s.prescriptions[0] for s in week.sessions]
            assert any(p.display_name == "Barbell Deadlift" for p in firsts), \
                [p.display_name for p in firsts]
        lead = next(p for s in plan.all_sessions() for p in s.prescriptions
                    if p.display_name == "Barbell Deadlift")
        assert any(w.rule == "selection.priority_lift.v1" for w in lead.why)
        assert safety.validate_plan(plan, catalog) == []

    def test_dumbbells_only_gets_the_dumbbell_version(self):
        plan = generate_plan(_user(equipment=["dumbbell"]), get_catalog(), weeks=4,
                             start=START, brief=PlanBrief(priority=("deadlift",)))
        firsts = {s.prescriptions[0].display_name for s in plan.all_sessions()}
        assert any("Dumbbell" in n and "Deadlift" in n for n in firsts), firsts

    def test_a_priority_an_injury_rules_out_changes_nothing(self):
        catalog = get_catalog()
        user = _user(injuries=["lower back"])
        plain = generate_plan(user, catalog, weeks=4, start=START)
        briefed = generate_plan(user, catalog, weeks=4, start=START,
                                brief=PlanBrief(priority=("deadlift",)))
        names = [[p.display_name for p in s.prescriptions] for s in briefed.all_sessions()]
        assert names == [[p.display_name for p in s.prescriptions] for s in plain.all_sessions()]

    @pytest.mark.parametrize("days", [3, 4])
    def test_the_tired_day_has_a_set_fewer_per_lift(self, days):
        catalog = get_catalog()
        user = _user(days_per_week=days)
        plain = generate_plan(user, catalog, weeks=4, start=START)
        friday = next(s.date.weekday() for s in plain.all_sessions()
                      if s.date.weekday() >= 3)  # the week's last workout day
        briefed = generate_plan(user, catalog, weeks=4, start=START,
                                brief=PlanBrief(lighter_days=frozenset({friday})))
        for week in _full_weeks(briefed):
            day = next(s for s in week.sessions if s.date.weekday() == friday)
            others = [s for s in week.sessions if s.date.weekday() != friday]
            sets = sum(p.sets for p in day.prescriptions)
            assert sets < sum(sum(p.sets for p in s.prescriptions) for s in others) / len(others)
            assert all(p.sets >= 2 for p in day.prescriptions)
            assert any(w.rule == "volume.lighter_day.v1" for w in day.why)
        assert safety.validate_plan(briefed, catalog) == []

    def test_posture_puts_upper_back_work_in_every_workout(self):
        catalog = get_catalog()
        plan = generate_plan(_user(equipment=["dumbbell"], days_per_week=2), catalog, weeks=4,
                             start=START, brief=PlanBrief(focus=("posture",)))
        for s in plan.all_sessions():
            assert any(w.rule == "selection.focus_area.v1" for p in s.prescriptions
                       for w in p.why), [p.display_name for p in s.prescriptions]
        assert safety.validate_plan(plan, catalog) == []

    def test_the_focus_pick_still_fits_the_workout_length(self):
        catalog = get_catalog()
        plan = generate_plan(_user(session_minutes=45), catalog, weeks=4, start=START,
                             brief=PlanBrief(focus=("posture",)))
        assert all(s.estimated_minutes <= 45 for s in plan.all_sessions()), \
            [s.estimated_minutes for s in plan.all_sessions()]


def test_create_plan_reads_the_coach_notes():
    """The build path every plan takes (first plan, start over, next block)."""
    from app.coach import plan_service
    from app.data.repository import InMemoryRepository

    repo = InMemoryRepository()
    user = _user(goals=["strength"], coach_notes=[
        _note("priority", "Deadlift matters most", exercise="deadlift")])
    repo.save_user_model(user)
    plan = plan_service.create_plan(repo, get_catalog(), user, start=START)
    assert any(s.prescriptions[0].display_name == "Barbell Deadlift"
               for s in plan.all_sessions())


class TestReadyMessage:
    """Plan PR 5: the ready message says what the brief did, read from the plan itself."""

    def test_the_ready_message_lists_what_the_brief_did(self):
        from app.coach.orchestrator import _plan_ready

        catalog = get_catalog()
        plan = generate_plan(_user(goals=["strength"], days_per_week=3), catalog, weeks=4,
                             start=START, brief=PlanBrief(priority=("deadlift",),
                                                          lighter_days=frozenset({4}),
                                                          focus=("posture",)))
        lines = plan_brief.ready_lines(plan)
        assert lines[0] == "**Barbell Deadlift** comes first in its workouts"
        assert "**Fridays** are lighter, one set fewer per lift" in lines
        assert lines[-1].endswith("at the end of each workout")
        ready = _plan_ready(plan, False, lines)
        assert "I also shaped it to what you asked for:\n- **Barbell Deadlift**" in ready

    def test_nothing_is_claimed_that_the_plan_doesnt_do(self):
        """A priority an injury rules out, or no brief at all: no lines."""
        catalog = get_catalog()
        blocked = generate_plan(_user(injuries=["lower back"]), catalog, weeks=4, start=START,
                                brief=PlanBrief(priority=("deadlift",)))
        assert plan_brief.ready_lines(blocked) == []
        plain = generate_plan(_user(), catalog, weeks=4, start=START)
        assert plan_brief.ready_lines(plain) == []
        from app.coach.orchestrator import _plan_ready

        assert "shaped" not in _plan_ready(plain, False, plan_brief.ready_lines(plain))
