"""How the coach explains a plan's shape against the athlete's goal (DESIGN.md §9-10).

The planner picks the dose from the goal band (rest.goal_band); this module picks the
*reasons* the athlete reads, from the goal focus (rest.goal_focus). A fat-loss athlete gets
the conditioning dose, but must never be told the plan is "ideal for growth and strength"
(2026-11-27 bug): for them, lifting is what keeps their muscle while the deficit takes the
fat off.
"""

from __future__ import annotations

from app import i18n, rulebook
from app.coach import rest

_SPLIT_FROM = int(rulebook.get().rule("split.upper_lower.v1")["from_days"])

#: Why ~2 sessions per muscle per week suits this goal (the frequency both shapes give).
_TWICE_A_WEEK: dict[str, str] = {
    rest.STRENGTH: i18n.N_("you practise every main exercise about twice a week, plenty to keep "
                   "getting stronger on limited time"),
    rest.HYPERTROPHY: i18n.N_("each muscle gets trained about twice a week, the sweet spot for "
                      "building muscle on limited time"),
    rest.FAT_LOSS: i18n.N_("every muscle gets worked about twice a week, so what comes off is fat, "
                   "not muscle"),
    rest.CONDITIONING: i18n.N_("every muscle gets trained about twice a week, which builds "
                       "all-round fitness without eating your whole week"),
    rest.HEALTH: i18n.N_("every muscle gets worked about twice a week, enough to keep everyday "
                 "things easy without wearing you out"),
    rest.AFTER_BIRTH: i18n.N_("every muscle gets worked about twice a week at a comfortable effort, "
                      "so you rebuild steadily around life with a baby"),
}


def is_split(days: int | None) -> bool:
    """Whether the planner builds an upper/lower week for this many days (split.upper_lower.v1)."""
    return (days or 3) >= _SPLIT_FROM


def shape(days: int | None) -> str:
    return "upper/lower" if is_split(days) else "full-body"


def frequency_reason(goal: str | None, days: int | None) -> str:
    """One clause on why this week's shape fits the goal."""
    focus = rest.goal_focus(goal)
    lead = (
        i18n._("an upper/lower split means") if is_split(days)
        else i18n._("with {days} days a week, full-body workouts mean", days=days or 3)
    )
    return f"{lead} {i18n._(_TWICE_A_WEEK[focus])}"


def twice_a_week(goal: str | None) -> str:
    """Why working each muscle about twice a week suits the goal (one clause)."""
    return i18n._(_TWICE_A_WEEK[rest.goal_focus(goal)])


def goal_reason(goal: str | None) -> str:
    """What the plan is built for, in the athlete's terms (goal.bands.v1)."""
    rule = rulebook.get().rule("goal.bands.v1")
    english = rule.text(rest.goal_focus(goal))
    # In the reader's language: the rule's own text has no facts to fill in.
    return i18n.pgettext("rulebook", english)
