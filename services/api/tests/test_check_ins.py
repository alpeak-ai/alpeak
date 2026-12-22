"""Check-ins (app/coach/check_ins.py): the coach asks at checkpoints of the plan, at most
once a week, with taps for the likely answers, and keeps the answer on the plan."""

from __future__ import annotations

from datetime import date, timedelta

import pytest

from app import clock, i18n
from app.coach import check_ins, plan_service
from app.coach.conversation_analyzer import MessageReadingWithCheckIn, system_with_check_in
from app.data.exercise_db import get_catalog
from app.data.repository import InMemoryRepository
from app.models import PlanDiff, SessionStatus, UserModel
from app.models.readiness import ReadinessEntry
from app.tenancy import conversation_key

MONDAY = date(2026, 11, 2)
GEAR = ["barbell", "dumbbell", "cable", "machine", "body only"]


@pytest.fixture(scope="module")
def catalog():
    return get_catalog()


@pytest.fixture
def setup(catalog):
    repo = InMemoryRepository()
    user = UserModel(days_per_week=3, goals=["hypertrophy"], equipment=GEAR)
    repo.save_user_model(user)
    plan = plan_service.create_plan(repo, catalog, user, start=MONDAY)
    return repo, user, plan


def _sessions(plan):
    return sorted(plan.all_sessions(), key=lambda s: s.date)


def _done_until(repo, plan, day: date):
    for s in plan.all_sessions():
        if s.date < day:
            s.status = SessionStatus.done
    repo.save_plan(plan)
    return repo.get_plan(plan.id)


def _messages(repo, user):
    return repo.get_messages(conversation_key(user.user_id, "main"))


def test_after_the_first_week_the_coach_asks_how_it_felt(setup, catalog):
    repo, user, plan = setup
    plan = _done_until(repo, plan, MONDAY + timedelta(days=7))
    assert check_ins.due(repo, catalog, user, plan, MONDAY + timedelta(days=5)) is None
    asked = check_ins.ask(repo, catalog, user, plan, MONDAY + timedelta(days=8))
    assert asked is not None and asked.kind == "first_week"
    [msg] = _messages(repo, user)
    assert msg.content == "First week done. How did it feel?"
    assert [q["label"] for q in msg.quick_replies] == ["Too easy", "About right", "Too hard",
                                                       "Took too long"]
    stored = repo.get_plan(plan.id).blocks[0].check_ins
    assert [c.kind for c in stored] == ["first_week"]
    # Asked once per plan, and not when the first week came and went long ago.
    assert check_ins.due(repo, catalog, user, repo.get_plan(plan.id),
                         MONDAY + timedelta(days=9)) is None


def test_no_first_week_question_when_nothing_was_done(setup, catalog):
    repo, user, plan = setup
    assert check_ins.due(repo, catalog, user, plan, MONDAY + timedelta(days=8)) != (
        "first_week", {})


def test_two_missed_workouts_in_a_row_ask_if_the_days_still_work(setup, catalog):
    repo, user, plan = setup
    sessions = _sessions(plan)
    today = sessions[5].date + timedelta(days=1)
    for s in sessions[:4]:
        s.status = SessionStatus.done
    repo.save_plan(plan)
    picked = check_ins.due(repo, catalog, user, repo.get_plan(plan.id), today)
    assert picked == ("missed", {"count": 2})
    asked = check_ins.ask(repo, catalog, user, repo.get_plan(plan.id), today)
    assert "last 2 workouts" in asked.question
    assert _messages(repo, user)[-1].quick_replies[0]["label"] == "Move my days"


def test_one_question_at_a_time_and_at_most_one_a_week(setup, catalog):
    repo, user, plan = setup
    plan = _done_until(repo, plan, MONDAY + timedelta(days=7))
    check_ins.ask(repo, catalog, user, plan, MONDAY + timedelta(days=8))
    plan = repo.get_plan(plan.id)
    for s in _sessions(plan):  # now two workouts missed in a row
        if MONDAY + timedelta(days=7) <= s.date:
            s.status = SessionStatus.planned
    repo.save_plan(plan)
    plan = repo.get_plan(plan.id)
    # Still open (unanswered), then inside the week since the last one.
    assert check_ins.due(repo, catalog, user, plan, MONDAY + timedelta(days=11)) is None
    assert check_ins.due(repo, catalog, user, plan, MONDAY + timedelta(days=13)) is None


def test_the_lighter_last_week_starts_with_the_end_of_plan_question(setup, catalog):
    repo, user, plan = setup
    last = plan.blocks[0].weeks[-1]
    assert last.is_deload
    start = min(s.date for s in last.sessions)
    plan = _done_until(repo, plan, start)
    asked = check_ins.ask(repo, catalog, user, plan, start)
    assert asked.kind == "end_of_plan"
    assert "last week of your plan" in asked.question
    labels = [q["label"] for q in _messages(repo, user)[-1].quick_replies]
    assert "Want new exercises" in labels


def test_low_readiness_ratings_ask_how_they_feel(setup, catalog):
    repo, user, plan = setup
    today = MONDAY + timedelta(days=17)
    plan = _done_until(repo, plan, today)
    for back in (1, 2, 3):
        repo.save_readiness(ReadinessEntry(user_id=user.user_id, day=today - timedelta(days=back),
                                           energy=1, sleep=2))
    picked = check_ins.due(repo, catalog, user, plan, today)
    assert picked == ("recovery", {"signal": "ratings"})
    assert "energy or sleep" in check_ins.question_for(*picked)


def test_no_check_ins_while_the_plan_is_on_hold(setup, catalog):
    repo, user, plan = setup
    plan = _done_until(repo, plan, MONDAY + timedelta(days=7))
    user.safety_flags = {"medical": "2026-11-09"}
    assert check_ins.ask(repo, catalog, user, plan, MONDAY + timedelta(days=8)) is None


def test_a_tap_answers_the_check_in_in_any_language(setup, catalog):
    repo, user, plan = setup
    plan = _done_until(repo, plan, MONDAY + timedelta(days=7))
    asked = check_ins.ask(repo, catalog, user, plan, MONDAY + timedelta(days=8))
    assert check_ins.answer_from_tap(asked, "Too hard") == {"difficulty": "too_hard"}
    with i18n.use("fr"):
        assert check_ins.answer_from_tap(asked, "Trop dur") == {"difficulty": "too_hard"}
    assert check_ins.answer_from_tap(asked, "it was fine but long") is None
    open_now = check_ins.open_check_in(repo.get_plan(plan.id), MONDAY + timedelta(days=9))
    assert open_now is not None and open_now.id == asked.id
    plan = check_ins.record(repo, repo.get_plan(plan.id), asked.id,
                            {"difficulty": "too_hard", "mood": "x"}, "Too hard",
                            MONDAY + timedelta(days=9))
    [kept] = plan.blocks[0].check_ins
    assert kept.answer == {"difficulty": "too_hard"} and kept.answered_on is not None
    assert check_ins.open_check_in(plan, MONDAY + timedelta(days=9)) is None


def test_the_coach_sees_the_question_and_the_answer(setup, catalog):
    repo, user, plan = setup
    last = plan.blocks[0].weeks[-1]
    start = min(s.date for s in last.sessions)
    asked = check_ins.ask(repo, catalog, user, _done_until(repo, plan, start), start)
    note = check_ins.context_note(repo.get_plan(plan.id), start)
    assert asked.question in note and "may be the answer" in note
    assert "coming up in the next weeks" in note  # end of plan: ask about what's ahead
    plan = check_ins.record(repo, repo.get_plan(plan.id), asked.id,
                            {"enjoyment": "enjoying", "variety": "new_exercises"},
                            "loved it, but bored of the same lifts", start)
    note = check_ins.context_note(plan, start)
    assert "enjoyment=enjoying" in note and "variety=new_exercises" in note
    assert check_ins.context_note(plan, start + timedelta(days=10)) == ""


def test_the_reading_is_told_the_question_and_keeps_only_known_answers():
    system = system_with_check_in('First week done. How did it "feel"?')
    assert "First week done. How did it 'feel'?" in system and "difficulty" in system
    reading = MessageReadingWithCheckIn.model_validate(
        {"check_in": {"difficulty": "Too Hard", "time_fit": "forever", "feeling": "run-down"}})
    analysis = reading.analysis("way too hard and I'm run down")
    assert analysis.check_in == {"difficulty": "too_hard", "feeling": "run_down"}


def test_the_taps_come_back_with_the_message_after_a_reload(catalog):
    from app.container import get_container
    from tests.test_tenancy import AS_BOB, BOB, two_user_client

    for client in two_user_client():
        repo = get_container().repo
        user = UserModel(user_id=BOB, days_per_week=3, goals=["hypertrophy"], equipment=GEAR)
        repo.save_user_model(user)
        plan = plan_service.create_plan(repo, catalog, user, start=MONDAY)
        plan = _done_until(repo, plan, MONDAY + timedelta(days=7))
        check_ins.ask(repo, catalog, user, plan, MONDAY + timedelta(days=8))
        [msg] = client.get("/chat/messages", headers=AS_BOB).json()
        assert msg["content"] == "First week done. How did it feel?"
        assert msg["quick_replies"][2] == {"label": "Too hard", "action": "send"}


# ---------------------------------------------------------------- acting on the answer


def _answered(repo, user, plan, answer, today):
    plan = _done_until(repo, plan, today)
    asked = check_ins.ask(repo, get_catalog(), user, plan, today)
    assert asked is not None
    return check_ins.record(repo, repo.get_plan(plan.id), asked.id, answer, "x", today)


def _upcoming(plan, today):
    return [s for w in plan.blocks[0].weeks if not w.is_deload for s in w.sessions
            if s.date >= today]


def test_too_hard_takes_a_set_off_each_exercise_for_the_rest_of_the_plan(setup, catalog):
    repo, user, plan = setup
    today = MONDAY + timedelta(days=8)
    plan = _answered(repo, user, plan, {"difficulty": "too_hard"}, today)
    ops, why = check_ins.adapt(plan, catalog, plan.blocks[0].check_ins[-1].answer, today)
    assert "too hard" in why and ops
    assert all(op.sets_delta == -1 for op in ops)
    touched = {op.session_id for op in ops}
    assert touched <= {s.id for s in _upcoming(plan, today)}
    deload = {s.id for s in plan.blocks[0].weeks[-1].sessions}
    assert not touched & deload  # the lighter week is light already


def test_too_easy_pushes_harder_without_going_to_failure(setup, catalog):
    repo, user, plan = setup
    today = MONDAY + timedelta(days=8)
    plan = _answered(repo, user, plan, {"difficulty": "too_easy"}, today)
    ops, why = check_ins.adapt(plan, catalog, {"difficulty": "too_easy"}, today)
    # Already 1 rep in the tank (never 0 from here): one more set on the first exercise.
    firsts = {s.prescriptions[0].id for s in plan.all_sessions()}
    assert ops and all(op.sets_delta == 1 and op.prescription_id in firsts for op in ops)
    assert "too easy" in why
    # With 2+ reps in the tank, one fewer instead.
    for s in plan.all_sessions():
        for p in s.prescriptions:
            p.intensity_value = 3.0
    ops, why = check_ins.adapt(plan, catalog, {"difficulty": "too_easy"}, today)
    assert ops and all(op.intensity_delta == -1 for op in ops) and "one rep fewer in reserve" in why


def test_worn_out_lightens_only_the_next_seven_days(setup, catalog):
    repo, user, plan = setup
    today = MONDAY + timedelta(days=8)
    plan = _answered(repo, user, plan, {"difficulty": "right"}, today)
    ops, why = check_ins.adapt(plan, catalog, {"feeling": "worn_out"}, today)
    dates = {s.id: s.date for s in plan.all_sessions()}
    assert ops and all((dates[op.session_id] - today).days < 7 for op in ops)
    assert {op.op.value for op in ops} == {"adjust_sets", "adjust_intensity"}
    assert "next 7 days" in why


def test_a_busy_spell_keeps_the_main_lifts_heavy_and_short_for_two_weeks(setup, catalog):
    """"Just a busy spell": the next two weeks keep each workout's multi-joint lifts at
    their weights, two sets at most, and drop the smaller exercises and finishers
    (maintenance.busy_weeks.v1); after that the plan carries on as built."""
    repo, user, plan = setup
    today = MONDAY + timedelta(days=8)
    plan = _answered(repo, user, plan, {"difficulty": "right"}, today)
    ops, why = check_ins.adapt(plan, catalog, {"schedule": "busy_spell"}, today)
    sessions = {s.id: s for s in plan.all_sessions()}
    assert ops and {op.op.value for op in ops} == {"set_exercises"}
    assert all(0 <= (sessions[op.session_id].date - today).days < 14 for op in ops)
    for op in ops:
        before = {p.id: p for p in sessions[op.session_id].prescriptions}
        assert op.new_prescriptions and len(op.new_prescriptions) <= len(before)
        for p in op.new_prescriptions:
            ex = catalog.get(p.exercise_id)
            assert ex is not None and ex.mechanic == "compound"
            assert p.sets <= 2 and p.sets <= before[p.id].sets
            assert p.intensity_value == before[p.id].intensity_value  # same effort
    later = [s for s in plan.all_sessions() if (s.date - today).days >= 14]
    assert later and not {s.id for s in later} & {op.session_id for op in ops}
    assert "next 2 weeks" in why and "main exercises" in why
    applied = plan_service.apply_diff_versioned(
        repo, catalog, plan.id, PlanDiff(ops=ops), expected_version=plan.version)
    assert applied.applied, applied


def test_answers_for_the_next_plan_change_nothing_now(setup, catalog):
    _, _, plan = setup
    for answer in ({"difficulty": "right"}, {"enjoyment": "enjoying"},
                   {"variety": "new_exercises"}, {"schedule": "move_days"}, {"cause": "none"}):
        assert check_ins.adapt(plan, catalog, answer, MONDAY + timedelta(days=8)) == ([], "")


def _orchestrator(repo):
    from app.coach.memory.store import DefaultMemoryStore
    from app.coach.orchestrator import Orchestrator
    from app.config import Settings
    from app.llm.gateway import LLMGateway

    s = Settings(database_url="memory://", anthropic_api_key="", google_api_key="",
                 mistral_api_key="")
    return Orchestrator(s, repo, LLMGateway(s), DefaultMemoryStore(repo, s), get_catalog())


def test_the_answer_comes_back_as_a_card_once(setup, catalog):
    repo, user, plan = setup
    # The card is offered on the real date (the orchestrator reads clock.today()), but the
    # first-week check-in is only asked Monday to Thursday after the first week. So it is
    # asked on the latest such day (today, or this Thursday from Friday on: within the
    # days it stays open) and answered today, whatever today's weekday is.
    today = clock.today()
    asked_on = today - timedelta(days=max(0, today.weekday() - 3))
    plan = plan_service.create_plan(
        repo, catalog, user, start=asked_on - timedelta(days=asked_on.weekday() + 7))
    plan = _done_until(repo, plan, asked_on)
    asked = check_ins.ask(repo, catalog, user, plan, asked_on)
    assert asked is not None
    plan = check_ins.record(repo, repo.get_plan(plan.id), asked.id,
                            {"difficulty": "too_hard"}, "x", today)
    note = check_ins.context_note(plan, today, catalog)
    assert "card under your reply" in note
    orch = _orchestrator(repo)
    card = orch._check_in_card(user.user_id)
    assert card is not None
    preview, why = card
    assert preview.applicable and preview.ops and preview.expected_version is not None
    assert "too hard" in why
    assert repo.get_user_model(user.user_id).pending_proposal is not None
    assert orch._check_in_card(user.user_id) is None  # offered once
    applied = plan_service.apply_diff_versioned(
        repo, catalog, plan.id,
        PlanDiff(ops=check_ins.adapt(repo.get_plan(plan.id), catalog,
                                     {"difficulty": "too_hard"}, today)[0]),
        expected_version=preview.expected_version)
    assert applied.applied


# ------------------------------------------------- losing fat: what happens outside
# Thib (2026-11-30): what does most of the fat-loss work (eating a little less, moving
# more every day) was only ever mentioned when progress stalled
# (goal.fat_loss_outside.v1).


@pytest.fixture
def fat_loss(catalog):
    repo = InMemoryRepository()
    user = UserModel(days_per_week=3, goals=["lose fat"], equipment=GEAR,
                     experience_level="beginner")
    repo.save_user_model(user)
    plan = plan_service.create_plan(repo, catalog, user, start=MONDAY)
    return repo, user, plan


def test_after_week_two_a_fat_loss_plan_asks_about_walking_and_eating(fat_loss, catalog):
    repo, user, plan = fat_loss
    plan = _done_until(repo, plan, MONDAY + timedelta(days=7))
    assert check_ins.ask(repo, catalog, user, plan, MONDAY + timedelta(days=8)).kind \
        == "first_week"
    plan = _done_until(repo, repo.get_plan(plan.id), MONDAY + timedelta(days=14))
    asked = check_ins.ask(repo, catalog, user, plan, MONDAY + timedelta(days=15))
    assert asked is not None and asked.kind == "moving"
    msg = _messages(repo, user)[-1]
    assert "walking and eating" in msg.content
    assert [q["label"] for q in msg.quick_replies] == [
        "Walking most days", "A few walks", "Hardly at all", "Eating is the hard part"]
    # The answer is kept and changes nothing in the plan: the coach answers it.
    c = repo.get_plan(plan.id).blocks[0].check_ins[-1]
    assert check_ins.answer_from_tap(c, "Hardly at all") == {"moving": "hardly"}
    assert check_ins.adapt(plan, catalog, {"moving": "hardly"}, MONDAY + timedelta(days=15)) \
        == ([], "")
    note = check_ins.context_note(repo.get_plan(plan.id), MONDAY + timedelta(days=15))
    assert "never calorie targets" in note


@pytest.mark.parametrize("activity,asked", [("inactive", True), ("active", False)])
def test_a_plan_with_a_walking_target_asks_about_the_walking_only(catalog, activity, asked):
    from app.models.body import ActivityLevel

    repo = InMemoryRepository()
    user = UserModel(days_per_week=3, goals=["feel healthier"], equipment=GEAR,
                     experience_level="beginner", activity_level=ActivityLevel(activity))
    repo.save_user_model(user)
    plan = plan_service.create_plan(repo, catalog, user, start=MONDAY)
    plan = _done_until(repo, plan, MONDAY + timedelta(days=7))
    check_ins.ask(repo, catalog, user, plan, MONDAY + timedelta(days=8))
    plan = _done_until(repo, repo.get_plan(plan.id), MONDAY + timedelta(days=14))
    c = check_ins.ask(repo, catalog, user, plan, MONDAY + timedelta(days=15))
    assert (c is not None and c.kind == "moving") == asked
    if not asked:
        return
    msg = _messages(repo, user)[-1]
    assert "walking" in msg.content and "eating" not in msg.content
    assert [q["label"] for q in msg.quick_replies] == [
        "Walking most days", "A few walks", "Hardly at all"]
    note = check_ins.context_note(repo.get_plan(plan.id), MONDAY + timedelta(days=15))
    assert "10-minute walk" in note and "Eating is hard" not in note


def test_other_goals_are_not_asked_about_walking(setup, catalog):
    repo, user, plan = setup
    plan = _done_until(repo, plan, MONDAY + timedelta(days=7))
    check_ins.ask(repo, catalog, user, plan, MONDAY + timedelta(days=8))
    plan = _done_until(repo, repo.get_plan(plan.id), MONDAY + timedelta(days=14))
    picked = check_ins.due(repo, catalog, user, plan, MONDAY + timedelta(days=15))
    assert picked is None or picked[0] != "moving"


# ------------------------------------------------------------------ the holidays

HOLIDAY_START = date(2026, 12, 7)  # a plan that runs through the holidays


@pytest.fixture
def holidays(catalog):
    repo = InMemoryRepository()
    user = UserModel(days_per_week=3, goals=["hypertrophy"], equipment=GEAR)
    repo.save_user_model(user)
    plan = plan_service.create_plan(repo, catalog, user, start=HOLIDAY_START, weeks=6)
    return repo, user, plan


def test_mid_december_the_coach_asks_once_about_the_holidays(holidays, catalog):
    repo, user, plan = holidays
    assert check_ins.due(repo, catalog, user, plan, date(2026, 12, 11)) is None or \
        check_ins.due(repo, catalog, user, plan, date(2026, 12, 11))[0] != "holidays"
    plan = _done_until(repo, plan, date(2026, 12, 14))
    for b in plan.blocks:  # first-week question already asked
        b.check_ins = []
    asked = check_ins.ask(repo, catalog, user, plan, date(2026, 12, 14))
    assert asked is not None
    if asked.kind != "holidays":  # first week question came first: answer it, a week later
        stored = repo.get_plan(plan.id)
        stored.blocks[0].check_ins[-1].answered_on = date(2026, 12, 14)
        repo.save_plan(stored)
        asked = check_ins.ask(repo, catalog, user, repo.get_plan(plan.id), date(2026, 12, 21))
    assert asked is not None and asked.kind == "holidays"
    msg = _messages(repo, user)[-1]
    assert msg.content == "The holidays are coming up. What do they look like for your training?"
    away = msg.quick_replies[0]
    assert away["action"] == "open_away" and away["until"] == "2027-01-03"
    assert [q["action"] for q in msg.quick_replies[1:]] == ["send", "send", "send"]
    stored = repo.get_plan(plan.id)
    stored.blocks[0].check_ins[-1].answered_on = date(2026, 12, 21)
    repo.save_plan(stored)
    assert check_ins.due(repo, catalog, user, repo.get_plan(plan.id), date(2026, 12, 22)) is None \
        or check_ins.due(repo, catalog, user, repo.get_plan(plan.id),
                         date(2026, 12, 22))[0] != "holidays"


def test_less_time_over_the_holidays_keeps_only_the_main_lifts_in_those_days(holidays, catalog):
    _repo, _user, plan = holidays
    today = date(2026, 12, 15)
    ops, why = check_ins.adapt(plan, catalog, {"holidays": "fewer"}, today)
    assert ops and "until 3 January" in why
    days = {s.id: s.date for s in plan.all_sessions()}
    assert all(date(2026, 12, 21) <= days[op.session_id] <= date(2027, 1, 3) for op in ops)
    assert plan_service  # same diff path as every change
    from app.coach import adaptation
    assert adaptation.validate_and_apply(plan, PlanDiff(ops=ops), catalog).applied


def test_more_time_over_the_holidays_adds_a_set_in_those_days(holidays, catalog):
    _repo, _user, plan = holidays
    ops, why = check_ins.adapt(plan, catalog, {"holidays": "more"}, date(2026, 12, 15))
    assert ops and all(op.sets_delta == 1 for op in ops) and "one more set" in why
    days = {s.id: s.date for s in plan.all_sessions()}
    assert all(date(2026, 12, 21) <= days[op.session_id] <= date(2027, 1, 3) for op in ops)


def test_same_as_usual_changes_nothing(holidays, catalog):
    _repo, _user, plan = holidays
    assert check_ins.adapt(plan, catalog, {"holidays": "same"}, date(2026, 12, 15)) == ([], "")
