"""What the athlete said, as the model read it: one item per statement about themselves.

Product decision (2026-11-28): "someone saying something and it being ignored is very bad and hurts the
whole vision of the app." The model reads what a message means (the conversation
analyzer's call, which already runs on every message, returns these items: no extra call);
code routes each item and keeps it safe. Plan doc "Coach that acts on everything athletes
say".

Rules, whatever the model returns:

- **The quote must be the athlete's own words.** An item counts only when its `quote` is in
  the message they typed, so text the model invents, or wording from a coach reply, can't
  plant a fact. Pasted text is still the athlete's message: never-list
  items need an exercise or equipment name too, and pain only ever makes the plan more
  careful.
- **Pain, soreness and denials come from here**, not from keyword lists, whenever the model
  read the message. `safety.screen_message` is the backup for a turn where it didn't.
  Health red flags come from the same reading (`health_concern`, app/coach/red_flags.py).
- **Body regions are the app's own** (`safety.body_regions`): the model's wording is mapped
  ("Achilles" is the ankle, "rotator cuff" the shoulder); free text is never stored.
"""

from __future__ import annotations

import re
from typing import Any, Literal

from pydantic import Field, field_validator

from app.coach import safety
from app.models.common import Base

HeardKind = Literal[
    "fact",            # something about them the profile can hold (age, kit, days, level)
    "goal_detail",     # what the goal means to them ("fix my posture", "keep up with my kids")
    "priority",        # what matters most ("the deadlift matters most")
    "schedule_note",   # how a day or time works for them ("Fridays I'm always wiped")
    "event",           # something dated ahead ("ski season starts in February")
    "like",            # an exercise or kind of training they enjoy
    "dislike",         # one they'd rather not do ("not a fan of burpees")
    "never",           # one they don't want again ("I can't stand lunges", "no barbells")
    "can_do",          # what they can do now ("I can do 10 push-ups")
    "pain",            # something hurts or feels off now
    "injury",          # a lasting injury or condition
    "soreness",        # ordinary post-training soreness or stiffness
    "all_clear",       # they say nothing hurts / no injuries / it's fine now
    "life_context",    # life around training (new job, baby, travel, stress)
    "other_activity",  # a sport or training they do besides the plan ("I run twice a week")
    "change_request",  # a change to the plan or a workout
    "question",        # a question for the coach
    "other",
]
_KINDS = set(HeardKind.__args__)  # type: ignore[attr-defined]

PlanRequest = Literal["none", "change_plan", "new_plan"]

#: The model's body words that aren't the app's region names.
_REGION_ALIASES: tuple[tuple[str, str], ...] = (
    ("achilles", "ankle"), ("heel", "ankle"), ("foot", "ankle"), ("feet", "ankle"),
    ("toe", "ankle"), ("plantar", "ankle"), ("shin", "calf"), ("calves", "calf"),
    ("rotator cuff", "shoulder"), ("delt", "shoulder"), ("collarbone", "shoulder"),
    ("pec", "chest"), ("sternum", "chest"), ("breastbone", "chest"), ("sciatica", "lower back"), ("lumbar", "lower back"),
    ("si joint", "lower back"), ("tailbone", "lower back"), ("spine", "back"),
    ("lat", "back"), ("rib", "back"), ("trap", "neck"), ("patella", "knee"),
    ("meniscus", "knee"), ("acl", "knee"), ("mcl", "knee"), ("it band", "knee"),
    ("groin", "hip"), ("adductor", "hip"), ("hip flexor", "hip"), ("butt", "glute"),
    ("thumb", "wrist"), ("finger", "wrist"), ("hand", "wrist"), ("forearm", "wrist"),
    ("tennis elbow", "elbow"), ("golfer", "elbow"), ("thigh", "quad"),
    ("hammy", "hamstring"), ("hammies", "hamstring"), ("biceps", "bicep"),
    ("triceps", "tricep"),
)


class Heard(Base):
    """One statement the athlete made about themselves, as the model read it."""

    kind: HeardKind = "other"
    #: Their own words, copied from the message (checked against it in code).
    quote: str = ""
    region: str | None = None  # body part, in their words or plain English
    side: Literal["left", "right", "both"] | None = None
    severity: Literal["mild", "moderate", "severe"] | None = None
    exercise: str | None = None
    #: can_do: how many they can do in a row (0: they can't do one yet).
    reps: int | None = Field(default=None, ge=0, le=500)
    equipment: str | None = None
    weekday: str | None = None
    when: str | None = None  # a date or time ahead, as said ("February", "in 3 weeks")
    note: str | None = None  # a few plain words on what it means, when the quote isn't enough
    #: A schedule note's direction: the day should be lighter ("Fridays I'm wiped") or can
    #: be harder ("Mondays I'm fresh").
    effort: Literal["lighter", "harder"] | None = None
    #: What a goal detail asks the plan to train: one of the app's focus areas.
    focus: (
        Literal[
            "posture",
            "mobility",
            "stretching_days",
            "core",
            "balance",
            "cardio",
            "hiit",
            "steady_cardio",
        ]
        | None
    ) = None

    @field_validator("kind", mode="before")
    @classmethod
    def _kind(cls, v: Any) -> Any:
        v = str(v or "other").strip().lower().replace(" ", "_").replace("-", "_")
        return v if v in _KINDS else "other"

    @field_validator("side", "severity", "effort", "focus", mode="before")
    @classmethod
    def _enum_or_none(cls, v: Any, info) -> Any:
        if v is None:
            return None
        v = str(v).strip().lower()
        allowed = {
            "side": ("left", "right", "both"),
            "severity": ("mild", "moderate", "severe"),
            "effort": ("lighter", "harder"),
            "focus": (
                "posture",
                "mobility",
                "stretching_days",
                "core",
                "balance",
                "cardio",
                "hiit",
                "steady_cardio",
            ),
        }[info.field_name]
        if info.field_name == "effort":
            # Near words the model uses for the same thing ("light", "easier", "less").
            v = {"light": "lighter", "easier": "lighter", "easy": "lighter",
                 "less": "lighter", "low": "lighter", "lower": "lighter", "reduced": "lighter",
                 "hard": "harder", "heavier": "harder", "more": "harder",
                 "higher": "harder"}.get(v, v)
        return v if v in allowed else None

    @field_validator("quote", mode="before")
    @classmethod
    def _quote(cls, v: Any) -> Any:
        return " ".join(str(v or "").split())[:200]

    @field_validator("region", "exercise", "equipment", "weekday", "when", "note",
                     mode="before")
    @classmethod
    def _text(cls, v: Any) -> Any:
        if v is None:
            return None
        return " ".join(str(v).split())[:200] or None


class HeardReading(Base):
    """The model's reading of one message (filled by the conversation analyzer)."""

    heard: list[Heard] = Field(default_factory=list)
    plan_request: PlanRequest = "none"
    #: False when the model's output was unusable: callers fall back to the keyword backup.
    read_ok: bool = False

    @field_validator("heard", mode="before")
    @classmethod
    def _items(cls, v: Any) -> Any:
        if v is None:
            return []
        if isinstance(v, dict):
            v = [v]
        return [x for x in v if isinstance(x, dict)] if isinstance(v, list) else []

    @field_validator("plan_request", mode="before")
    @classmethod
    def _request(cls, v: Any) -> Any:
        v = str(v or "none").strip().lower().replace(" ", "_")
        return v if v in ("none", "change_plan", "new_plan") else "none"


def _norm(text: str) -> str:
    """Lower case, accents dropped, punctuation as spaces: a quote the model wrote with
    the accents the athlete left out ("déménagement" for "demenagement") is still theirs
    (live eval 2026-12-03: a French lower-back pain was dropped on that alone)."""
    return " ".join(re.sub(r"[^\w]+", " ", safety.fold(text)).split())


def quoted(items: list[Heard], message: str) -> list[Heard]:
    """Only the items whose quote is in what the athlete typed."""
    said = f" {_norm(message)} "
    return [h for h in items if (q := _norm(h.quote or "")) and f" {q} " in said]


def regions(item: Heard) -> tuple[str, ...]:
    """The app's body regions for an item (its region, else its quote), aliases mapped."""
    for text in (item.region, item.quote):
        if not text:
            continue
        t = f" {text.lower()} "
        for alias, region in _REGION_ALIASES:
            t = re.sub(rf"\b{re.escape(alias)}s?\b", region, t)
        found = safety.body_regions(t)
        if found:
            return found
    return ()


_FLAG_KIND = {"injury": "injury", "pain": "pain", "soreness": "soreness"}


def body_flags(items: list[Heard]) -> list[safety.Flag]:
    """The turn's pain / injury / soreness flags from the reading. "All clear" items flag
    nothing; an injury outranks pain, which outranks soreness (one flag per kind, the
    regions merged), the same shape `safety.screen_message` returns."""
    by_kind: dict[str, list[str]] = {}
    for h in items:
        kind = _FLAG_KIND.get(h.kind)
        if kind is None:
            continue
        parts = by_kind.setdefault(kind, [])
        parts += [r for r in regions(h) if r not in parts]
    flags: list[safety.Flag] = []
    for kind in ("injury", "pain", "soreness"):
        if kind not in by_kind:
            continue
        parts = tuple(by_kind[kind])
        if kind == "soreness" and not parts:
            continue  # "a bit sore" with no region protects nothing (as the keyword check)
        flags.append(safety.flag_for(kind, parts))
    if any(f.kind in ("injury", "pain") for f in flags):
        # Pain wins over soreness in the same message: the region is protected as pain.
        sore = next((f for f in flags if f.kind == "soreness"), None)
        if sore is not None:
            flags.remove(sore)
            lead = flags[0]
            flags[0] = safety.flag_for(
                lead.kind, tuple(dict.fromkeys([*lead.body_parts, *sore.body_parts])))
    return flags


def denies_pain(items: list[Heard]) -> bool:
    """They said nothing hurts, and reported nothing that does."""
    return any(h.kind == "all_clear" for h in items) and not any(
        h.kind in _FLAG_KIND for h in items)


def never_asks(items: list[Heard]) -> tuple[list[str], list[str]]:
    """(equipment kinds, exercise phrases) the athlete doesn't want again, in any wording:
    the never-lists. Each needs a named exercise or equipment; "I hate leg day" sets
    nothing."""
    from app.models.profile import equipment_kinds

    kinds: list[str] = []
    exercises: list[str] = []
    for h in items:
        if h.kind != "never":
            continue
        if h.equipment:
            for k in equipment_kinds(h.equipment):
                if k not in kinds:
                    kinds.append(k)
        if h.exercise:
            phrase = _norm(h.exercise)
            phrase = re.sub(r"^(the|a|an|any|all|my)\s+", "", phrase)
            if 2 < len(phrase) <= 40 and phrase not in exercises:
                exercises.append(phrase)
    return kinds, exercises


def dislikes(items: list[Heard]) -> list[str]:
    """Exercises the athlete would rather not do (softer than never): avoided in picks."""
    return [h.exercise for h in items if h.kind == "dislike" and h.exercise]
