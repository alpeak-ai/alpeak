"""How a week of 4+ days is split (split.push_pull_legs.v1, split.upper_lower.v1).

Thib (2026-12-04): Fitbod asks whether people want whole body, upper/lower or push/pull/legs
days, and every plan he got here was whole body. From 4 days a week the setup asks; the
coach's pick stays upper/lower, push/pull/legs is built when asked for, and no muscle is
trained two days running either way (the validator runs on every plan built here).
Keyless, real catalog and repository.
"""

from __future__ import annotations

from datetime import date

import pytest

from app.coach import onboarding, planner
from app.coach.planner import DAY_MUSCLES, day_kinds, generate_plan
from app.data.exercise_db import get_catalog
from app.data.repository import InMemoryRepository
from app.models import SINGLE_USER_ID, UserModel
from app.models.profile import PlanningInputs
from app.models.user import ExperienceLevel

CATALOG = get_catalog()
KITS = {
    "gym": ["barbell", "dumbbell", "cable", "machine", "bench", "pull-up bar", "body only"],
    "dumbbells": ["dumbbell", "bench", "body only"],
    "bands": ["bands", "body only"],
}


def _user(days: int, split: str | None, kit: str = "gym", goal: str = "build muscle") -> UserModel:
    return UserModel(user_id=SINGLE_USER_ID, goals=[goal], days_per_week=days,
                     equipment=KITS[kit], experience_level=ExperienceLevel.intermediate,
                     session_minutes=60, split_choice=split)


def test_day_kinds_follow_the_choice_and_the_days():
    assert day_kinds(3, "ppl") == ["full"] * 3  # up to 3 days: whole body, whatever was picked
    assert day_kinds(4, None) == ["upper", "lower", "upper", "lower"]
    assert day_kinds(4, "auto") == day_kinds(4, "upper_lower") == day_kinds(4, None)
    assert day_kinds(4, "ppl") == ["push", "legs", "pull", "legs"]
    assert day_kinds(5, "ppl") == ["push", "pull", "legs", "upper", "lower"]
    assert day_kinds(6, "ppl") == ["push", "pull", "legs"] * 2


@pytest.mark.parametrize("days", [4, 5, 6])
@pytest.mark.parametrize("kit", list(KITS))
def test_push_pull_legs_days_train_only_their_muscles(days: int, kit: str):
    plan = generate_plan(_user(days, "ppl", kit), CATALOG, weeks=4, start=date(2026, 12, 7))
    week = plan.blocks[0].weeks[0]
    focus = [s.focus for s in week.sessions]
    assert {"push", "pull", "legs"} <= set(focus)
    for s in week.sessions:
        assert s.prescriptions, f"{s.focus} on {s.date} is empty"
        allowed = DAY_MUSCLES.get({"upper_body": "upper", "lower_body": "lower"}.get(s.focus, s.focus))
        assert allowed is not None
        for p in s.prescriptions:
            ex = CATALOG.get(p.exercise_id)
            assert ex is not None and set(ex.primary_muscles) <= allowed, (s.focus, ex.name)
    assert "push, pull and legs" in plan.title


def test_a_push_day_has_more_than_one_push_and_says_why():
    plan = generate_plan(_user(6, "ppl"), CATALOG, weeks=4, start=date(2026, 12, 7))
    push = next(s for s in plan.blocks[0].weeks[0].sessions if s.focus == "push")
    assert len(push.prescriptions) >= 4
    assert push.why[0].rule == "split.push_pull_legs.v1"


@pytest.mark.parametrize("split", [None, "auto", "upper_lower"])
def test_the_coach_pick_is_upper_and_lower_days(split: str | None):
    plan = generate_plan(_user(4, split), CATALOG, weeks=4, start=date(2026, 12, 7))
    assert [s.focus for s in plan.blocks[0].weeks[0].sessions] == [
        "upper_body", "lower_body", "upper_body", "lower_body"]


def test_setup_asks_it_after_workout_length_and_keeps_the_answer():
    repo = InMemoryRepository()
    user = repo.get_user_model(SINGLE_USER_ID)
    qs = onboarding.form(user, PlanningInputs())
    split = next(q for q in qs if q.step == "split")
    assert [c.value for c in split.choices] == ["auto", "upper_lower", "ppl"]
    assert split.preselected == []
    applied = onboarding.apply_form(repo, user, {"days_per_week": ["4"], "session_minutes": ["45"],
                                                 "split": ["ppl"]})
    assert "split" in applied and user.split_choice == "ppl"
    assert next(q for q in onboarding.form(user, PlanningInputs())
                if q.step == "split").preselected == ["ppl"]
    onboarding.apply_form(repo, user, {"split": ["whatever"]})
    assert user.split_choice == "ppl"


def test_the_recap_says_what_push_pull_legs_on_4_days_trains():
    user = _user(4, "ppl")
    r = onboarding.recap(user, PlanningInputs())
    assert "push, pull and legs" in r.plan
    assert "legs twice a week and the rest once" in r.why
    assert planner.wants_ppl(5, "ppl") and not planner.wants_ppl(3, "ppl")
    assert "twice a week" in onboarding.recap(_user(5, "ppl"), PlanningInputs()).why
