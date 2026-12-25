"""Progress in everyday life: up to two things they want to feel (stairs, sleep, energy...),
rated by them now and again near the end of each plan, behind the switch `everyday`.

What training brings isn't only weight on the bar, and people who feel what they hoped for
are the ones who keep going (138 adults over a year, a link rather than proof:
https://pmc.ncbi.nlm.nih.gov/articles/PMC4701923/). Rating a few things the
person picked themselves is how the Patient-Specific Functional Scale does it, which picks
up change well (review: https://pubmed.ncbi.nlm.nih.gov/35128944/); the words, the 1-5
scale and the timing here are ours.

- **Asked first** the day after their first workout or later: the start to compare with.
- **Asked again** when a plan's last week starts, `AGAIN_DAYS` or more since the last
  answer; else after `LATEST_DAYS` (a plan that was cut short).
- **Shown** at the top of Progress, better or not: their own answers, never a score of ours.
- **Used**: the coach and the programme writer read them (`note`).
"""

from __future__ import annotations

from datetime import date
from typing import TYPE_CHECKING, Literal

from app import features
from app.models import SessionStatus, UserModel
from app.models.user import EVERYDAY_AREAS, EverydayArea, EverydayRating

if TYPE_CHECKING:
    from app.data.repository import Repository

FEATURE = "everyday"
MAX_AREAS = 2
AGAIN_DAYS = 14
LATEST_DAYS = 56

#: What each area is, for the coach and the programme writer.
_WORDS = {
    "stairs": "climbing stairs", "carrying": "carrying heavy things",
    "floor": "getting up from the floor", "energy": "energy during the day",
    "sleep": "sleep", "back": "how their back feels", "mood": "mood",
    "keeping_up": "keeping up with kids or friends",
}
_SCORES = {1: "bad", 2: "not great", 3: "OK", 4: "good", 5: "great"}


def on(repo: Repository, user_id: str) -> bool:
    return features.is_on(FEATURE, user_id, repo)


def rate(repo: Repository, user_id: str, scores: dict[str, int], today: date) -> UserModel:
    """Keep today's ratings. `scores` are the areas they follow from now on: one left out is
    no longer followed, a second rating the same day replaces the first."""
    if not scores or len(scores) > MAX_AREAS or set(scores) - set(EVERYDAY_AREAS):
        raise ValueError("one or two known areas")

    user = repo.get_user_model(user_id) or UserModel(user_id=user_id)
    kept = {a.area: a for a in user.everyday}
    user.everyday = [kept.get(area) or EverydayArea(area=area) for area in scores]
    for a in user.everyday:
        a.ratings = [r for r in a.ratings if r.day != today]
        a.ratings.append(EverydayRating(day=today, score=scores[a.area]))
    return repo.save_user_model(user)


def ask(repo: Repository, user: UserModel, today: date) -> Literal["pick", "again"] | None:
    """What to ask on Today, if anything."""
    plans = repo.list_plans(user.user_id)
    if not plans:
        return None
    if not user.everyday:
        done = any(s.status == SessionStatus.done and s.date < today
                   for p in plans for s in p.all_sessions())
        return "pick" if done else None
    since = (today - max(r.day for a in user.everyday for r in a.ratings)).days
    if since < AGAIN_DAYS:
        return None
    from app.coach import check_ins

    week = check_ins.last_week(plans[-1])
    return "again" if since >= LATEST_DAYS or (week is not None and today >= week[0]) else None


def note(user: UserModel) -> str:
    """For the coach's context and the programme writer: what they want to feel, and how
    they rate it."""
    if not user.everyday:
        return ""
    rows = [f"- {_WORDS[a.area]}: " + ", then ".join(
        f"{_SCORES[r.score]} ({r.day.isoformat()})" for r in a.ratings[-4:]) for a in user.everyday]
    return ("What they want training to change in their daily life, as they rated it themselves "
            "(training is one of many causes: never promise it, never claim it as proven):\n"
            + "\n".join(rows))
