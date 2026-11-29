"""Where the athlete is starting from: how active they are day to day, their height and
body weight, and their life stage (DESIGN.md §5, §7).

All optional. Each value has one validator here, so every path that fills it (an
onboarding tap or typed answer, the Profile screens, the chat reader) accepts and rejects
the same things. A value that fails is dropped, never clamped into something the athlete
didn't say.
"""

from __future__ import annotations

import re
from enum import Enum


class ActivityLevel(str, Enum):
    """How much the athlete moves in a normal week, outside any lifting."""

    inactive = "inactive"  # mostly sitting; stairs leave them out of breath
    light = "light"        # some walking or light activity most weeks
    active = "active"      # active most days (sport, runs, a physical job)


class LifeStage(str, Enum):
    """A life stage the plan should be built around. Pregnancy is not one: the coach sends
    a pregnant athlete to their midwife or doctor first (app/coach/red_flags.py)."""

    after_birth = "after_birth"  # back to training after having a baby


#: Plausible adult ranges (outside them the number is a typo or a joke, not a body).
BODY_MASS_KG = (30.0, 300.0)
HEIGHT_CM = (120.0, 230.0)

_LB_PER_KG = 2.20462
_CM_PER_IN = 2.54


def valid_body_mass_kg(value: object) -> float | None:
    """Body weight in kg rounded to 0.1, or None when it isn't a plausible adult weight."""
    v = _number(value)
    if v is None or not BODY_MASS_KG[0] <= v <= BODY_MASS_KG[1]:
        return None
    return round(v, 1)


def valid_height_cm(value: object) -> float | None:
    """Height in cm rounded to 1, or None when it isn't a plausible adult height."""
    v = _number(value)
    if v is None or not HEIGHT_CM[0] <= v <= HEIGHT_CM[1]:
        return None
    return float(round(v))


#: Words for each level beyond its own name: the tap labels ("Mostly sitting") and how
#: people and models put it ("sedentary", "moderately active"). Checked in this order, so
#: "not very active" is inactive before "active" can match.
_ACTIVITY_WORDS: tuple[tuple[str, ActivityLevel], ...] = (
    ((r"\b(inactive|sedentary|mostly sitting|sit(ting)? (most|all)|desk|"
     r"not (very |really |that )?active|barely|hardly)"), ActivityLevel.inactive),
    ((r"\b(light(ly)?|some walking|walk(s|ing)? (a bit|some)|moderate(ly)?|somewhat|"
     r"a bit|fairly|average|on and off)"), ActivityLevel.light),
    ((r"\b(active|very active|on my feet|physical job|manual|most days|every day|daily|"
     r"athletic|sporty)"), ActivityLevel.active),
)


def valid_activity_level(value: object) -> ActivityLevel | None:
    """One of the three levels, from its own name, its tap label or plain words for it
    ("sedentary", "moderately active"); None when it says none of them."""
    v = str(getattr(value, "value", value) or "").strip().lower().replace("_", " ")
    if (exact := ActivityLevel._value2member_map_.get(v)) is not None:
        return exact  # type: ignore[return-value]
    return next((level for pattern, level in _ACTIVITY_WORDS if re.search(pattern, v)), None)


def valid_life_stage(value: object) -> LifeStage | None:
    v = str(getattr(value, "value", value) or "").strip().lower().replace(" ", "_")
    return LifeStage._value2member_map_.get(v)  # type: ignore[return-value]


def bmi(weight_kg: float | None, height_cm: float | None) -> float | None:
    if not weight_kg or not height_cm:
        return None
    return round(weight_kg / (height_cm / 100) ** 2, 1)


# ------------------------------------------------------------------ typed measurements
_KG = re.compile(r"(\d{2,3}(?:[.,]\d)?)\s*(?:kg|kgs|kilos?|kilograms?)\b", re.IGNORECASE)
_LB = re.compile(r"(\d{2,3}(?:[.,]\d)?)\s*(?:lbs?|pounds?)\b", re.IGNORECASE)
_STONE = re.compile(r"(\d{1,2})\s*(?:st|stone)\b(?:\s*(\d{1,2})\s*(?:lbs?|pounds?)?)?", re.IGNORECASE)
_CM = re.compile(r"(\d{3}(?:[.,]\d)?)\s*(?:cm|centimet(?:er|re)s?)\b", re.IGNORECASE)
_M = re.compile(r"\b([12])\s*(?:[.,]\s*(\d{1,2})\s*m\b|m\s*(\d{2})\b)", re.IGNORECASE)
_FT = re.compile(r"\b([4-7])\s*(?:'|ft|foot|feet)\s*(?:(\d{1,2})\s*(?:\"|''|in(?:ch(?:es)?)?)?)?",
                 re.IGNORECASE)


def parse_measurements(text: str) -> tuple[float | None, float | None]:
    """(body weight kg, height cm) from a typed answer such as "170 cm, 80 kg",
    "1m70 and 80kg", "5'10 210 lbs" or "13 stone 4". Units are required, so a bare
    number is never guessed at; each value goes through its validator."""
    weight = height = None
    if m := _KG.search(text):
        weight = valid_body_mass_kg(m.group(1).replace(",", "."))
    elif m := _LB.search(text):
        weight = valid_body_mass_kg(float(m.group(1).replace(",", ".")) / _LB_PER_KG)
    elif m := _STONE.search(text):
        weight = valid_body_mass_kg(
            (int(m.group(1)) * 14 + int(m.group(2) or 0)) / _LB_PER_KG)
    if m := _CM.search(text):
        height = valid_height_cm(m.group(1).replace(",", "."))
    elif m := _M.search(text):
        cm = m.group(2) or m.group(3)
        height = valid_height_cm(int(m.group(1)) * 100 + int(cm.ljust(2, "0")))
    elif m := _FT.search(text):
        height = valid_height_cm((int(m.group(1)) * 12 + int(m.group(2) or 0)) * _CM_PER_IN)
    return weight, height


def _number(value: object) -> float | None:
    if isinstance(value, bool) or value is None:
        return None
    if isinstance(value, int | float):
        return float(value)
    if isinstance(value, str):
        try:
            return float(value.strip().replace(",", "."))
        except ValueError:
            return None
    return None
