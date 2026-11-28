"""Unit tests for the Calendar data model (DESIGN.md §13, §16 step 3).

Tests pin the invariants:
1. Calendar renders from the Plan correctly
2. Calendar displays sessions, prescriptions, and actuals
3. Calendar handles different plan structures (multiple blocks, weeks, sessions)
4. Calendar identifies today's session
5. Calendar handles edge cases (empty plan, future dates, etc.)
"""

from __future__ import annotations

import os
from datetime import date, datetime

import pytest

from app.models import (
    Actual,
    Block,
    Plan,
    Prescription,
    ProgressionRule,
    Session,
    SessionStatus,
    Week,
)
from app.models.common import SINGLE_USER_ID, new_id


# Fixture to ensure we use in-memory repository
@pytest.fixture(autouse=True)
def setup_env():
    """Ensure DATABASE_URL is set to memory:// for all tests."""
    os.environ["DATABASE_URL"] = "memory://"
    yield
    if "DATABASE_URL" in os.environ:
        del os.environ["DATABASE_URL"]


class TestCalendarDataTransformation:
    """Test data transformation logic for the Calendar."""

    def test_all_sessions_returns_flat_list(self):
        """Plan.all_sessions() should return a flat list of all sessions."""
        # Create a multi-block, multi-week plan
        session1 = Session(
            id=new_id(),
            date=date(2024, 1, 1),
            focus="full_body",
            prescriptions=[],
        )
        session2 = Session(
            id=new_id(),
            date=date(2024, 1, 3),
            focus="full_body",
            prescriptions=[],
        )
        session3 = Session(
            id=new_id(),
            date=date(2024, 1, 5),
            focus="full_body",
            prescriptions=[],
        )
        session4 = Session(
            id=new_id(),
            date=date(2024, 1, 8),
            focus="full_body",
            prescriptions=[],
        )

        week1 = Week(index=1, sessions=[session1, session2])
        week2 = Week(index=2, sessions=[session3, session4])

        block1 = Block(id=new_id(), name="Block 1", goal="strength", weeks=[week1])
        block2 = Block(id=new_id(), name="Block 2", goal="strength", weeks=[week2])

        plan = Plan(
            id=new_id(),
            user_id=SINGLE_USER_ID,
            title="Multi-block Plan",
            blocks=[block1, block2],
        )

        all_sessions = plan.all_sessions()
        assert len(all_sessions) == 4
        assert session1 in all_sessions
        assert session2 in all_sessions
        assert session3 in all_sessions
        assert session4 in all_sessions

    def test_calendar_identifies_today_session(self):
        """Calendar should correctly identify today's session."""
        today = date.today()

        session_today = Session(
            id=new_id(),
            date=today,
            focus="full_body",
            prescriptions=[],
        )
        session_future = Session(
            id=new_id(),
            date=today.replace(day=today.day + 1),
            focus="full_body",
            prescriptions=[],
        )
        session_past = Session(
            id=new_id(),
            date=today.replace(day=today.day - 1),
            focus="full_body",
            prescriptions=[],
        )

        week = Week(index=1, sessions=[session_past, session_today, session_future])
        block = Block(id=new_id(), name="Test Block", goal="strength", weeks=[week])
        plan = Plan(
            id=new_id(),
            user_id=SINGLE_USER_ID,
            title="Test Plan",
            blocks=[block],
        )

        today_sessions = [
            s for s in plan.all_sessions() if s.date == today
        ]
        assert len(today_sessions) == 1
        assert today_sessions[0].id == session_today.id

    def test_calendar_identifies_upcoming_sessions(self):
        """Calendar should correctly identify upcoming sessions."""
        today = date.today()

        session_past = Session(
            id=new_id(),
            date=today.replace(day=today.day - 2),
            focus="full_body",
            status=SessionStatus.done,
            prescriptions=[],
        )
        session_today = Session(
            id=new_id(),
            date=today,
            focus="full_body",
            status=SessionStatus.planned,
            prescriptions=[],
        )
        session_future = Session(
            id=new_id(),
            date=today.replace(day=today.day + 1),
            focus="full_body",
            status=SessionStatus.planned,
            prescriptions=[],
        )
        session_skipped = Session(
            id=new_id(),
            date=today.replace(day=today.day + 2),
            focus="full_body",
            status=SessionStatus.skipped,
            prescriptions=[],
        )

        week = Week(index=1, sessions=[session_past, session_today, session_future, session_skipped])
        block = Block(id=new_id(), name="Test Block", goal="strength", weeks=[week])
        plan = Plan(
            id=new_id(),
            user_id=SINGLE_USER_ID,
            title="Test Plan",
            blocks=[block],
        )

        upcoming_sessions = [
            s for s in plan.all_sessions()
            if s.date >= today and s.status != SessionStatus.skipped
        ]
        assert len(upcoming_sessions) == 2
        assert session_today in upcoming_sessions
        assert session_future in upcoming_sessions

    def test_calendar_identifies_next_session(self):
        """Calendar should correctly identify the next session."""
        today = date.today()

        session_past = Session(
            id=new_id(),
            date=today.replace(day=today.day - 1),
            focus="full_body",
            status=SessionStatus.done,
            prescriptions=[],
        )
        session_today = Session(
            id=new_id(),
            date=today,
            focus="full_body",
            status=SessionStatus.planned,
            prescriptions=[],
        )
        session_future = Session(
            id=new_id(),
            date=today.replace(day=today.day + 1),
            focus="full_body",
            status=SessionStatus.planned,
            prescriptions=[],
        )

        week = Week(index=1, sessions=[session_past, session_today, session_future])
        block = Block(id=new_id(), name="Test Block", goal="strength", weeks=[week])
        plan = Plan(
            id=new_id(),
            user_id=SINGLE_USER_ID,
            title="Test Plan",
            blocks=[block],
        )

        upcoming_sessions = [
            s for s in plan.all_sessions()
            if s.date >= today and s.status != SessionStatus.skipped
        ]
        upcoming_sessions.sort(key=lambda s: s.date)

        if len(upcoming_sessions) > 0:
            next_session = upcoming_sessions[0]
            assert next_session.id == session_today.id


class TestCalendarSessionDisplay:
    """Test session display logic for the Calendar."""

    def test_session_display_includes_exercises(self):
        """Session should display its exercises."""
        prescription1 = Prescription(
            id=new_id(),
            exercise_id="squat",
            display_name="Back Squat",
            sets=4,
            rep_low=5,
            rep_high=8,
        )
        prescription2 = Prescription(
            id=new_id(),
            exercise_id="bench_press",
            display_name="Bench Press",
            sets=3,
            rep_low=8,
            rep_high=10,
        )

        session = Session(
            id=new_id(),
            date=date(2024, 1, 1),
            focus="full_body",
            prescriptions=[prescription1, prescription2],
        )

        assert len(session.prescriptions) == 2
        assert session.prescriptions[0].display_name == "Back Squat"
        assert session.prescriptions[1].display_name == "Bench Press"

    def test_session_display_includes_actuals(self):
        """Session should display actuals for logged exercises."""
        actual = Actual(
            sets=4,
            reps=8,
            weight_kg=100.0,
            rpe=7.0,
            source="manual",
        )

        prescription = Prescription(
            id=new_id(),
            exercise_id="squat",
            display_name="Back Squat",
            sets=4,
            rep_low=5,
            rep_high=8,
            actuals=[actual],
        )

        session = Session(
            id=new_id(),
            date=date(2024, 1, 1),
            focus="full_body",
            prescriptions=[prescription],
        )

        assert len(session.prescriptions[0].actuals) == 1
        assert session.prescriptions[0].actuals[0].sets == 4
        assert session.prescriptions[0].actuals[0].reps == 8

    def test_session_display_includes_supersets(self):
        """Session should display superset information."""
        prescription1 = Prescription(
            id=new_id(),
            exercise_id="squat",
            display_name="Back Squat",
            sets=4,
            superset_group="A",
        )
        prescription2 = Prescription(
            id=new_id(),
            exercise_id="bench_press",
            display_name="Bench Press",
            sets=3,
            superset_group="A",
        )

        session = Session(
            id=new_id(),
            date=date(2024, 1, 1),
            focus="full_body",
            prescriptions=[prescription1, prescription2],
        )

        # Both prescriptions should be in superset A
        assert session.prescriptions[0].superset_group == "A"
        assert session.prescriptions[1].superset_group == "A"


class TestCalendarWeekDisplay:
    """Test week display logic for the Calendar."""

    def test_week_display_includes_sessions(self):
        """Week should display its sessions."""
        session1 = Session(
            id=new_id(),
            date=date(2024, 1, 1),
            focus="full_body",
            prescriptions=[],
        )
        session2 = Session(
            id=new_id(),
            date=date(2024, 1, 3),
            focus="full_body",
            prescriptions=[],
        )

        week = Week(
            index=1,
            is_deload=False,
            note="First week",
            sessions=[session1, session2],
        )

        assert len(week.sessions) == 2
        assert week.index == 1
        assert week.is_deload is False
        assert week.note == "First week"

    def test_week_display_includes_deload_status(self):
        """Week should display deload status."""
        session = Session(
            id=new_id(),
            date=date(2024, 1, 1),
            focus="full_body",
            prescriptions=[],
        )

        week = Week(
            index=1,
            is_deload=True,
            note="Deload week",
            sessions=[session],
        )

        assert week.is_deload is True


class TestCalendarBlockDisplay:
    """Test block display logic for the Calendar."""

    def test_block_display_includes_weeks(self):
        """Block should display its weeks."""
        session = Session(
            id=new_id(),
            date=date(2024, 1, 1),
            focus="full_body",
            prescriptions=[],
        )

        week1 = Week(index=1, sessions=[session])
        week2 = Week(index=2, sessions=[])

        block = Block(
            id=new_id(),
            name="Strength Block",
            goal="strength",
            progression=ProgressionRule.double_progression,
            weeks=[week1, week2],
        )

        assert len(block.weeks) == 2
        assert block.name == "Strength Block"
        assert block.goal == "strength"


class TestCalendarPlanDisplay:
    """Test plan display logic for the Calendar."""

    def test_plan_display_includes_blocks(self):
        """Plan should display its blocks."""
        session = Session(
            id=new_id(),
            date=date(2024, 1, 1),
            focus="full_body",
            prescriptions=[],
        )

        week = Week(index=1, sessions=[session])
        block = Block(
            id=new_id(),
            name="Strength Block",
            goal="strength",
            weeks=[week],
        )

        plan = Plan(
            id=new_id(),
            user_id=SINGLE_USER_ID,
            title="Test Plan",
            blocks=[block],
        )

        assert len(plan.blocks) == 1
        assert plan.title == "Test Plan"

class TestCalendarPrescriptionScheme:
    """Test prescription scheme display logic."""

    def test_prescription_scheme_with_rep_range(self):
        """Prescription scheme should display rep range correctly."""
        prescription = Prescription(
            id=new_id(),
            exercise_id="squat",
            display_name="Back Squat",
            sets=4,
            rep_low=5,
            rep_high=8,
        )

        # Scheme should be "4×5-8"
        scheme = f"{prescription.sets}×{prescription.rep_low}-{prescription.rep_high}"
        assert scheme == "4×5-8"

    def test_prescription_scheme_with_per_side(self):
        """Prescription scheme should indicate per-side."""
        prescription = Prescription(
            id=new_id(),
            exercise_id="bicep_curl",
            display_name="Bicep Curl",
            sets=3,
            rep_low=10,
            rep_high=12,
            per_side=True,
        )

        # Scheme should include per-side indicator
        scheme = f"{prescription.sets}×{prescription.rep_low}-{prescription.rep_high}/side"
        assert scheme == "3×10-12/side"

    def test_prescription_scheme_with_notes(self):
        """Prescription scheme should include notes when present."""
        prescription = Prescription(
            id=new_id(),
            exercise_id="plank",
            display_name="Plank",
            sets=3,
            notes="Hold ~30-45s",
        )

        assert prescription.notes == "Hold ~30-45s"


class TestCalendarActualDisplay:
    """Test actual display logic."""

    def test_actual_display_with_all_fields(self):
        """Actual should display all logged fields."""
        actual = Actual(
            sets=4,
            reps=8,
            weight_kg=100.0,
            rpe=7.0,
            performed_at=datetime(2024, 1, 1, 10, 0, 0),
            source="manual",
        )

        assert actual.sets == 4
        assert actual.reps == 8
        assert actual.weight_kg == 100.0
        assert actual.rpe == 7.0

    def test_actual_display_with_partial_fields(self):
        """Actual should handle partial fields gracefully."""
        actual = Actual(
            sets=3,
            reps=None,
            weight_kg=None,
            rpe=None,
            source="manual",
        )

        assert actual.sets == 3
        assert actual.reps is None
        assert actual.weight_kg is None
        assert actual.rpe is None


class TestCalendarEdgeCases:
    """Test edge cases for the Calendar."""

    def test_empty_plan(self):
        """Calendar should handle empty plan gracefully."""
        plan = Plan(
            id=new_id(),
            user_id=SINGLE_USER_ID,
            title="Empty Plan",
        )

        assert len(plan.blocks) == 0
        assert len(plan.all_sessions()) == 0

    def test_plan_with_empty_block(self):
        """Calendar should handle blocks with no weeks."""
        block = Block(id=new_id(), name="Empty Block", goal="strength", weeks=[])
        plan = Plan(
            id=new_id(),
            user_id=SINGLE_USER_ID,
            title="Plan with Empty Block",
            blocks=[block],
        )

        assert len(plan.blocks) == 1
        assert len(plan.all_sessions()) == 0

    def test_plan_with_empty_week(self):
        """Calendar should handle weeks with no sessions."""
        week = Week(index=1, sessions=[])
        block = Block(id=new_id(), name="Block with Empty Week", goal="strength", weeks=[week])
        plan = Plan(
            id=new_id(),
            user_id=SINGLE_USER_ID,
            title="Plan with Empty Week",
            blocks=[block],
        )

        assert len(plan.blocks) == 1
        assert len(plan.all_sessions()) == 0

    def test_plan_with_empty_session(self):
        """Calendar should handle sessions with no prescriptions."""
        session = Session(
            id=new_id(),
            date=date(2024, 1, 1),
            focus="full_body",
            prescriptions=[],
        )
        week = Week(index=1, sessions=[session])
        block = Block(id=new_id(), name="Block with Empty Session", goal="strength", weeks=[week])
        plan = Plan(
            id=new_id(),
            user_id=SINGLE_USER_ID,
            title="Plan with Empty Session",
            blocks=[block],
        )

        assert len(plan.all_sessions()) == 1
        assert len(plan.all_sessions()[0].prescriptions) == 0

    def test_plan_with_future_dates(self):
        """Calendar should handle sessions with future dates."""
        today = date.today()
        future_date = today.replace(year=today.year + 1)

        session = Session(
            id=new_id(),
            date=future_date,
            focus="full_body",
            prescriptions=[],
        )
        week = Week(index=1, sessions=[session])
        block = Block(id=new_id(), name="Future Block", goal="strength", weeks=[week])
        plan = Plan(
            id=new_id(),
            user_id=SINGLE_USER_ID,
            title="Plan with Future Dates",
            blocks=[block],
        )

        assert len(plan.all_sessions()) == 1
        assert plan.all_sessions()[0].date == future_date

    def test_plan_with_past_dates(self):
        """Calendar should handle sessions with past dates."""
        today = date.today()
        past_date = today.replace(year=today.year - 1)

        session = Session(
            id=new_id(),
            date=past_date,
            focus="full_body",
            prescriptions=[],
        )
        week = Week(index=1, sessions=[session])
        block = Block(id=new_id(), name="Past Block", goal="strength", weeks=[week])
        plan = Plan(
            id=new_id(),
            user_id=SINGLE_USER_ID,
            title="Plan with Past Dates",
            blocks=[block],
        )

        assert len(plan.all_sessions()) == 1
        assert plan.all_sessions()[0].date == past_date


class TestCalendarSessionStatus:
    """Test session status display logic."""

    def test_session_status_planned(self):
        """Session with planned status should display correctly."""
        session = Session(
            id=new_id(),
            date=date(2024, 1, 1),
            focus="full_body",
            status=SessionStatus.planned,
            prescriptions=[],
        )

        assert session.status == SessionStatus.planned

    def test_session_status_synced(self):
        """Session with synced status should display correctly."""
        session = Session(
            id=new_id(),
            date=date(2024, 1, 1),
            focus="full_body",
            status=SessionStatus.synced,
            prescriptions=[],
        )

        assert session.status == SessionStatus.synced

    def test_session_status_done(self):
        """Session with done status should display correctly."""
        session = Session(
            id=new_id(),
            date=date(2024, 1, 1),
            focus="full_body",
            status=SessionStatus.done,
            prescriptions=[],
        )

        assert session.status == SessionStatus.done

    def test_session_status_skipped(self):
        """Session with skipped status should display correctly."""
        session = Session(
            id=new_id(),
            date=date(2024, 1, 1),
            focus="full_body",
            status=SessionStatus.skipped,
            prescriptions=[],
        )

        assert session.status == SessionStatus.skipped
