"""Journey — "Each workout runs in a sensible order: the big lifts while I'm fresh, core last".

The planner picks one exercise per movement slot and kept the slots' order, so a plank or a
cable crunch could come before a split squat or a hip thrust, a fly before a row, and a
barbell hip thrust last after leg curls. After the day's lead lift, the lifts now run
explosive, multi-joint, single-joint, then core work (selection.big_lifts_first.v1,
selection.core_last.v1); cardio, balance and pelvic floor finishers stay at the very end.
"""

from __future__ import annotations

import pytest

from .harness import Scenario
from .personas import PERSONAS

CORE = {"core", "rotation", "carry"}
FINISHERS = {"cardio", "mobility", "balance"}


def _tier(ex) -> int:
    if ex.movement_pattern is not None and ex.movement_pattern.value in CORE:
        return 3
    if ex.category in ("plyometrics", "olympic weightlifting"):
        return 0
    return 1 if ex.mechanic == "compound" else 2


def _lifts(s: Scenario, session: dict) -> list[tuple[dict, object]]:
    out = []
    for p in session["prescriptions"]:
        ex = s.exercise(p["exercise_id"])
        if ex.category in FINISHERS or ex.id in ("single_leg_balance", "breathing_pelvic_floor"):
            continue
        out.append((p, ex))
    return out


@pytest.mark.parametrize("name", list(PERSONAS))
def test_big_lifts_come_before_small_ones_and_core_comes_last(scenario, name):
    s: Scenario = scenario(name)
    s.connect_garmin()
    s.declare_intake()
    plan = s.build_plan()
    for ses in s.sessions(plan):
        lifts = _lifts(s, ses)
        names = [ex.name for _, ex in lifts]
        # Core work after every other lift.
        seen_core = False
        for _, ex in lifts:
            if _tier(ex) == 3:
                seen_core = True
            else:
                assert not seen_core, f"{ses['date']}: {ex.name} after core work in {names}"
        # After the lead lift, the rounds run big to small. In paired sets a round is a
        # pair, led by its first lift.
        rounds, groups = [], set()
        for p, ex in lifts[1:]:
            g = p.get("superset_group")
            if g and g in groups:
                continue
            if g:
                groups.add(g)
            rounds.append(ex)
        tiers = [_tier(ex) for ex in rounds if _tier(ex) < 3]
        assert tiers == sorted(tiers), f"{ses['date']}: out of order {names}"


@pytest.mark.parametrize("name", list(PERSONAS))
def test_finishers_stay_at_the_end(scenario, name):
    s: Scenario = scenario(name)
    s.connect_garmin()
    s.declare_intake()
    plan = s.build_plan()
    for ses in s.sessions(plan):
        kinds = [s.exercise(p["exercise_id"]) for p in ses["prescriptions"]]
        finisher = [ex.category in FINISHERS
                    or ex.id in ("single_leg_balance", "breathing_pelvic_floor") for ex in kinds]
        if True in finisher:
            first = finisher.index(True)
            assert all(finisher[first:]), f"{ses['date']}: a lift after a finisher"
