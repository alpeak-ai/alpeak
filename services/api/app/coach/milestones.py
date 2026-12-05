"""One true line at the end of a workout, on the days people usually give up.

Most people who start training stop in the first months, and the drop is steepest early.
On the first workout after each of these days since their first one, the summary says
where they stand against that, in one line, with real numbers:

- 14 days: the first month is when most people quit a new exercise plan. In STRRIDE
  (Collins KA et al. 2022, Translational Journal of the ACSM 7(3):e000199, 947 adults in
  supervised exercise trials), about two thirds of those who dropped out did so before the
  end of the first month of training.
- 28 days, 91 days, 182 days, 365 days: Rand M, Goyder E, Norman P, Womack R (2020) "Why do
  new members stop attending health and fitness venues?", Psychology of Sport and Exercise
  51:101771, doi:10.1016/j.psychsport.2020.101771. 1,726 new members on 12-month contracts;
  share still going at least once a month: 79% in month 2, 70% in month 3, 50% in month 6,
  22% in month 12.
- 66 days: Lally P, van Jaarsveld CHM, Potts HWW, Wardle J (2010) "How are habits formed",
  European Journal of Social Psychology 40(6):998-1009, doi:10.1002/ejsp.674. Median 66 days
  (range 18-254) for a new daily routine to become automatic.

Only for someone who is still training (a workout in the last `RECENT_DAYS` days before
this one): a person coming back after months gets no "you kept going" line. Stateless: the
line belongs to the first workout on or after the day, so a reload shows the same thing.
"""

from __future__ import annotations

from collections.abc import Iterable
from datetime import date

from app import i18n
from app.data.repository import Repository
from app.models import SessionStatus

#: A workout this recent before today's means they're still at it.
RECENT_DAYS = 21

_LINES: list[tuple[int, str]] = [
    (14, i18n.N_("Two weeks in. The first month is when most people give up on a new plan, "
                 "and you're halfway through it.")),
    (28, i18n.N_("Four weeks in. About 1 in 5 people who join a gym don't go once in their "
                 "second month. You're starting yours with a workout.")),
    (66, i18n.N_("66 days since your first workout. In a study of new habits, that's how long "
                 "it typically took for a routine to start feeling automatic.")),
    (91, i18n.N_("Three months in. By now, 3 in 10 people who joined a gym have stopped "
                 "going. You're still at it.")),
    (182, i18n.N_("Six months. Half of the people who join a gym have stopped going by now. "
                  "You're in the half that kept at it.")),
    (365, i18n.N_("A year. Only about 1 in 5 people who join a gym are still going after "
                  "twelve months. You're one of them.")),
]


def milestone(workout_days: Iterable[date], today: date) -> str | None:
    """The line for a workout done `today`, given the days of every earlier workout, or
    None. In the current language."""
    before = sorted({d for d in workout_days if d < today})
    if not before or (today - before[-1]).days > RECENT_DAYS:
        return None
    first, last = before[0], before[-1]
    for days, line in reversed(_LINES):
        if (today - first).days >= days > (last - first).days:
            return i18n._(line)
    return None


def workout_days(repo: Repository, user_id: str) -> list[date]:
    """The days of every workout done in the athlete's plans."""
    return [s.date for p in repo.list_plans(user_id) for s in p.all_sessions()
            if s.status == SessionStatus.done]


def milestone_for(repo: Repository, user_id: str, today: date) -> str | None:
    return milestone(workout_days(repo, user_id), today)
