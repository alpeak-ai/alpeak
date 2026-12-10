"""The plan brief: what the athlete told the coach, as inputs the planner understands.

Plan doc "Coach that acts on everything athletes say", PR 4. Coach notes (PR 3) keep what
no profile field holds; the model already read each one into typed fields when the athlete
said it (heard.py: exercise, weekday, effort, focus). The brief turns those fields into
planner inputs, in code, at every build (first plan, start over, each new block):

- **Priority lifts** ("the deadlift matters most"): picked for their pattern whenever it
  comes round, and that pattern leads the workouts it is in.
- **Lighter weekdays** ("Fridays I'm always wiped"): one set fewer per exercise on that
  day, every week.
- **Focus areas** ("I want to fix my posture"): one exercise for it at the end of each
  workout (upper back for posture, a mobility drill, core, balance), or cardio minutes.
- **Training seated** (a wheelchair, can't stand): only exercises done from a chair, and
  seated cardio.
- **Other activity** ("I run twice a week", "yoga on Sundays"): named in the plan's
  weekly activity advice as counting toward it.

Nothing here reads free text: only the typed fields the model filled. Notes the brief
can't use yet (an event date) stay notes the coach reads every turn.
"""

from __future__ import annotations

from dataclasses import dataclass

from app.models import CoachNote

#: The coach note that says they train seated (app/coach/setup_turn.py keeps it).
SEATED_NOTE = "Trains seated"

_WEEKDAY = {"monday": 0, "tuesday": 1, "wednesday": 2, "thursday": 3, "friday": 4,
            "saturday": 5, "sunday": 6}

#: Exercises for each focus area, best first (the first the athlete can do is used).
FOCUS_PICKS: dict[str, tuple[str, ...]] = {
    "posture": ("face_pull", "cable_rear_delt_fly", "reverse_flyes", "lying_rear_delt_raise",
                "seated_bent_over_rear_delt_raise", "band_pull_apart"),
    # Mobility: a few stretches close each workout (mobility.stretches.v1), picked for
    # the day, not one fixed move.
    "mobility": (),
    # Separate stretching workouts on rest days, only when asked (mobility.stretches.v1).
    "stretching_days": (),
    # Short hard efforts at the end of some workouts, or none: steady cardio instead
    # (cardio.hard_efforts.v1).
    "hiit": (),
    "steady_cardio": (),
    "core": ("dead_bug", "bird_dog", "plank"),
    "balance": ("single_leg_balance",),
}


#: Cardio preferences that undo each other (cardio.hard_efforts.v1).
_OPPOSITE = {"hiit": "steady_cardio", "steady_cardio": "hiit"}


@dataclass(frozen=True)
class PlanBrief:
    #: Normalized lift names that matter most (matched like preferred lifts).
    priority: tuple[str, ...] = ()
    #: Weekdays (0 = Monday) the athlete said they're tired on.
    lighter_days: frozenset[int] = frozenset()
    #: Focus areas from FOCUS_PICKS, or "cardio".
    focus: tuple[str, ...] = ()
    #: Other sport or training they do ("Runs twice a week"): counted in the weekly
    #: activity the cardio rule asks for (cardio.weekly_minutes.v1).
    own_activity: tuple[str, ...] = ()
    #: They train seated (the "Trains seated" note, from setup or chat): only exercises
    #: done from a chair (population.trains_seated.v1).
    seated: bool = False

    def __bool__(self) -> bool:
        return bool(self.priority or self.lighter_days or self.focus or self.own_activity
                    or self.seated)


def _norm(name: str) -> str:
    return "".join(ch if ch.isalnum() else "_" for ch in name.lower()).strip("_").replace("__", "_")


def from_notes(notes: list[CoachNote]) -> PlanBrief:
    """The brief for a build, from the athlete's coach notes (newest wins on a weekday)."""
    priority: list[str] = []
    lighter: set[int] = set()
    focus: list[str] = []
    own: list[str] = []
    seated = False
    for n in notes:
        if n.kind == "condition" and n.text == SEATED_NOTE:
            seated = True
            continue
        if n.kind == "other_activity" and n.text and n.text not in own:
            own.append(n.text)
            continue
        if n.kind == "priority" and n.exercise:
            name = _norm(n.exercise)
            if len(name) > 2 and name not in priority:
                priority.append(name)
        elif n.kind in ("schedule_note", "life_context") and n.weekday in _WEEKDAY:
            day = _WEEKDAY[n.weekday]
            if n.effort == "lighter":
                lighter.add(day)  # life context too: "by Friday I'm dead from work"
            elif n.kind == "schedule_note":
                lighter.discard(day)  # "Fridays are fine now" / "push me on Fridays"
        elif (
            n.kind == "goal_detail"
            and n.focus
            and (n.focus in FOCUS_PICKS or n.focus == "cardio")
            and n.focus not in focus
        ):
            # Liking HIIT and preferring steady cardio undo each other: the newest wins.
            other = _OPPOSITE.get(n.focus)
            if other in focus:
                focus.remove(other)
            focus.append(n.focus)
    # The cardio preference (HIIT or steady) never takes the place of a focus area.
    prefs = [f for f in focus if f in _OPPOSITE]
    focus = [f for f in focus if f not in _OPPOSITE][:2] + prefs
    return PlanBrief(tuple(priority[:3]), frozenset(lighter), tuple(focus), tuple(own[-3:]), seated)


def _add(seen: list[str], value: object) -> None:
    if value and str(value) not in seen:
        seen.append(str(value))


def ready_lines(plan) -> list[str]:
    """What the brief did to this plan, for the ready message, read back from the plan's
    own decision trace (so a priority an injury ruled out is never claimed)."""
    lifts: list[str] = []
    days: list[str] = []
    focus: list[str] = []
    for s in plan.all_sessions():
        for w in s.why:
            if w.rule == "volume.lighter_day.v1":
                _add(days, w.facts.get("weekday"))
        for p in s.prescriptions:
            for w in p.why:
                if w.rule == "selection.priority_lift.v1":
                    _add(lifts, w.facts.get("lift"))
                elif w.rule == "selection.focus_area.v1":
                    _add(focus, w.facts.get("exercise"))
    lines = [f"**{n}** comes first in its workouts" for n in lifts]
    lines += [f"**{d}s** are lighter, one set fewer per lift" for d in days]
    if focus:
        lines.append(f"{' and '.join(focus)} at the end of each workout")
    return lines
