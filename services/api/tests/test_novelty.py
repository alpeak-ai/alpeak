"""Novelty budget (DESIGN.md §10): a new block keeps last block's lifts, and brings in new
exercises only for a reason (a stalled lift, an accessory run long enough, a slot nothing
known fits), at most the budget; each carries its reason, and the athlete keeps or vetoes it
on the block-start card. Real planner, real catalog, real repository, no mocks."""

from __future__ import annotations

from datetime import date, timedelta

import pytest
from fastapi.testclient import TestClient

from app import clock
from app.coach import capability, novelty, planner
from app.data.exercise_db import get_catalog
from app.models import Actual, Plan, PlanningInputs, SessionStatus, UserModel

CATALOG = get_catalog()
GEAR = ["barbell", "dumbbell", "cable", "machine", "body only"]
START = date(2026, 9, 7)


def _user(**kw) -> UserModel:
    # 75 min: every lift of the day fits with room to spare, so a block's sessions don't
    # hinge on a minute of estimate (a 60 min window put day 1 at 61 with one lunge and
    # 60 with another, and the count changed between blocks).
    base = {"goals": ["hypertrophy"], "experience_level": "intermediate", "days_per_week": 3,
            "equipment": GEAR, "session_minutes": 75}
    return UserModel(**(base | kw))


def _plan(user: UserModel, start: date, history: novelty.History | None = None,
          **inputs) -> Plan:
    return planner.generate_plan(user, CATALOG, start=start, history=history,
                                 inputs=PlanningInputs(**inputs) if inputs else None)


def _log(plan: Plan, flat: set[str] = frozenset(), *, block: int = 0) -> Plan:
    """Train the whole block: every lift gains 2.5 kg a session, the `flat` ones don't
    (`block` carries the gains on from earlier blocks)."""
    seen: dict[str, int] = {}
    for s in sorted(plan.all_sessions(), key=lambda s: s.date):
        s.status = SessionStatus.done
        for p in s.prescriptions:
            k = seen.get(p.exercise_id, 0)
            seen[p.exercise_id] = k + 1
            weight = 40.0 if p.exercise_id in flat else 40.0 + 2.5 * (k + 20 * block)
            p.actuals = [Actual(sets=p.sets, reps=8, weight_kg=weight)]
    return plan


def _week1(plan: Plan) -> list[list[str]]:
    return [[p.exercise_id for p in s.prescriptions] for s in plan.blocks[0].weeks[0].sessions]


def _main(plan: Plan) -> list[str]:
    return [ids[0] for ids in _week1(plan)]


def _novelty_why(plan: Plan):
    return [w for s in plan.all_sessions() for p in s.prescriptions for w in p.why
            if w.kind == "novelty"]


# ------------------------------------------------------------------ continuity
def test_a_first_block_with_nothing_known_has_no_novelty_card():
    plan = _plan(_user(), START, novelty.history_for([], _user(), CATALOG))
    assert plan.blocks[0].novelty == []
    assert not _novelty_why(plan)
    assert "novelty.budget.v1" not in [w.rule for w in plan.blocks[0].why]


def test_next_block_keeps_last_blocks_lifts_slot_for_slot():
    user = _user()
    first = _log(_plan(user, START))
    second = _plan(user, START + timedelta(weeks=5), novelty.history_for([first], user, CATALOG))
    assert _week1(second) == _week1(first)
    assert second.blocks[0].novelty == []
    rules = {w.rule for s in second.all_sessions() for p in s.prescriptions for w in p.why}
    assert "novelty.continuity.v1" in rules
    budget = next(w for w in second.blocks[0].why if w.rule == "novelty.budget.v1")
    assert budget.facts["budget"] == 2 and budget.facts["chosen"] == 0
    assert "Up to 2 new exercises" in budget.text


# ------------------------------------------------------------------ stalled lifts
def test_stalled_ids_need_a_best_to_beat_and_three_sessions_without_one():
    user = _user()
    plan = _log(_plan(user, START), flat={"barbell_back_squat"})
    stalled = novelty.stalled_ids([plan])
    assert set(stalled) == {"barbell_back_squat"}
    assert stalled["barbell_back_squat"] >= novelty.STALL_EXPOSURES
    fresh = _log(_plan(user, START))
    assert novelty.stalled_ids([fresh]) == {}


def test_a_stalled_main_lift_gets_a_real_variation_with_its_reason():
    user = _user()
    first = _log(_plan(user, START), flat={"barbell_back_squat"})
    assert "barbell_back_squat" in _main(first)
    second = _plan(user, START + timedelta(weeks=5), novelty.history_for([first], user, CATALOG))
    assert "barbell_back_squat" not in {i for ids in _week1(second) for i in ids}
    [entry] = second.blocks[0].novelty
    new, old = CATALOG.get(entry.exercise_id), CATALOG.get("barbell_back_squat")
    assert new is not None and old is not None
    assert new.movement_pattern == old.movement_pattern and new.mechanic == old.mechanic
    assert new.id not in ("barbell_full_squat", "barbell_squat")  # the same lift, renamed
    assert entry.need == "stalled" and entry.budgeted and entry.replaces_id == old.id
    assert "replaces Barbell Back Squat" in entry.text and "3 workouts" in entry.text
    # Everything else stays put.
    others = [[i for i in ids if i != new.id] for ids in _week1(second)]
    assert others == [[i for i in ids if i != old.id] for ids in _week1(first)]


def test_a_stuck_or_long_run_lift_never_moves_to_an_easier_version():
    """A variation is a fresh challenge, never a step back: a stuck incline push-up doesn't
    become a wall push-up, nor a bodyweight squat a sit-to-stand (novelty.stalled.v1)."""
    user = _user(goals=["general_fitness"], experience_level="beginner", equipment=["body only"],
                 novelty_appetite="high")
    first = _plan(user, START)
    first = _log(first, flat={p.exercise_id for s in first.all_sessions() for p in s.prescriptions})
    second = _plan(user, START + timedelta(weeks=5), novelty.history_for([first], user, CATALOG))
    entries = [e for e in second.blocks[0].novelty if e.replaces_id]
    assert entries, "the stuck lifts should get variations"
    for e in entries:
        new, old = CATALOG.get(e.exercise_id), CATALOG.get(e.replaces_id)
        assert new is not None and old is not None
        assert not capability.harder_than(old, new), f"{old.name} -> easier {new.name}"


def test_the_budget_caps_chosen_changes_by_novelty_appetite():
    user = _user()
    flat = {ids[0] for ids in _week1(_plan(user, START))}  # every session's main lift
    first = _log(_plan(user, START), flat=flat)
    history = novelty.history_for([first], user, CATALOG)
    later = START + timedelta(weeks=5)

    def chosen(appetite: str) -> int:
        plan = _plan(user, later, history, novelty_appetite=appetite)
        return sum(1 for e in plan.blocks[0].novelty if e.budgeted)

    assert len(flat) == 3
    assert (chosen("low"), chosen("moderate"), chosen("high")) == (0, 2, 3)
    low = _plan(user, later, history, novelty_appetite="low")
    assert _week1(low) == _week1(first)
    assert "keep the ones you know" in next(
        w.text for w in low.blocks[0].why if w.rule == "novelty.budget.v1")


# ------------------------------------------------------------------ accessories rotate
def test_accessories_rotate_after_two_blocks_at_moderate_main_lifts_never():
    user = _user()
    a = _log(_plan(user, START))
    b = _plan(user, START + timedelta(weeks=5), novelty.history_for([a], user, CATALOG))
    assert b.blocks[0].novelty == []  # one block on them is not enough at moderate
    b.created_at = a.created_at + timedelta(weeks=5)
    _log(b, block=1)
    c = _plan(user, START + timedelta(weeks=10), novelty.history_for([a, b], user, CATALOG))
    entries = c.blocks[0].novelty
    assert len(entries) == 2 and all(e.need == "stale" and e.budgeted for e in entries)
    assert _main(c) == _main(b)
    assert all("after 2 plans on it" in e.text for e in entries)
    # At high novelty one block on an accessory is enough.
    high = _plan(user, START + timedelta(weeks=5), novelty.history_for([a], user, CATALOG),
                 novelty_appetite="high")
    assert {e.need for e in high.blocks[0].novelty} == {"stale"}
    assert all("after a plan on it" in e.text for e in high.blocks[0].novelty)
    for e in [*entries, *high.blocks[0].novelty]:  # a real variation: same pattern and force
        new, old = CATALOG.get(e.exercise_id), CATALOG.get(e.replaces_id or "")
        assert new and old and new.movement_pattern == old.movement_pattern
        assert not (new.force and old.force) or new.force == old.force
    assert _main(high) == _main(a)


# ------------------------------------------------------------------ vetoes
def test_a_vetoed_exercise_is_never_offered_as_new_again():
    user = _user()
    first = _log(_plan(user, START), flat={"barbell_back_squat"})
    later = START + timedelta(weeks=5)
    offered = _plan(user, later, novelty.history_for([first], user, CATALOG))
    pick = offered.blocks[0].novelty[0].exercise_id
    ex = CATALOG.get(pick)
    assert ex is not None
    novelty.record_veto(user, ex, later)
    again = _plan(user, later, novelty.history_for([first], user, CATALOG))
    assert pick not in {e.exercise_id for e in again.blocks[0].novelty}
    assert {e.need for e in again.blocks[0].novelty} == {"stalled"}


def test_three_vetoes_in_a_family_is_a_revealed_dislike():
    user = _user()
    pulls = [CATALOG.get(i) for i in ("chin_up", "pull_up", "band_assisted_pull_up")]
    assert all(pulls) and {capability.place(p).family.key for p in pulls if p} == {"vertical_pull"}
    got = [novelty.record_veto(user, p, START) for p in pulls if p]
    assert got == [None, None, "vertical_pull"]
    history = novelty.history_for([], user, CATALOG)
    assert history.disliked_families == {"vertical_pull"}
    other = CATALOG.get("weighted_pull_ups")
    assert other is not None and not history.offerable(other)


# ------------------------------------------------------------------ the card's API
@pytest.fixture
def api():
    import os

    import app.auth as auth_mod
    from app.config import get_settings
    from app.container import get_container

    env = {"DATABASE_URL": "memory://", "APP_TOKEN": "test-token", "LLM_PROVIDER": "anthropic",
           "ANTHROPIC_API_KEY": "", "GOOGLE_API_KEY": "", "MISTRAL_API_KEY": ""}
    os.environ.update(env)
    get_settings.cache_clear()
    get_container.cache_clear()
    auth_mod._auth_provider = None
    from app.main import create_app

    c = TestClient(create_app())
    c.headers["Authorization"] = "Bearer test-token"
    yield c, get_container()
    for k in env:
        os.environ.pop(k, None)
    get_settings.cache_clear()
    get_container.cache_clear()
    auth_mod._auth_provider = None


def _two_blocks(container) -> tuple[Plan, Plan]:
    from app.coach import plan_service

    repo = container.repo
    user = _user()
    repo.save_user_model(user)
    first = plan_service.create_plan(repo, CATALOG, user, start=clock.today() - timedelta(weeks=6))
    repo.save_plan(_log(first, flat={"barbell_back_squat"}))
    second = plan_service.create_plan(repo, CATALOG, user)
    return first, second


def test_keep_and_veto_on_the_block_start_card(api):
    client, container = api
    _, plan = _two_blocks(container)
    [entry] = plan.blocks[0].novelty
    url = f"/plans/{plan.id}/novelty/{entry.exercise_id}"

    kept = client.post(url, json={"keep": True})
    assert kept.status_code == 200, kept.text
    assert kept.json()["plan"]["blocks"][0]["novelty"][0]["status"] == "kept"

    vetoed = client.post(url, json={"keep": False})
    assert vetoed.status_code == 200, vetoed.text
    body = vetoed.json()
    assert "Swapped back to Barbell Back Squat" in body["message"]
    after = Plan.model_validate(body["plan"])
    ids = {p.exercise_id for s in after.all_sessions() for p in s.prescriptions}
    assert entry.exercise_id not in ids and "barbell_back_squat" in ids
    assert after.blocks[0].novelty[0].status == "vetoed"
    swapped = next(p for s in after.all_sessions() for p in s.prescriptions
                   if p.exercise_id == "barbell_back_squat")
    assert any(w.rule == "change.coach.v1" for w in swapped.why)
    user = container.repo.get_user_model(after.user_id)
    assert [v["exercise_id"] for v in user.novelty_vetoes] == [entry.exercise_id]

    assert client.post(url, json={"keep": True}).status_code == 422  # already vetoed
    assert client.post(f"/plans/{plan.id}/novelty/nope", json={"keep": False}).status_code == 422
    assert client.post("/plans/missing/novelty/x", json={"keep": True}).status_code == 404
