"""The daily routine of one person (app/coach/daily_routine.py): where they feel it, which
moves feel good, and the days they did it. What comes next is worked out from the days, never
stored, so a day done twice or changed counts once."""

from __future__ import annotations

from datetime import date
from enum import Enum

from pydantic import Field

from .common import Base


class After(str, Enum):
    """How it feels when they're done."""

    looser = "looser"
    same = "same"
    worse = "worse"


class Limit(str, Enum):
    no_floor = "no_floor"  # nothing down on the floor
    seated = "seated"  # does the routine sitting
    bones = "bones"  # osteoporosis or weak bones
    bendy = "bendy"  # joints bend further than most people's
    balance = "balance"  # loses their balance easily


class RoutinePick(Base):
    """An everyday movement it works towards for one of their areas (never shown as a goal)."""

    id: str
    since: date


class RoutineDay(Base):
    day: date
    areas: list[str] = Field(default_factory=list)  # where they feel it; none: all over
    worse: bool = False  # more than usual that day
    done: list[str] = Field(default_factory=list)  # exercise ids
    practised: list[str] = Field(default_factory=list)  # the picks among those
    finished: bool = False
    minutes: int = 0
    after: After | None = None
    #: Easier (-1) or harder (+1) asked for on an exercise.
    changed: dict[str, int] = Field(default_factory=dict)
    #: The plan version a "worse than usual" left after making today's workout lighter, so a
    #: corrected answer puts it back.
    eased_version: int | None = None


class Routine(Base):
    user_id: str
    started: date
    minutes: int = 5
    areas: list[str] = Field(default_factory=list)  # where they felt it last
    picks: list[RoutinePick] = Field(default_factory=list)
    limits: list[Limit] = Field(default_factory=lambda: [Limit.no_floor])
    liked: list[str] = Field(default_factory=list)  # exercises that feel good
    hidden: list[str] = Field(default_factory=list)  # exercises they don't want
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
