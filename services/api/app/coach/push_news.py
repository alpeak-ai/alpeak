"""The words of the coach's phone notifications (app/push.py), in the reader's language.

Each one is a single short sentence a lock screen shows whole: what changed, or the one
question. The full message stays in the coach chat; a tap opens it.
"""

from __future__ import annotations

from datetime import date, timedelta
from typing import TYPE_CHECKING

from app import i18n

if TYPE_CHECKING:
    from app.models import Plan


def moved(from_day: date, to_day: date, today: date) -> str:
    """A missed workout the coach moved (app/coach/missed_week.py)."""
    day = i18n.day_name(from_day)
    if to_day == today:
        return i18n._("{day}'s workout is now today.", day=day)
    if to_day == today + timedelta(days=1):
        return i18n._("{day}'s workout is now tomorrow.", day=day)
    return i18n._("{day}'s workout is now on {new_day}.", day=day, new_day=i18n.day_name(to_day))


def check_in(kind: str) -> str | None:
    """A check-in question (app/coach/check_ins.py), or None for one that stays in the app: a
    plan's checkpoints, and two workouts missed in a row, since someone who stopped coming
    doesn't open the chat. The others (recovery, a lift that stalls...) read as a nag on a
    lock screen, or show health details."""
    if kind == "first_week":
        return i18n._("First week done. How did it feel?")
    if kind == "missed":
        return i18n._("Are your training days still working for you?")
    if kind == "end_of_plan":
        return i18n._("Last week of this plan, a lighter one. How has it been so far?")
    return None


def next_plan(plan: Plan, from_feedback: bool) -> str:
    """The next plan, built when the last one ended (app/coach/next_plan.py)."""
    weeks = len(plan.blocks[0].weeks) if plan.blocks else 0
    if from_feedback:
        return i18n.ngettext("Your next plan is ready: {n} week, built from your feedback.",
                             "Your next plan is ready: {n} weeks, built from your feedback.",
                             weeks)
    return i18n.ngettext("Your next plan is ready: {n} week.",
                         "Your next plan is ready: {n} weeks.", weeks)
