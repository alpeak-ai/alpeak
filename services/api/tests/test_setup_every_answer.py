"""Every answer combination of the setup screens leads to a programme (DESIGN.md §7).

Setup before signing in (apps/web GuestSetup.tsx) asks POST /setup/preview for the
programme once the last screen is done; with no programme back it reopens the questions.
A goal of their own ("Something else") and what to work around told only in words came
back with no programme, so the flow sent people back to the first screen, again and again
(2026-12-06). Here every answer the screens can send is tried:

- each screen on its own, with every answer it can send (each tile; every set of days for
  each number of days; every set of equipment; every set of body areas, with and without
  words; height and weight in either unit or skipped);
- the questions that shape the programme together (goal, experience, age, days a week,
  workout length, how the week is split), in every combination, the other screens
  cycling through all their answers alongside.

The answers are built the way the setup flow builds them (SetupFlow.tsx `finish`), from
the questions the server serves, so a new choice is covered without touching this file.
Keyless, in memory, the real code the route runs: a few seconds for ~10,000 combinations.
"""

from __future__ import annotations

import itertools
import re
from collections.abc import Iterator
from pathlib import Path

import pytest

from app.coach import onboarding
from app.models import UserModel
from app.models.profile import PlanningInputs
from app.routers.setup import PreviewIn, _drafted, _first_days, setup_preview
from app.routers.setup import _preview as preview_with_store

Answers = dict[str, list[str]]

FLOW = Path(__file__).resolve().parents[3] / "apps/web/src/components/SetupFlow.tsx"


def _choices() -> dict[str, list[str]]:
    form = onboarding.form(UserModel(user_id="setup-preview"), PlanningInputs())
    return {q.step: [c.value for c in q.choices] for q in form}


C = _choices()
WEEKDAYS = [d for d in C["training_days"] if d != "any"]
METRIC, IMPERIAL = "172 cm, 81.5 kg", "5 ft 8 in, 180 lb"


def goal_answers() -> list[Answers]:
    # "Something else" sends the tile; the words they typed go to the coach as a note.
    return [{"goal": [g]} for g in C["goal"]]


def experience_answers() -> list[Answers]:
    return [{"experience": [e]} for e in C["experience"]]


def about_answers() -> list[Answers]:
    out: list[Answers] = []
    # Day to day is optional (left blank, it isn't sent); height and weight are sent as
    # typed (either unit) or as a skip.
    for age, activity, sex, body in itertools.product(
            C["age"], [None, *C["activity"]], C["sex"], ["skip", METRIC, IMPERIAL]):
        a: Answers = {"age": [age], "sex": [sex], "body": [body]}
        if activity:
            a["activity"] = [activity]
        out.append(a)
    return out


def week_answers() -> list[Answers]:
    out: list[Answers] = []
    for d in C["days_per_week"]:
        n = int(d)
        # "Any days work", or exactly as many days as they train (the flow allows no other).
        day_sets = [["any"], *(list(s) for s in itertools.combinations(WEEKDAYS, n))]
        # How the week is split is only sent from 4 days a week.
        splits = C["split"] if n >= 4 else [None]
        for days, minutes, split in itertools.product(day_sets, C["session_minutes"], splits):
            a: Answers = {"days_per_week": [d], "training_days": days, "session_minutes": [minutes]}
            if split:
                a["split"] = [split]
            out.append(a)
    return out


def kit_answers() -> list[tuple[Answers, float | None]]:
    """Every set of equipment ("Nothing" stands alone), dumbbells with and without a
    weight."""
    kinds = [k for k in C["kit"] if k != "none"]
    out: list[tuple[Answers, float | None]] = [({"kit": ["none"]}, None)]
    for r in range(1, len(kinds) + 1):
        for s in itertools.combinations(kinds, r):
            out.append(({"kit": list(s)}, None))
            if "dumbbells" in s:
                out.append(({"kit": list(s)}, 12.5))
    return out


def injury_answers() -> list[Answers]:
    """"Nothing to note"; "Yes" with words only; "Yes" with any set of body areas (sent
    as the areas; words with them go to the coach as a note, the same answer)."""
    out: list[Answers] = [{"injuries": ["none"]}, {"injuries": ["explain"]}]
    for r in range(1, len(onboarding.INJURY_AREAS) + 1):
        out += [{"injuries": list(s)} for s in itertools.combinations(onboarding.INJURY_AREAS, r)]
    return out


SCREENS = {
    "goal": goal_answers, "experience": experience_answers, "about": about_answers,
    "week": week_answers, "injuries": injury_answers,
}
BASE: Answers = {
    "goal": ["get_fitter"], "experience": ["some"], "age": ["30_44"], "sex": ["unsaid"],
    "body": ["skip"], "days_per_week": ["3"], "training_days": ["any"],
    "session_minutes": ["45"], "kit": ["dumbbells"], "injuries": ["none"],
}
SCREEN_KEYS = {
    "goal": ["goal"], "experience": ["experience"],
    "about": ["age", "activity", "sex", "body"],
    "week": ["days_per_week", "training_days", "session_minutes", "split"],
    "kit": ["kit"], "injuries": ["injuries"],
}


def _with(base: Answers, screen: str, a: Answers) -> Answers:
    out = {k: v for k, v in base.items() if k not in SCREEN_KEYS[screen]}
    return {**out, **a}


def _preview(a: Answers, kg: float | None = None):
    return setup_preview(PreviewIn(answers=a, dumbbell_max_kg=kg))


def _ok(a: Answers, kg: float | None = None) -> None:
    r = _preview(a, kg)
    assert r.recap is not None and r.missing is None, (a, r.missing)
    assert re.match(r"^\d+ weeks, ", r.recap.plan), (a, r.recap.plan)
    assert r.recap.why.strip(), a


@pytest.mark.parametrize("screen", [*SCREENS, "kit"])
def test_every_answer_of_each_screen_gets_a_programme(screen: str):
    if screen == "kit":
        cases = [(_with(BASE, "kit", a), kg) for a, kg in kit_answers()]
    else:
        cases = [(_with(BASE, screen, a), None) for a in SCREENS[screen]()]
    assert cases
    for a, kg in cases:
        _ok(a, kg)


def _cycle(items: list) -> Iterator:
    return itertools.cycle(items)


def test_every_combination_of_the_questions_that_shape_the_programme():
    """Goal x experience x age x days x length x split, all of them; the rest of each
    screen rotates through every answer it can send alongside."""
    about = _cycle(about_answers())
    kits = _cycle(kit_answers())
    injuries = _cycle(injury_answers())
    count = 0
    for goal, exp, age, d, minutes in itertools.product(
            C["goal"], C["experience"], C["age"], C["days_per_week"], C["session_minutes"]):
        n = int(d)
        for split in (C["split"] if n >= 4 else [None]):
            kit, kg = next(kits)
            ab = {**next(about), "age": [age]}
            days = ["any"] if count % 2 else WEEKDAYS[:n]
            a: Answers = {
                "goal": [goal], "experience": [exp], **ab, "days_per_week": [d],
                "training_days": days, "session_minutes": [minutes], **kit, **next(injuries),
            }
            if split:
                a["split"] = [split]
            r = _preview(a, kg)
            assert r.recap is not None, (a, r.missing)
            # The week split they picked is the one the programme says.
            if split == "ppl":
                assert "push, pull and legs" in r.recap.plan, a
            elif n >= 4:
                assert "upper-body and lower-body" in r.recap.plan, a
            count += 1
    assert count > 5000


# "Something else" plans as get_fitter until the coach reads it (test below).
PLAN_GOALS = [g for g in C["goal"] if g != "other"]


@pytest.mark.parametrize("goal,age", list(itertools.product(PLAN_GOALS, C["age"])))
def test_every_combination_builds_its_first_week(goal: str, age: str):
    """The plan screen's week is the real programme build (as after sign-in).
    From 60, 4 or 5 days a week failed it: the balance finisher on every workout counted as
    calves on days in a row, the build refused its own programme and setup showed a server
    error (2026-12-10). Goal x age x experience x days x split, every one built; length,
    days chosen or any, equipment, body areas and the rest of the about screen rotating
    alongside. Split by goal and age so the parallel run spreads it."""
    about = _cycle(about_answers())
    kits = _cycle(kit_answers())
    injuries = _cycle(injury_answers())
    minutes = _cycle(C["session_minutes"])
    count = 0
    for exp, d in itertools.product(C["experience"], C["days_per_week"]):
        n = int(d)
        for split in (C["split"] if n >= 4 else [None]):
            kit, kg = next(kits)
            a: Answers = {
                "goal": [goal], "experience": [exp], **next(about), "age": [age],
                "days_per_week": [d], "training_days": ["any"] if count % 2 else WEEKDAYS[:n],
                "session_minutes": [next(minutes)], **kit, **next(injuries),
            }
            if split:
                a["split"] = [split]
            out, repo, user = preview_with_store(PreviewIn(answers=a, dumbbell_max_kg=kg))
            assert out.recap is not None, (a, out.missing)
            assert _first_days(_drafted(repo, user)), a
            count += 1
    assert count == len(C["experience"]) * sum(
        len(C["split"]) if int(d) >= 4 else 1 for d in C["days_per_week"])


def test_a_goal_in_their_own_words_shows_an_all_round_programme_until_the_coach_reads_it():
    own = _preview({**BASE, "goal": ["other"]}).recap
    fitter = _preview(BASE).recap  # BASE's goal is "get_fitter"
    assert own is not None and fitter is not None
    assert (own.plan, own.why) == (fitter.plan, fitter.why)


@pytest.mark.parametrize("left_out,screen_step", [
    ("goal", "goal"), ("experience", "experience"), ("age", "age"), ("sex", "sex"),
    ("days_per_week", "days_per_week"), ("training_days", "training_days"),
    ("session_minutes", "session_minutes"), ("kit", "kit"), ("injuries", "injuries"),
])
def test_an_unanswered_question_is_named_so_the_flow_opens_its_screen(left_out, screen_step):
    """Never the first screen by default: the flow reopens the screen that still needs an
    answer (GuestSetup.tsx `screenOf(missing)`)."""
    r = _preview({k: v for k, v in BASE.items() if k != left_out})
    assert r.recap is None and r.missing == screen_step


def test_the_web_flow_asks_every_question_and_knows_every_body_area():
    """The setup flow's screens (SetupFlow.tsx SCREENS) hold every question the server
    serves (a question with no screen could never be answered), and its body areas are
    the ones the server reads."""
    src = FLOW.read_text()
    shown = set(re.findall(r"steps: \[([^\]]*)\]", src))
    steps = {s for group in shown for s in re.findall(r"'(\w+)'", group)}
    # How the week is split is asked on the week screen, from 4 days (its own block).
    assert set(C) - {"split"} <= steps, set(C) - steps
    assert "q('split')" in src or "'split'" in src
    areas = re.search(r"const AREAS[^=]*=\s*\[(.*?)\n\]", src, re.DOTALL)
    assert areas
    web = [v.lower() for v in re.findall(r"\['([^']+)', msg`", areas.group(1))]
    assert web == list(onboarding.INJURY_AREAS)
