"""The coach changes the warm-up (warmup.adjust.v1): skip, shorter, longer, moves only or
back to normal, for one workout or the rest of the plan; a rough check-in adds a few easy
minutes; skipping it again and again shortens the next ones, once, with Undo."""

from __future__ import annotations

from datetime import date, timedelta

import pytest

from app import rulebook
from app.coach import (
    card_summary,
    change_commit,
    plan_service,
    readiness_ease,
    session_edit,
    warm_up_skips,
)
from app.coach.adaptation import ShortLoopOp, ShortLoopProposal, _resolve_short_loop, apply_diff
from app.data.exercise_db import get_catalog
from app.data.repository import InMemoryRepository
from app.models import DiffOpType, SessionStatus, UserModel, warm_up
from app.models.plan import WarmUpStyle
from app.models.readiness import ReadinessEntry
from app.tenancy import conversation_key

MONDAY = date(2026, 11, 2)
GEAR = ["barbell", "dumbbell", "cable", "machine", "body only"]


@pytest.fixture(scope="module")
def catalog():
    return get_catalog()


def _setup(catalog, locale: str | None = None):
    repo = InMemoryRepository()
    user = UserModel(days_per_week=3, goals=["hypertrophy"], equipment=GEAR, locale=locale)
    repo.save_user_model(user)
    plan = plan_service.create_plan(repo, catalog, user, start=MONDAY)
    return repo, user, plan


def _sessions(plan):
    return sorted(plan.all_sessions(), key=lambda s: s.date)


def _context(plan) -> dict:
    return {"sessions": [{"session_id": s.id, "prescriptions": []} for s in plan.all_sessions()]}


def _adjust() -> dict:
    return rulebook.get().rule("warmup.adjust.v1").then


def test_each_change_reads_as_the_athlete_asked():
    base = WarmUpStyle()
    assert warm_up.changed(base, "skip").skip  # type: ignore[union-attr]
    shorter = warm_up.changed(base, "shorter")
    assert shorter is not None and shorter.shortened and not shorter.skip
    longer = warm_up.changed(shorter, "longer")
    assert longer is not None and not longer.shortened
    assert longer.extra_minutes == _adjust()["cold_extra_minutes"]
    assert warm_up.changed(base, "moves_only").moves_only  # type: ignore[union-attr]
    back = warm_up.changed(WarmUpStyle(skip=True, extra_minutes=2, moves_only=True), "normal")
    assert back == WarmUpStyle()
    assert warm_up.changed(base, "upside_down") is None


def test_skip_shorter_longer_and_moves_only_change_the_warm_up_itself(catalog):
    _repo, _user, plan = _setup(catalog)
    s = next(s for s in _sessions(plan) if s.warm_up is not None)
    usual = s.warm_up_seconds
    for change, check in (
        ("skip", lambda x: x.warm_up is None),
        ("shorter", lambda x: x.warm_up_seconds < usual),
        ("longer", lambda x: x.warm_up_seconds > usual),
        ("moves_only", lambda x: all(step.kind != "cardio" for step in x.warm_up.steps)),
    ):
        diff = _resolve_short_loop(plan, catalog, ShortLoopProposal(ops=[
            ShortLoopOp(session_id=s.id, action="warm_up", warm_up=change)]),
            _context(plan), today=MONDAY)
        assert [op.op for op in diff.ops] == [DiffOpType.set_warm_up], change
        after = next(x for x in apply_diff(plan, diff, catalog).all_sessions() if x.id == s.id)
        assert check(after), change


def test_the_rest_of_the_plan_gets_one_short_line_per_change(catalog):
    _repo, _user, plan = _setup(catalog)
    first = _sessions(plan)[0]
    diff = _resolve_short_loop(plan, catalog, ShortLoopProposal(ops=[
        ShortLoopOp(session_id=first.id, action="warm_up", warm_up="moves_only",
                    apply_to="rest_of_block")]), _context(plan), today=MONDAY)
    planned = [s for s in _sessions(plan) if s.warm_up is not None]
    assert len(diff.ops) == len(planned) > 3
    cards = [session_edit.card_op(op, plan) for op in diff.ops]
    row = cards[0]["card"]["rows"][0]
    assert row["kind"] == "dose" and row["name"] == "Warm-up"
    assert row["to_dose"].endswith("moves only") and row["from_dose"] != row["to_dose"]
    said = card_summary.lines(cards, [])
    assert said and said[0].startswith("Warm-up: ")


def test_an_unknown_change_is_sent_back_not_guessed(catalog):
    _repo, _user, plan = _setup(catalog)
    s = _sessions(plan)[0]
    diff = _resolve_short_loop(plan, catalog, ShortLoopProposal(ops=[
        ShortLoopOp(session_id=s.id, action="warm_up", warm_up="spicier")]),
        _context(plan), today=MONDAY)
    assert diff.ops == []


def test_a_rough_check_in_adds_easy_warm_up_minutes_and_undo_takes_them_off(catalog):
    repo, user, plan = _setup(catalog)
    today = _sessions(plan)[0]
    entry = ReadinessEntry(user_id=user.user_id, day=today.date, sleep=3, energy=2,
                           soreness=4, stress=5)
    eased = readiness_ease.ease_today(repo, catalog, user, entry, today.date)
    assert eased is not None
    extra = _adjust()["rough_day_extra_minutes"]
    assert f"And {extra} more minutes of warm-up." in eased.note
    after = next(s for s in eased.plan.all_sessions() if s.id == today.id)
    assert after.warm_up_seconds - today.warm_up_seconds == extra * 60
    back = change_commit.undo(repo, user.user_id, plan.id, eased.undo_version)
    restored = next(s for s in back.all_sessions() if s.id == today.id)
    assert restored.warm_up_seconds == today.warm_up_seconds


def _log(repo, plan_id, n: int, warm: bool):
    """Mark the next `n` planned workouts done, with the warm-up done or skipped."""
    plan = repo.get_plan(plan_id)
    for s in [s for s in _sessions(plan) if s.status == SessionStatus.planned][:n]:
        s.status = SessionStatus.done
        s.warm_up_done = warm
    repo.save_plan(plan)
    return repo.get_plan(plan_id)


def test_skipping_the_warm_up_again_and_again_shortens_the_next_ones_once(catalog):
    repo, user, plan = _setup(catalog)
    need = int(_adjust()["skips_to_shorten"])
    plan = _log(repo, plan.id, 1, True)
    plan = _log(repo, plan.id, need - 1, False)
    today = max(s.date for s in plan.all_sessions() if s.status == SessionStatus.done)
    assert not warm_up_skips.after_log(repo, catalog, user, plan, today), "one short of it"
    plan = _log(repo, plan.id, 1, False)
    next_one = next(s for s in _sessions(plan) if s.status == SessionStatus.planned)
    assert warm_up_skips.after_log(repo, catalog, user, plan, today)
    shortened = repo.get_plan(plan.id)
    for s in shortened.all_sessions():
        if s.status == SessionStatus.planned and s.warm_up is not None:
            assert s.warm_up_style is not None and s.warm_up_style.moves_only
    after = next(s for s in shortened.all_sessions() if s.id == next_one.id)
    assert after.warm_up_seconds < next_one.warm_up_seconds
    said = repo.get_messages(conversation_key(user.user_id, "main"))[-1]
    assert said.content.startswith(f"You've skipped the warm-up {need} times in a row")
    assert said.quick_replies and said.quick_replies[0]["action"] == "undo"
    # Undo, then skip once more: the streak is past the count, so it isn't cut again.
    change_commit.undo(repo, user.user_id, plan.id, int(said.quick_replies[0]["version"]))
    plan = _log(repo, plan.id, 1, False)
    assert not warm_up_skips.after_log(repo, catalog, user, plan, today + timedelta(days=7))


def test_the_skip_message_is_in_the_athletes_language(catalog):
    repo, user, plan = _setup(catalog, locale="fr")
    plan = _log(repo, plan.id, int(_adjust()["skips_to_shorten"]), False)
    today = max(s.date for s in plan.all_sessions() if s.status == SessionStatus.done)
    assert warm_up_skips.after_log(repo, catalog, user, plan, today)
    said = repo.get_messages(conversation_key(user.user_id, "main"))[-1]
    assert said.content.startswith("Tu as sauté l’échauffement")
