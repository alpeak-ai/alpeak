"""The daily mobility routine of one person (app/coach/daily_routine.py): what they want to
do more easily, what to plan around, and the days they did it. Where they are on each thing
is worked out from the days, never stored, so a day done twice or changed counts once."""

from __future__ import annotations

from datetime import date
from enum import Enum

from pydantic import Field

from .common import Base


class Feel(str, Enum):
    good = "good"
    stiff = "stiff"
    sore = "sore"  # more than usual, where they named a sore area


class Ease(str, Enum):
    """How something they picked is, in their words."""

    hard = "hard"
    bit = "bit"  # a bit hard
    fine = "fine"  # fine, they want to keep it


class Effort(str, Enum):
    easy = "easy"
    ok = "ok"
    hard = "hard"


class Limit(str, Enum):
    no_floor = "no_floor"  # can't get down on the floor
    seated = "seated"  # does the routine sitting
    bones = "bones"  # osteoporosis or weak bones
    bendy = "bendy"  # joints bend further than most people's
    balance = "balance"  # loses their balance easily


class RoutinePick(Base):
    id: str
    since: date
    start: Ease


class RoutineCheck(Base):
    """The same question again, every four weeks."""

    day: date
    answers: dict[str, Ease] = Field(default_factory=dict)


class RoutineDay(Base):
    day: date
    feel: Feel | None = None
    area: str | None = None  # where it's sore
    done: list[str] = Field(default_factory=list)  # exercise ids
    practised: list[str] = Field(default_factory=list)  # their picks, among those
    finished: bool = False
    minutes: int = 0
    short: bool = False
    effort: Effort | None = None  # how practising felt
    #: Easier (-1) or harder (+1) asked for on an exercise.
    changed: dict[str, int] = Field(default_factory=dict)
    #: The plan version a sore answer left after making today's workout lighter, so a
    #: corrected answer puts it back.
    eased_version: int | None = None


class Routine(Base):
    user_id: str
    started: date
    minutes: int = 8
    picks: list[RoutinePick] = Field(default_factory=list)
    sore: list[str] = Field(default_factory=list)  # areas sore most days
    limits: list[Limit] = Field(default_factory=list)
    hidden: list[str] = Field(default_factory=list)  # exercises they don't want
    checks: list[RoutineCheck] = Field(default_factory=list)
    days: list[RoutineDay] = Field(default_factory=list)  # oldest first
    #: Turned off: nothing on Today, their days kept for when they come back.
    stopped: bool = False

    def on(self, day: date) -> RoutineDay | None:
        return next((d for d in self.days if d.day == day), None)

    def day(self, day: date) -> RoutineDay:
        """That day's entry, made when it's the first."""
        found = self.on(day)
        if found is None:
            found = RoutineDay(day=day)
            self.days = sorted([*self.days, found], key=lambda d: d.day)
            found = next(d for d in self.days if d.day == day)
        return found
