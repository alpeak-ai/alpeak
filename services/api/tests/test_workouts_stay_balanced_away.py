"""Away with other equipment, a workout keeps one lift per main movement.

Swapping a workout's exercises for the away equipment (app/coach/away.py) could replace a
movement nothing in that kit trains (a vertical pull with bands) with a second lift for one
the workout already had. The plan checks then refused the change
(change.balanced_patterns.v1), and the whole trip was left unplanned ("I couldn't rework
your week"). When only a doubling stand-in fits, the sets now go to an exercise already in
the workout.

Swept over every persona and away kit, keyless, in memory.
"""

from __future__ import annotations

from datetime import date

from app.coach import away, novelty, planner, safety
from app.data.exercise_db import get_catalog
from tests.scenarios import personas as P

CATALOG = get_catalog()


def test_no_away_kit_leaves_a_workout_unbalanced():
    gaps: list[str] = []
    swept = 0
    for persona in [v for v in vars(P).values() if isinstance(v, P.Persona)]:
        plan = planner.generate_plan(persona.intake, CATALOG, weeks=3, start=date(2026, 12, 14))
        for kit, gear in away.KITS.items():
            after = plan.model_copy(deep=True)
            for s in after.all_sessions():
                new = away.adapt_session(s, CATALOG, list(gear), persona.intake, None,
                                         novelty.History(), rationale="away")
                if new:
                    s.prescriptions = new
                    swept += 1
            gaps += [f"{persona.name} {kit}: {i}"
                     for i in safety.pattern_gaps(plan, after, CATALOG)]
    assert swept > 100
    assert not gaps, gaps
