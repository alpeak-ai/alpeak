"""Plain words for effort and weights (DESIGN.md §7; onboarding plan PR D copy rules).

RIR stays inside the app; what the athlete reads says when to stop ("stop when you could do
2 to 3 more", as the website says it), gives a weight or
a way to choose one, and never names app internals.
"""

from __future__ import annotations

import re

import pytest

from app.coach import start_loads
from app.coach.session_edit import plain_numbers, summarize_change
from app.models import IntensityType, Prescription
from app.models.effort import in_the_tank
from app.rulebook import get

JARGON = re.compile(r"\b(rir|rpe|e1rm|1rm|deload|session|sessions|block|blocks|trait|"
                    r"profile|server|api key)\b", re.IGNORECASE)


def _p(**kw) -> Prescription:
    base = {"exercise_id": "barbell_bench_press", "display_name": "Barbell Bench Press",
            "sets": 3, "rep_low": 8, "rep_high": 12, "intensity_value": 2.0}
    return Prescription(**{**base, **kw})


@pytest.mark.parametrize(("rir", "words"), [
    (0, "0 reps in reserve"), (1, "1–2 reps in reserve"),
    (2, "2–3 reps in reserve"), (2.5, "2–3 reps in reserve"),
    (3, "3–4 reps in reserve"), (None, None),
])
def test_reps_in_the_tank(rir, words):
    assert in_the_tank(rir) == words


def test_every_kind_of_exercise_gets_a_cue():
    # Weighted, nothing known: a first guess to try (load.first_guess.v2, nobody's answers
    # yet: the rule's defaults), with the effort to aim for.
    assert re.fullmatch(r"Try \d+(\.5)? kg, bar included · 2–3 reps in reserve", _p().cue), _p().cue
    assert _p().needs_weight and _p().effort == "2–3 reps in reserve"
    assert _p(exercise_id="dumbbell_bicep_curl", display_name="Dumbbell Bicep Curl").cue.startswith("Try ")
    assert "kg per dumbbell ·" in _p(exercise_id="dumbbell_bicep_curl", display_name="Dumbbell Bicep Curl").cue

    # A known weight: start there.
    known = _p(start_kg=42.5, start_from="declared")
    assert known.cue == "Start at 42.5 kg, bar included · 2–3 reps in reserve" and not known.needs_weight
    dumbbell = _p(exercise_id="dumbbell_bench_press", display_name="Dumbbell Bench Press",
                  start_kg=20.0)
    assert dumbbell.cue == "Start at 20 kg per dumbbell · 2–3 reps in reserve"
    # Bodyweight and holds.
    push_up = _p(exercise_id="pushups", display_name="Push-Up")
    assert push_up.cue == "Bodyweight · 2–3 reps in reserve" and not push_up.needs_weight
    plank = _p(exercise_id="plank", display_name="Plank", rep_low=None, rep_high=None,
               work_seconds=30)
    assert plank.cue == "Hold steady for 30 s"
    assert _p(intensity_type=IntensityType.rpe, intensity_value=8.0).effort == "effort 8 out of 10"
    for p in (_p(), known, dumbbell, push_up, plank):
        assert JARGON.search(p.cue) is None, p.cue


def test_a_weight_is_said_the_way_it_is_picked_up():
    # One dumbbell or kettlebell held (goblet squat, one-arm row, swing): "a 14 kg
    # dumbbell"; "per dumbbell" read as holding two (blind user review 2026-12-18).
    goblet = _p(exercise_id="goblet_squat", display_name="Goblet Squat")
    assert goblet.one_implement and re.match(r"Try a \d+(\.5)? kg dumbbell ·", goblet.cue), goblet.cue
    row = _p(exercise_id="one_arm_dumbbell_row", display_name="One-Arm Dumbbell Row", start_kg=22.0)
    assert row.cue.startswith("Start with a 22 kg dumbbell")
    swing = _p(exercise_id="kettlebell_swing", display_name="Kettlebell Swing", start_kg=16.0)
    assert swing.cue.startswith("Start with a 16 kg kettlebell")
    # A pair: per dumbbell. A barbell: the bar counts. A machine: just the weight.
    assert not _p(exercise_id="dumbbell_bench_press", display_name="Dumbbell Bench Press").one_implement
    assert _p(start_kg=60.0).cue.startswith("Start at 60 kg, bar included")
    assert _p(exercise_id="leg_press", display_name="Leg Press", start_kg=80.0).cue.startswith("Start at 80 kg ·")


def test_a_plan_stored_with_the_old_start_note_reads_into_the_field():
    p = Prescription.model_validate({
        "exercise_id": "barbell_back_squat", "display_name": "Barbell Back Squat",
        "rep_low": 5, "rep_high": 8, "intensity_value": 2,
        "notes": "Start ~117.5 kg (from your measured e1RM); Stretch: one rung up"})
    assert (p.start_kg, p.start_from, p.notes) == (117.5, "measured", "Stretch: one rung up")
    assert p.cue.startswith("Start at 117.5 kg")


def test_a_plan_stored_with_a_swap_in_its_notes_drops_it():
    def note(text):
        return Prescription.model_validate({
            "exercise_id": "barbell_back_squat", "display_name": "Barbell Back Squat",
            "notes": text}).notes

    assert note("À la place de Développé au sol à un bras au kettlebell, amplitude complète.") is None
    assert note("In place of Goblet Squat, for this workout.") is None
    assert note("Keep your elbows in") == "Keep your elbows in"


def test_change_cards_say_effort_in_plain_words():
    before = [_p(id="a")]
    after = [_p(id="a", intensity_value=3.0)]
    text = summarize_change(before, after)
    assert text == "Barbell Bench Press 3×8-12, 2–3 reps in reserve → 3×8-12, 3–4 reps in reserve"
    assert plain_numbers(_p(rest_override_seconds=90)) == "3×8-12, 2–3 reps in reserve, rest 1.5 min"
    assert JARGON.search(text) is None


def test_the_rule_books_why_texts_are_plain():
    """The "Why?" sheets show these texts on the workout itself."""
    for rule in get().rules:
        texts = rule.why.values() if isinstance(rule.why, dict) else [rule.why]
        for text in texts:
            if text:
                hit = JARGON.search(re.sub(r"\{[a-z_]+\}", "", text))  # not the {facts}
                assert hit is None, f"{rule.id}: {hit.group(0)!r} in {text!r}"


def test_starting_weight_from_an_estimate():
    # 75 kg best single, 8 reps with 2 in reserve: Epley at 10 reps, in 2.5 kg steps.
    assert start_loads.load_for(75.0, _p()) == 55.0
    assert start_loads.load_for(75.0, _p(rep_low=None, rep_high=None, work_seconds=30)) is None
    assert start_loads.estimate_1rm(60, 8) == pytest.approx(75.0, abs=1.5)
    assert start_loads.known_value({"weight_kg": 60, "reps": 8}) == (60.0, 8)
    assert start_loads.known_value({"weight_kg": 60, "reps": 40}) is None
    assert start_loads.known_value("60x8") is None
