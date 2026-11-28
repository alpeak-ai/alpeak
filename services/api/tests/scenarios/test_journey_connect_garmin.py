"""Journey 1 — "I connect Garmin and the coach gets to know me" (DESIGN.md §5, §6, §7 Phase A).

Each persona's full history goes through the real first daily pull: bounded backfill →
observation store → deterministic extractors → governed traits → analysis message in the
coach thread. The assertions are what the coach should *conclude* about this athlete.
"""

from __future__ import annotations

from collections.abc import Callable
from datetime import date

import pytest

from app.coach.feed import is_analysis_message
from app.data.observation import ObservationQuery
from app.models import SINGLE_USER_ID
from app.models.profile import CONFIRMABLE_TRAIT_KEYS

from .harness import Scenario
from .personas import NO_HISTORY, PERSONAS

ALL = list(PERSONAS)
LLM_SOURCES = {"inferred_llm", "inferred_chat"}


# ------------------------------------------------------------ universal invariants
@pytest.mark.parametrize("name", ALL)
def test_backfill_stores_every_workout_and_completes(scenario, name):
    s: Scenario = scenario(name)
    s.connect_garmin()

    stored = s.container.repo.query_observations(ObservationQuery(user_id=SINGLE_USER_ID))
    parents = {o.payload.get("parent_external_id") or o.external_id for o in stored}
    missing = [a.external_id for a in s.history.activities if a.external_id not in parents]
    assert not missing, f"{len(missing)} workout(s) never reached the observation store"
    assert s.container.garmin.is_backfill_complete(SINGLE_USER_ID)


@pytest.mark.parametrize("name", ALL)
def test_next_daily_pull_is_idempotent(scenario, name):
    s: Scenario = scenario(name)
    s.connect_garmin()
    before = {k: t["value"] for k, t in s.traits().items()}
    n_before = len(s.container.repo.query_observations(ObservationQuery(user_id=SINGLE_USER_ID)))

    s.daily_pull()

    n_after = len(s.container.repo.query_observations(ObservationQuery(user_id=SINGLE_USER_ID)))
    assert n_after == n_before, "re-pulling the same days must not duplicate observations"
    after = {k: t["value"] for k, t in s.traits().items()}
    assert after == before, "no new evidence ⇒ the profile must not move"


@pytest.mark.parametrize("name", ALL)
def test_only_steerable_traits_are_asked_and_numbers_stay_deterministic(scenario, name):
    s: Scenario = scenario(name)
    s.connect_garmin()
    profile = s.profile()

    assert set(profile["to_confirm"]) <= CONFIRMABLE_TRAIT_KEYS, (
        "hard facts / data inferences must be kept silently, never queued as questions (§7.5)"
    )
    for t in profile["traits"]:
        if isinstance(t["value"], int | float) and not isinstance(t["value"], bool):
            assert t["source"] not in LLM_SOURCES, f"{t['key']}: numbers belong to extractors (§5)"


def test_inferred_schedule_is_offered_for_confirmation(scenario):
    s: Scenario = scenario("steady_intermediate")
    s.connect_garmin()
    to_confirm = set(s.profile()["to_confirm"])
    assert to_confirm & {"primary_training_days", "avg_sessions_per_week"}, to_confirm


@pytest.mark.parametrize("name", ALL)
def test_coach_posts_what_it_learned(scenario, name):
    """With a plan, the first import's summary lands in the coach thread (§3, §11).
    Before a plan the onboarding takes the history in instead (test_journey_welcome.py)."""
    s: Scenario = scenario(name)
    _with_plan(s)
    s.connect_garmin()
    msgs = _analysis_messages(s)
    assert msgs, "the analysis-done message must land in the coach thread (§3, §11)"
    assert "garmin" in msgs[-1].lower()


@pytest.mark.parametrize("name", ALL)
def test_before_a_plan_the_history_goes_into_the_onboarding(scenario, name):
    s: Scenario = scenario(name)
    s.connect_garmin()
    s.tap("goal", "get_stronger")
    q = s.onboarding()["question"]
    said = "\n".join([m["content"] for m in s.coach_messages() if m["role"] == "assistant"]
                     + [q["text"] if q else ""])
    assert "garmin" in said.lower(), said
    assert "I've been through your Garmin history" not in said, "no separate summary"


def _with_plan(s: Scenario) -> None:
    s.declare_intake()
    s.build_plan()


def _analysis_messages(s: Scenario) -> list[str]:
    return [m["content"] for m in s.coach_messages()
            if m["role"] == "assistant" and is_analysis_message(m["content"])]


def test_daily_resync_does_not_repeat_the_analysis_message(scenario):
    """The Garmin analysis summary is onboarding: once after the first import, not
    every morning when the daily sync brings a new workout and fresh recovery data."""
    s: Scenario = scenario("steady_intermediate")
    _with_plan(s)
    s.connect_garmin()
    assert len(_analysis_messages(s)) == 1

    last = max((a for a in s.history.activities if a.exercise_sets), key=lambda a: a.day)
    today = date.today()
    s.container.garmin.add(last.model_copy(update={
        "external_id": "resync-new-workout", "day": today,
        "start": last.start.replace(year=today.year, month=today.month, day=today.day),
    }))
    s.daily_pull()
    s.daily_pull()

    assert len(_analysis_messages(s)) == 1, _analysis_messages(s)


RAW_KEYS = ("days_since_training", "detraining_flag", "e1rm:", "volume_by_muscle_group",
            "monotony", "exercise_diversity")


def test_analysis_message_reads_like_a_coach(scenario):
    s: Scenario = scenario("steady_intermediate")
    _with_plan(s)
    s.connect_garmin()
    text = _analysis_messages(s)[-1]
    leaked = [k for k in RAW_KEYS if k in text]
    assert not leaked, f"raw trait keys shown to the athlete: {leaked}"
    for jargon in ("trait", "(s)", "to confirm"):
        assert jargon not in text, f"app internals shown to the athlete: {jargon!r}"
    assert "3" in text and "squat" in text.lower(), "should mention frequency and top lifts"


# ------------------------------------------------------------ per-persona conclusions
Check = Callable[[Scenario], None]


def sessions_per_week(lo: float, hi: float) -> Check:
    def check(s: Scenario) -> None:
        v = s.value("avg_sessions_per_week")
        assert v is not None and lo <= v <= hi, f"avg_sessions_per_week={v}, want {lo}–{hi}"
    return check


def training_days(*days: str) -> Check:
    def check(s: Scenario) -> None:
        v = s.value("primary_training_days")
        assert v is not None and set(v) == set(days), f"primary_training_days={v}, want {days}"
    return check


def detraining(expected: bool) -> Check:
    def check(s: Scenario) -> None:
        assert s.value("detraining_flag") is expected
        assert s.planning_inputs().get("detraining_flag") is expected
    return check


def e1rm_near(exercise_key: str, expected_kg: float, tol: float = 0.07) -> Check:
    def check(s: Scenario) -> None:
        v = s.value(f"e1rm:{exercise_key}")
        assert v is not None, f"no e1RM for {exercise_key}"
        assert abs(v - expected_kg) <= expected_kg * tol, (
            f"e1rm:{exercise_key}={v} kg, current capacity ≈ {expected_kg} kg (±{tol:.0%})"
        )
    return check


def trait_status(key_prefix: str, status: str) -> Check:
    def check(s: Scenario) -> None:
        hits = {k: t["status"] for k, t in s.traits().items() if k.startswith(key_prefix)}
        assert hits, f"no {key_prefix}* traits"
        assert set(hits.values()) == {status}, hits
    return check


def planning_input(field: str, pred: Callable[[object], bool], want: str) -> Check:
    def check(s: Scenario) -> None:
        v = s.planning_inputs().get(field)
        assert pred(v), f"planning_inputs.{field}={v!r}, want {want}"
    return check


def recovery_z(lo: float, hi: float) -> Check:
    def check(s: Scenario) -> None:
        v = s.value("hrv_readiness")
        assert v is not None and lo <= v <= hi, f"hrv_readiness={v}, want {lo}…{hi}"
    return check


def has_trait(key: str) -> Check:
    def check(s: Scenario) -> None:
        assert s.trait(key) is not None, f"profile has no {key!r} trait"
    return check


def trait_value(key: str, expected: object) -> Check:
    def check(s: Scenario) -> None:
        assert s.value(key) == expected, f"{key}={s.value(key)!r}, want {expected!r}"
    return check


#: Epley on the last week's 5×5 top sets (120 kg squat → 140 kg).
STEADY_SQUAT_NOW = 140.0


EXPECTATIONS: list = [
    # steady intermediate — the happy path
    pytest.param("steady_intermediate", sessions_per_week(2.7, 3.1), id="steady-freq"),
    pytest.param("steady_intermediate", training_days("Monday", "Wednesday", "Friday"),
                 id="steady-days"),
    pytest.param("steady_intermediate", detraining(False), id="steady-not-detrained"),
    pytest.param("steady_intermediate", recovery_z(-1.0, 1.0), id="steady-recovery-normal"),
    pytest.param("steady_intermediate", trait_status("e1rm:", "active"), id="steady-e1rm-active"),
    pytest.param("steady_intermediate", e1rm_near("barbell_back_squat", STEADY_SQUAT_NOW),
                 id="steady-e1rm-current"),
    pytest.param("steady_intermediate",
                 planning_input("days_per_week", lambda v: v == 3, "3"),
                 id="steady-days-to-planner"),
    pytest.param("steady_intermediate", has_trait("session_minutes"),
                 id="steady-session-length"),
    pytest.param("steady_intermediate",
                 planning_input("experience_band", lambda v: v == "intermediate",
                                "intermediate"),
                 id="steady-experience"),
    # returning after a 16-week layoff
    pytest.param("returning_after_layoff", detraining(True), id="layoff-detrained"),
    pytest.param("returning_after_layoff",
                 lambda s: _assert(s.value("days_since_training") >= 100,
                                   f"days_since_training={s.value('days_since_training')}"),
                 id="layoff-days-since"),
    pytest.param("returning_after_layoff",
                 planning_input("ramp", lambda v: v is not None and v < 1.0, "< 1.0"),
                 id="layoff-conservative-ramp"),
    pytest.param("returning_after_layoff", trait_status("e1rm:", "stale"),
                 id="layoff-e1rm-stale"),
    pytest.param("returning_after_layoff",
                 planning_input("e1rm_estimates", lambda v: v == {}, "{} (stale ⇒ no auto-load)"),
                 id="layoff-no-stale-loads"),
    pytest.param("returning_after_layoff", trait_value("experience_level", "returning"),
                 id="layoff-experience"),
    # home dumbbell beginner
    pytest.param("home_dumbbell_beginner", sessions_per_week(1.7, 2.2), id="home-freq"),
    pytest.param("home_dumbbell_beginner", training_days("Tuesday", "Saturday"),
                 id="home-days"),
    pytest.param("home_dumbbell_beginner", has_trait("e1rm:dumbbell_bench_press"),
                 id="home-e1rm"),
    pytest.param("home_dumbbell_beginner", trait_value("equipment_access", ["dumbbell"]),
                 id="home-equipment"),
    pytest.param("home_dumbbell_beginner", trait_value("experience_level", "beginner"),
                 id="home-experience"),
    pytest.param("home_dumbbell_beginner", trait_value("session_minutes", 40),
                 id="home-session-length"),
    # overreaching: last 4 weeks HRV sliding, RHR up, RPE → 10
    pytest.param("overreaching", recovery_z(-5.0, -1.0), id="overreach-hrv-suppressed"),
    pytest.param("overreaching", detraining(False), id="overreach-not-detrained"),
]


def _assert(cond: bool, msg: str) -> None:
    assert cond, msg


@pytest.mark.parametrize(("name", "check"), EXPECTATIONS)
def test_coach_concludes(scenario, name, check):
    s: Scenario = scenario(name)
    s.connect_garmin()
    check(s)


# ------------------------------------------------- watch history without logged sets
def test_history_without_sets_builds_a_clean_profile(scenario):
    """Regression (2026-11-24 production sync): with no per-set data the detraining
    extractor built a trait with value=None, ProfileTrait rejected it, and the failure was
    swallowed on every sync. The suite-wide guard (tests/conftest.py) now fails on that;
    here we also pin what the coach *should* conclude from set-less strength sessions."""
    s: Scenario = scenario("watch_no_sets")
    s.connect_garmin()

    traits = s.traits()
    assert all(t["value"] is not None for t in traits.values()), "unknown ⇒ absent, not null"
    assert not any(k.startswith("e1rm:") for k in traits), "no sets ⇒ no strength numbers"
    last = max(s.history.strength_days)
    assert s.value("days_since_training") == (date.today() - last).days, (
        "the watch recorded the sessions, so the coach knows when they last trained"
    )


@pytest.mark.parametrize("name", [n for n in ALL if n not in NO_HISTORY])
def test_weekly_synthesis_runs_on_synced_data_up_to_the_model_call(scenario, name):
    """The scheduler's periodic synthesis job, minus its keyless early return: on a real
    synced history it must get all the way to the model call. In production (2026-11-24)
    it crashed before that on every run, which no keyless test noticed."""
    from app.knowledge.periodic import run_periodic_synthesis
    from app.knowledge.retriever import KnowledgeRetriever
    from app.knowledge.synthesizer import Synthesizer
    from app.llm.gateway import LLMNotConfiguredError

    s: Scenario = scenario(name)
    s.connect_garmin()
    c = s.container
    synth = Synthesizer(c.gateway, KnowledgeRetriever(c.knowledge_repo), c.settings)
    with pytest.raises(LLMNotConfiguredError):
        run_periodic_synthesis(
            repo=c.repo, synthesizer=synth, gate=c.curation, user_id=SINGLE_USER_ID,
            settings=c.settings, force=True,
        )
