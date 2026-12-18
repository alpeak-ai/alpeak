"""Rule book + decision trace (DESIGN.md §10). Real rule book, real catalog, real planner.

The rule book is the planner's source of numbers and the plan's explanation: every
prescription says which rules picked it, dosed it and set its rest, in plain words; the
evidence behind each rule (claims, checked sources) stays behind `GET /rulebook/rules/{id}`.
"""

from __future__ import annotations

import json
import re
from datetime import date

import pytest
from fastapi.testclient import TestClient

from app import rulebook
from app.coach import adaptation, capability, long_loop, medium_loop, planner, rest, safety
from app.data.exercise_db import get_catalog
from app.models import DiffOp, DiffOpType, PlanDiff, PlanningInputs, UserModel
from app.models.plan import HOLD_SECONDS
from app.rulebook import RuleBook, pack

BOOK = rulebook.get()
CATALOG = get_catalog()
TODAY = date(2026, 11, 25)
GEAR = ["barbell", "dumbbell", "cable", "machine", "body only"]


def _plan(goal="hypertrophy", days=3, inputs=None, **user):
    u = UserModel(days_per_week=days, goals=[goal], equipment=GEAR, **user)
    return planner.generate_plan(u, CATALOG, start=TODAY, inputs=inputs)


# ------------------------------------------------------------------ the book itself
class TestBook:
    def test_size_and_links(self):
        assert 40 <= len(BOOK.rules) <= 130
        cited = {c for r in BOOK.rules for c in r.claims}
        # A claim may wait for its rule: a topic the evidence run opened reaches the coach's
        # chat through its knowledge pack before a rule is built on it.
        assert cited <= {c.id for c in BOOK.claims}, "every rule's claims exist"
        sourced = {s for c in BOOK.claims for s in c.sources}
        assert {s.id for s in BOOK.sources} == sourced, "every source backs a claim"

    def test_claim_searches_look_only_at_titles_and_abstracts(self):
        # A bare term matches Europe PMC's full text: the most cited reviews that merely
        # mention it somewhere crowd out the ones about the claim (evidence run, 2026-11-30).
        for c in BOOK.claims:
            bare = re.sub(r'TITLE_ABS:("[^"]+"|[\w-]+)|\b(AND|OR|NOT)\b|[()\s]', "", c.search)
            assert bare == "", f"{c.id}: unscoped search terms {bare!r}"

    def test_every_source_was_opened_and_is_secondary_evidence(self):
        for s in BOOK.sources:
            assert s.checked.read in ("full_text", "abstract"), s.id
            assert s.doi or s.pmid, s.id
            assert s.url.startswith("https://"), s.id

    def test_evidence_rules_cite_claims_and_safety_rules_are_locked(self):
        for r in BOOK.rules:
            if r.basis in ("evidence", "consensus"):
                assert r.claims, r.id
            assert (r.basis == "safety") == r.locked, r.id

    def test_rules_give_ranges_the_default_sits_in(self):
        for r in BOOK.rules:
            for key, (low, high) in r.range.items():
                assert low <= r.then[key] <= high, r.id

    def test_a_claim_on_an_unread_source_is_refused(self):
        raw = BOOK.model_dump()
        raw["sources"][0]["checked"]["read"] = "metadata"
        with pytest.raises(ValueError, match="only checked for its citation"):
            RuleBook.model_validate(raw)

    def test_a_default_outside_its_range_is_refused(self):
        raw = BOOK.model_dump()
        r = next(r for r in raw["rules"] if r["id"] == "dose.hypertrophy.compound.v1")
        r["then"]["rep_high"] = 40
        with pytest.raises(ValueError, match="outside its range"):
            RuleBook.model_validate(raw)

    def test_pick_is_most_specific(self):
        assert BOOK.pick("dose", goal_band="strength", lift="compound").id == \
            "dose.strength.compound.v1"
        assert BOOK.pick("dose", goal_band="strength", lift="hold").id == "dose.hold.v1"
        with pytest.raises(KeyError):
            BOOK.pick("dose", goal_band="yoga", lift="compound")


class TestCodeReadsTheBook:
    """The numbers live in the rule book; code constants are read from it, and the
    locked safety rules match the validator's invariants."""

    def test_dose_and_rest_tables(self):
        s = planner.GOAL_PARAMS["strength"]
        assert (s.rep_low, s.rep_high, s.rir, s.main_sets) == (4, 6, 2.0, 4)
        h = planner.GOAL_PARAMS["hypertrophy"]
        assert (h.rep_low, h.rep_high, h.isolation_rep_low, h.isolation_rep_high) == (6, 12, 10, 15)
        assert rest.REST_TABLE["strength"]["heavy"] == BOOK.rule("rest.strength.v1")["heavy"]
        assert rest.SUPERSET_ROUND_REST == BOOK.rule("rest.superset_round.v1").then

    def test_locked_and_reference_values_match_the_code(self):
        def v(rule, key):
            return BOOK.rule(rule)[key]
        assert safety.MAX_WEEKLY_SETS_PER_MUSCLE == v("safety.volume_ceiling.v1",
                                                       "max_sets_per_muscle")
        assert safety.MAX_SETS_PER_SESSION == v("safety.sets_per_exercise.v1", "max_sets")
        assert safety.MAX_WEEKLY_SET_INCREASE_PER_MUSCLE == v("safety.weekly_increase.v1",
                                                               "max_increase")
        assert safety.MIN_WEEKLY_SETS_PER_MUSCLE == v("volume.weekly_floor.v1",
                                                      "min_sets_per_muscle")
        assert (rest.MIN_REST, rest.MAX_REST) == (v("safety.rest_bounds.v1", "min_seconds"),
                                                  v("safety.rest_bounds.v1", "max_seconds"))
        assert HOLD_SECONDS == v("dose.hold.v1", "work_seconds")
        assert long_loop.DETRAINING_THRESHOLD_DAYS == v("ramp.detraining.v1", "days_off")
        assert medium_loop.MIN_SESSIONS_FOR_SIGNAL == v("progression.medium_loop.v1",
                                                        "min_sessions")
        assert medium_loop.MAX_SETS_CHANGE_PER_PASS == v("progression.medium_loop.v1",
                                                         "max_sets_change")
        assert capability.STRETCHES_BY_PUSH == v("selection.stretch.v1", "budget")


# ------------------------------------------------------------------ decision trace
def _rules(trail):
    return [w.rule for w in trail]


class TestTrace:
    def test_every_prescription_says_why_it_was_picked_dosed_and_rested(self):
        plan = _plan()
        for s in plan.all_sessions():
            assert {w.kind for w in s.why} >= {"split"}
            for p in s.prescriptions:
                kinds = {w.kind for w in p.why}
                assert {"selection", "dose", "rest"} <= kinds, (p.display_name, p.why)
                assert all(BOOK.rule(w.rule) for w in p.why)

    def test_block_trace(self):
        why = _plan().blocks[0].why
        assert _rules(why)[:3] == ["goal.bands.v1", "frequency.athlete.v1", "schedule.spread.v1"]
        assert "deload.last_week.v1" in _rules(why)
        assert "Monday, Wednesday and Friday" in why[2].text
        assert "frequency.default_days.v1" in _rules(_plan(days=None).blocks[0].why)

    def test_trace_text_is_plain_coaching_language(self):
        """The athlete sees coaching words; papers stay behind the Why? menu."""
        authors = {a.split()[0].strip(",") for s in BOOK.sources for a in s.authors.split(",")}
        plan = _plan("strength", days=4)
        texts = [w.text for b in plan.blocks for w in b.why]
        texts += [w.text for s in plan.all_sessions() for w in s.why]
        texts += [w.text for s in plan.all_sessions() for p in s.prescriptions for w in p.why]
        for t in texts:
            assert "{" not in t and "et al" not in t and "meta-analysis" not in t, t
            assert not any(a in t for a in authors if len(a) > 3), t

    def test_dose_text_carries_the_numbers(self):
        main = _plan("strength").all_sessions()[0].prescriptions[0]
        dose = next(w for w in main.why if w.kind == "dose")
        assert dose.rule == "dose.strength.compound.v1"
        assert dose.text.startswith("4-6 heavy reps, stopping when you could still do 2 more")
        assert dose.facts["rep_low"] == 4
        assert any(w.rule == "volume.strength.main_lift.v1" for w in main.why)
        assert any(w.rule == "selection.main_lift_first.v1" for w in main.why)

    def test_rest_text_matches_the_rest(self):
        for p in _plan().all_sessions()[0].prescriptions:
            r = next(w for w in p.why if w.kind == "rest")
            assert r.facts["rest_seconds"] == p.rest_seconds
            assert r.text.startswith(rulebook.clock(p.rest_seconds))

    def test_undertrained_lead_names_the_measured_volume(self):
        inputs = PlanningInputs(undertrained_patterns=["squat"],
                                weekly_sets_by_pattern={"squat": 0.5, "push": 9})
        first = _plan(inputs=inputs).all_sessions()[0].prescriptions[0]
        lead = next(w for w in first.why if w.rule == "selection.undertrained_lead.v1")
        assert "0.5 sets of it a week" in lead.text

    def test_ramp_deload_and_session_window(self):
        plan = _plan(inputs=PlanningInputs(detraining_flag=True), session_minutes=45)
        assert "ramp.return.v1" in _rules(plan.blocks[0].why)
        week1 = plan.blocks[0].weeks[0].sessions[0]
        assert any(w.rule == "ramp.return.v1" for w in week1.prescriptions[0].why)
        window = next(w for w in week1.why if w.rule == "time.session_window.v1")
        assert "45-minute window" in window.text
        deload = plan.blocks[0].weeks[-1].sessions[0].prescriptions[0]
        assert any(w.rule == "deload.last_week.v1" and w.kind == "phase" for w in deload.why)

    def test_a_stretch_says_so(self):
        caps = {"vertical_pull": {"rung": 3, "source": "measured", "ready": True}}
        plan = _plan(inputs=PlanningInputs(capabilities=caps), days=4)
        hits = [p for s in plan.all_sessions() for p in s.prescriptions
                if any(w.rule == "selection.stretch.v1" for w in p.why)]
        assert hits and "A step up from your" in hits[0].why[0].text

    def test_a_swap_replaces_the_planners_reasons_with_the_change(self):
        plan = _plan()
        s = plan.all_sessions()[0]
        p = s.prescriptions[1]
        diff = PlanDiff(ops=[DiffOp(op=DiffOpType.swap_exercise, session_id=s.id,
                                    prescription_id=p.id, new_exercise_id="goblet_squat",
                                    new_display_name="Goblet Squat",
                                    rationale="Easier on your back this week.")])
        out = adaptation.apply_diff(plan, diff, CATALOG)
        swapped = next(x for x in out.all_sessions()[0].prescriptions if x.id == p.id)
        kinds = [w.kind for w in swapped.why]
        assert "selection" not in kinds and "dose" not in kinds
        change = next(w for w in swapped.why if w.kind == "change")
        assert change.text == "Easier on your back this week."
        assert "rest" in kinds  # re-derived with its rule

    def test_plan_round_trips_with_its_trace(self):
        from app.models import Plan

        plan = _plan()
        again = Plan.model_validate_json(plan.model_dump_json())
        assert again.all_sessions()[0].prescriptions[0].why == \
            plan.all_sessions()[0].prescriptions[0].why
        old = json.loads(plan.model_dump_json())
        for s in (s for b in old["blocks"] for w in b["weeks"] for s in w["sessions"]):
            s.pop("why")
            for p in s["prescriptions"]:
                p.pop("why")
        assert Plan.model_validate(old).all_sessions()[0].prescriptions[0].why == []


# ------------------------------------------------------------------ packs + API
def test_bundled_knowledge_packs_are_built_from_the_rule_book():
    for filename, built in pack.build().items():
        on_disk = (pack.PACKS_DIR / filename).read_text(encoding="utf-8")
        assert on_disk == pack.render(built), (
            f"{filename} is stale: run `uv run python -m app.rulebook.pack`")
    assert sorted(p.name for p in pack.PACKS_DIR.glob("*.json")) == sorted(pack.build())


@pytest.fixture
def client():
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
    yield c
    for k in env:
        os.environ.pop(k, None)
    get_settings.cache_clear()
    get_container.cache_clear()
    auth_mod._auth_provider = None


def test_rulebook_api(client):
    book = client.get("/rulebook").json()
    assert book["version"] == BOOK.version and len(book["rules"]) == len(BOOK.rules)
    one = client.get("/rulebook/rules/rest.hypertrophy.v1").json()
    assert one["rule"]["id"] == "rest.hypertrophy.v1"
    assert {s["id"] for s in one["sources"]} >= {"singer2024_rest"}
    assert all(s["citation"] for s in one["sources"])
    assert client.get("/rulebook/rules/nope.v1").status_code == 404


def test_rulebook_page_is_built_from_the_rule_book():
    from app.rulebook import docs

    assert docs.doc_path().read_text(encoding="utf-8") == docs.render(), (
        "docs/rulebook.md is stale: run `uv run python -m app.rulebook.docs`")


def test_rulebook_page_lists_every_domain():
    from app.rulebook import docs

    listed = {d for d, _ in docs._DOMAINS}
    assert {r.domain for r in BOOK.rules} <= listed, "add the new domain to docs._DOMAINS"
