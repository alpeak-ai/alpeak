"""Journey — "I open the app, connect a health app (or skip), and the coach uses my
history" (DESIGN.md §7 cold start, Phase A/B; onboarding plan PR B).

The first open shows a welcome (Connect a health app / Skip for now), remembered on the
server. A connected import never answers a question silently: once it has strength
history, the steps it measures (experience, days a week, which days, workout length,
equipment) collapse into ONE confirm message with "Looks right" / "Change something",
handled with no model. Goal and injuries are always asked. History that lands after the
questions only adds what they didn't cover; a real conflict becomes one question. Today
shows how far setup got; Settings → Start over reruns the questions and keeps the
logged history.

Everything here is keyless: no model call is made (usage stays at zero).
"""

from __future__ import annotations

import re

from app.data.observation import ObservationQuery
from app.models import SINGLE_USER_ID, ActivityKind

from .harness import Scenario
from .test_journey_onboarding import TAPS, _assert_plain

INTERNAL = re.compile(r"\b(watch|api key|server|trait|import job|profile)\b", re.IGNORECASE)


def _plain(text: str) -> None:
    hit = INTERNAL.search(text)
    assert hit is None, f"internal word {hit.group(0)!r} in: {text}"


def _steps(s: Scenario, answers: dict[str, tuple[str, ...]], limit: int = 12,
           hold: bool = True) -> list[str]:
    """Tap through whatever the coach asks (from `answers`) until every answer is in;
    `hold` keeps the plan unbuilt (as when their own words follow), to read the recap."""
    asked: list[str] = []
    for _ in range(limit):
        q = s.onboarding()["question"]
        if q is None:
            break
        asked.append(q["step"])
        _assert_plain(s.tap(q["step"], *answers[q["step"]], hold=hold))
    return asked


def _no_model_calls(s: Scenario) -> None:
    assert s.client.get("/usage").json()["event_count"] == 0


def _summaries(s: Scenario) -> list[str]:
    return [m["content"] for m in s.coach_messages()
            if m["role"] == "assistant" and "I've been through your Garmin history" in m["content"]]


# ------------------------------------------------------------------ welcome


def test_first_open_shows_the_welcome_until_skipped_and_remembers_it(scenario):
    s: Scenario = scenario("steady_intermediate")
    state = s.onboarding()
    assert state["welcome"] is True
    assert state["question"]["step"] == "goal" and state["answered"] == 0

    r = s.client.post("/onboarding/welcome", json={"choice": "skip"})
    assert r.status_code == 200, r.text
    assert r.json()["welcome"] is False
    assert r.json()["question"]["step"] == "goal", "Skip goes straight to the questions"
    # Remembered on the server (a reload, another device): not shown again.
    assert s.onboarding()["welcome"] is False
    assert s.client.post("/onboarding/welcome", json={"choice": "later"}).status_code == 422
    _no_model_calls(s)


def test_welcome_is_not_shown_once_setup_has_started_or_a_plan_exists(scenario):
    s: Scenario = scenario("steady_intermediate")
    s.tap("goal", "lose_fat")
    assert s.onboarding()["welcome"] is False, "answering a question is starting"

    s2: Scenario = scenario("steady_intermediate")
    s2.declare_intake()
    s2.build_plan()
    assert s2.onboarding()["welcome"] is False


# ------------------------------------------------------------------ connect: history collapses


def test_connected_history_collapses_the_questions_into_one_confirm(scenario):
    s: Scenario = scenario("steady_intermediate")
    s.client.post("/onboarding/welcome", json={"choice": "connect"})
    s.connect_garmin()  # the import runs; the athlete never waits for it
    assert s.onboarding()["question"]["step"] == "goal", "the goal is always asked first"
    assert not _summaries(s), "no separate first-import summary during onboarding"

    body = s.tap("goal", "get_stronger")
    q = body["question"]
    assert q["step"] == "history"
    assert [c["label"] for c in q["choices"]] == ["Looks right", "Change something"]
    assert q["text"] == (
        "From your Garmin history: about 3 workouts a week, usually Mon, Wed and Fri, "
        "around 55 minutes, mostly barbell work. I'd call that a few years of strength training. Right?"
    )
    assert body["reply"].endswith(q["text"]) and body["reply"].count("?") == 1
    _plain(body["reply"])

    body = s.tap("history", "yes")
    assert body["question"]["step"] == "activity", (
        "goal, day-to-day activity, age, sex, height and weight and injuries are always asked")
    assert body["reply"].startswith("Great, I'll plan around that.")
    s.tap("activity", "active")
    s.tap("age", "30_44")
    s.tap("sex", "male")
    s.tap("body", "skip")
    body = s.tap("injuries", "none", hold=True)  # held, to read what it will build
    items = {i["step"]: i["value"] for i in body["recap"]["items"]}
    assert items["experience"] == "A few years"
    assert items["days_per_week"] == "3 a week (Mon, Wed and Fri)"
    assert items["session_minutes"] == "55 min"
    assert items["equipment"] == "A barbell"
    # Recorded as declared: exactly what the athlete confirmed.
    user = s.container.repo.get_user_model(SINGLE_USER_ID)
    assert set(user.onboarding_answered) >= {
        "experience", "days_per_week", "training_days", "session_minutes", "equipment"}
    declared = {t.key: t.value for t in s.container.repo.list_traits(SINGLE_USER_ID)
                if t.source.value == "declared"}
    assert declared["primary_training_days"] == ["Monday", "Wednesday", "Friday"]

    built = s.build_from_recap()
    assert built["created_plan"] is True
    # Taps only: 7 instead of 11, and no model.
    _no_model_calls(s)
    # The summary never comes later either (the history went into onboarding).
    s.daily_pull()
    assert not _summaries(s)


def test_change_something_re_asks_only_the_picked_items(scenario):
    s: Scenario = scenario("steady_intermediate")
    s.connect_garmin()
    s.tap("goal", "build_muscle")
    body = s.tap("history", "change")
    q = body["question"]
    assert q["step"] == "history_change" and q["multi"] is True
    assert [c["label"] for c in q["choices"]] == [
        "Experience", "Days a week", "Which days", "Workout length", "Where you train"]
    assert q["preselected"] == []

    body = s.tap("history_change", "session_minutes", "equipment")
    assert body["question"]["step"] == "activity"
    asked = _steps(s, dict(TAPS))
    assert asked == ["activity", "age", "sex", "body", "session_minutes", "equipment",
                     "injuries"], (
        "only the picked items, plus what the data can't know")
    items = {i["step"]: i["value"] for i in s.onboarding()["recap"]["items"]}
    assert items["session_minutes"] == "45 min"
    assert items["equipment"] == "Full gym"
    assert items["days_per_week"] == "3 a week (Mon, Wed and Fri)", "the rest was kept"
    _no_model_calls(s)


def test_changing_days_a_week_asks_which_days_again(scenario):
    s: Scenario = scenario("steady_intermediate")
    s.connect_garmin()
    s.tap("goal", "build_muscle")
    s.tap("history", "change")
    s.tap("history_change", "days_per_week")
    asked = _steps(s, {**dict(TAPS), "days_per_week": ("4",),
                       "training_days": ("monday", "tuesday", "thursday", "friday")})
    assert asked == ["activity", "age", "sex", "body", "days_per_week", "training_days",
                     "injuries"]


def test_a_typed_yes_at_the_confirm_needs_no_model(scenario):
    s: Scenario = scenario("steady_intermediate")
    s.connect_garmin()
    s.tap("goal", "get_stronger")
    r = s.client.post("/chat", json={"message": "yes, looks right"})
    assert r.status_code == 200, r.text  # keyless: it is the "Looks right" tap
    assert r.json()["question"]["step"] == "activity"
    _no_model_calls(s)


def test_import_with_no_strength_history_says_so_and_questions_continue(scenario):
    s: Scenario = scenario("steady_intermediate")
    s.history.activities = [a for a in s.history.activities if a.kind != ActivityKind.strength]
    s.connect_garmin()
    said = [m["content"] for m in s.coach_messages() if m["role"] == "assistant"]
    assert said == ["Garmin is connected. I'll learn from your workouts as they come in."]
    asked = _steps(s, dict(TAPS))
    assert asked == [step for step, _ in TAPS], "every question is asked"


# ------------------------------------------------------------------ late import


def test_late_import_adds_nothing_twice_and_a_real_conflict_is_one_question(scenario):
    s: Scenario = scenario("steady_intermediate")
    answers = {**dict(TAPS), "days_per_week": ("5",),
               "training_days": ("monday", "tuesday", "wednesday", "thursday", "friday")}
    _steps(s, answers)
    assert s.onboarding()["recap"] is not None

    s.connect_garmin()  # the import finishes after the questions
    msgs = [m["content"] for m in s.coach_messages() if m["role"] == "assistant"]
    conflict = "You said 5 days a week, but your Garmin history shows about 3. Which should I plan for?"
    assert msgs[-1] == conflict, "the conflict is asked once, in the thread"
    assert not _summaries(s)
    q = s.onboarding()["question"]
    assert q["step"] == "conflict_days_per_week" and q["text"] == conflict
    assert [c["label"] for c in q["choices"]] == ["5 days", "3 days"]
    # Nothing else is re-asked: every other answer stands (minutes said 45, data 55: no
    # conflict worth a question).

    body = s.tap("conflict_days_per_week", "3")
    assert body["question"]["step"] == "training_days", "5 picked days no longer add up"
    assert body["question"]["preselected"] == ["monday", "wednesday", "friday"]
    body = s.tap("training_days", "monday", "wednesday", "friday", hold=True)
    items = {i["step"]: i["value"] for i in body["recap"]["items"]}
    assert items["days_per_week"] == "3 a week (Mon, Wed and Fri)"
    assert items["session_minutes"] == "45 min", "the answer stands; the data only adds"
    _no_model_calls(s)


def test_late_import_with_no_conflict_says_one_line_and_keeps_the_recap(scenario):
    s: Scenario = scenario("steady_intermediate")
    _steps(s, {**dict(TAPS), "training_days": ("monday", "wednesday", "friday")})
    s.connect_garmin()
    msgs = [m["content"] for m in s.coach_messages() if m["role"] == "assistant"]
    assert msgs[-1] == "Got your Garmin history. I'll use your recent workouts to set starting weights."
    assert s.onboarding()["recap"] is not None and s.onboarding()["question"] is None


# ------------------------------------------------------------------ resume + start over


def test_today_resume_counts_the_answers_and_continues_on_the_current_question(scenario):
    s: Scenario = scenario("steady_intermediate")
    for step, values in TAPS[:7]:
        s.tap(step, *values)
    state = s.onboarding()
    assert (state["answered"], state["total"]) == (7, 11)
    assert state["question"]["step"] == "training_days"
    assert state["question"]["number"] == 8

    s2: Scenario = scenario("steady_intermediate")
    s2.connect_garmin()
    s2.tap("goal", "get_stronger")
    s2.tap("history", "yes")
    state = s2.onboarding()
    assert (state["answered"], state["question"]["step"]) == (6, "activity")


def test_reset_plan_clears_plan_and_answers_and_keeps_history_and_chat(scenario):
    s: Scenario = scenario("steady_intermediate")
    s.connect_garmin()
    s.tap("goal", "get_stronger")
    s.tap("history", "yes")
    s.tap("activity", "light")
    s.tap("age", "60_69")
    s.tap("sex", "female")
    s.tap("body", "skip")
    built = s.tap("injuries", "none")  # the last answer builds the plan
    assert built["created_plan"] is True
    repo = s.container.repo
    obs_before = len(repo.query_observations(ObservationQuery(user_id=SINGLE_USER_ID)))
    measured_before = {t.key for t in repo.list_traits(SINGLE_USER_ID) if t.source.value != "declared"}
    n_msgs = len(s.coach_messages())

    r = s.client.post("/onboarding/restart")
    assert r.status_code == 200, r.text
    state = r.json()
    assert state["has_plan"] is False and state["welcome"] is False
    assert state["answered"] == 0 and state["question"]["step"] == "goal"
    assert repo.list_plans(SINGLE_USER_ID) == []
    # Logged history, what it measured and the connection all stay.
    assert len(repo.query_observations(ObservationQuery(user_id=SINGLE_USER_ID))) == obs_before
    assert measured_before <= {t.key for t in repo.list_traits(SINGLE_USER_ID)}
    assert s.container.garmin.is_connected(SINGLE_USER_ID)
    msgs = s.coach_messages()
    assert len(msgs) == n_msgs + 1, "the conversation is kept"
    assert msgs[-1]["content"] == (
        "Let's set up your new plan.\n\n"
        "What do you want from training right now?")

    # Their connected history was settled the first time: not offered again (it would
    # pull the setup into the chat, among the old messages).
    assert s.tap("goal", "lose_fat")["question"]["step"] != "history"
    _no_model_calls(s)


def test_start_over_deletes_everything_and_keeps_the_account(scenario):
    """Settings → Start over: plan, logged workouts, health data, profile, what the coach
    learned and noted, the chat and its summary all go, and connected apps are
    disconnected. Account, membership, consent and app settings stay. The next open is a
    brand-new member's: welcome, then the setup from its first question, an empty chat,
    and nothing of the old data in what the coach reads."""
    from app.coach import consent, my_data
    from app.coach.feed import MAIN_CONVERSATION_ID
    from app.models import ConversationSummary, Learning, LearningStatus, LearningType
    from app.models.user import CoachNote
    from app.tenancy import conversation_key

    s: Scenario = scenario("steady_intermediate")
    s.connect_garmin()
    s.tap("goal", "get_stronger")
    s.tap("history", "yes")
    s.tap("activity", "light")
    s.tap("age", "60_69")
    s.tap("sex", "female")
    s.tap("body", "skip")
    assert s.tap("injuries", "none")["created_plan"] is True
    c = s.container
    repo = c.repo
    convo = conversation_key(SINGLE_USER_ID, MAIN_CONVERSATION_ID)
    # What the coach would otherwise carry over: a learning, a note, a summary, settings.
    repo.add_learning(Learning(user_id=SINGLE_USER_ID, type=LearningType.preference,
                               key="likes_rows", value="Loves rowing",
                               status=LearningStatus.active, confidence=0.9))
    user = repo.get_user_model(SINGLE_USER_ID)
    user.coach_notes = [CoachNote(kind="priority", text="Deadlift matters most")]
    user.locale = "fr"
    user.coach_emails = False
    repo.save_user_model(user)
    repo.save_summary(ConversationSummary(conversation_id=convo, summary="Loves rowing, hates lunges"))
    assert s.client.post("/me/consent", json={"version": consent.CURRENT_VERSION, "adult": True}).is_success
    consent_before = repo.get_consent(SINGLE_USER_ID)
    membership_before = repo.get_membership(SINGLE_USER_ID)
    assert repo.query_observations(ObservationQuery(user_id=SINGLE_USER_ID))
    assert repo.list_traits(SINGLE_USER_ID) and s.coach_messages()
    assert c.garmin.is_connected(SINGLE_USER_ID)

    r = s.client.post("/me/start-over")
    assert r.status_code == 200, r.text

    assert repo.list_plans(SINGLE_USER_ID) == []
    assert repo.query_observations(ObservationQuery(user_id=SINGLE_USER_ID)) == []
    assert repo.list_traits(SINGLE_USER_ID) == []
    assert repo.list_learnings(SINGLE_USER_ID) == []
    assert repo.list_readiness(SINGLE_USER_ID) == []
    assert repo.get_messages(convo) == [] and s.coach_messages() == []
    assert repo.get_summary(convo) is None
    assert not c.garmin.is_connected(SINGLE_USER_ID), "a connected source would bring it all back"
    fresh = repo.get_user_model(SINGLE_USER_ID)
    assert fresh.goals == [] and fresh.coach_notes == [] and fresh.age_band is None
    assert fresh.onboarding_history is None and fresh.welcome_choice is None and not fresh.tour_seen
    # The account stays: consent, membership, app settings.
    assert repo.get_consent(SINGLE_USER_ID) == consent_before
    assert repo.get_membership(SINGLE_USER_ID) == membership_before
    assert (fresh.locale, fresh.coach_emails) == ("fr", False)
    # Nothing of the old data reaches what the coach reads.
    bundle = c.memory.assemble_context(convo, SINGLE_USER_ID, None)
    said = " ".join([bundle.prefix, bundle.rolling_summary, *(m.content for m in bundle.recent_turns)])
    for old in ("rowing", "Rowing", "Deadlift", "lunges", "get stronger", "60"):
        assert old not in said, old
    assert bundle.recent_turns == [] and bundle.rolling_summary == ""
    # A brand-new member's start: the welcome, then the first question.
    state = s.onboarding()
    assert state["has_plan"] is False and state["welcome"] is True
    assert state["answered"] == 0 and state["question"]["step"] == "goal"
    assert my_data.sweep_after_work(c, SINGLE_USER_ID) is False, "not an account delete"
    _no_model_calls(s)


def test_start_over_waits_for_the_coach_to_finish(scenario):
    """A chat turn still running would write what it read back after the wipe."""
    from app.coach import turn_status

    s: Scenario = scenario("steady_intermediate")
    s.tap("goal", "get_stronger")
    turn_status.set_step(SINGLE_USER_ID, "Reading your plan")
    try:
        r = s.client.post("/me/start-over")
        assert r.status_code == 409 and r.json()["detail"]["reason"] == "coach_busy"
        assert s.coach_messages(), "nothing deleted"
    finally:
        turn_status.clear(SINGLE_USER_ID)
