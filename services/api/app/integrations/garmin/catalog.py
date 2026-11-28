"""Garmin exercise enum catalog, extracted from the bundled FIT SDK profile.

Garmin models exercises as a two-level enum:
  exercise_category (~53 categories: bench_press, squat, deadlift, ...)
    └── <category>_exercise_name (per-category sub-enum, e.g. squat_exercise_name)

The FIT SDK ships these enums; we expose lookups + a compact text dump
suitable for inclusion in an LLM prompt.
"""
from functools import lru_cache


@lru_cache(maxsize=1)
def _profile():
    """The FIT SDK profile, imported lazily — needs the `garmin` extra installed."""
    from garmin_fit_sdk import Profile

    return Profile


@lru_cache(maxsize=1)
def _category_name_to_id() -> dict[str, int]:
    return {v: int(k) for k, v in _profile()["types"]["exercise_category"].items()}


@lru_cache(maxsize=1)
def _exercises_by_category() -> dict[str, dict[str, int]]:
    out: dict[str, dict[str, int]] = {}
    for cat_name in _category_name_to_id():
        sub = _profile()["types"].get(f"{cat_name}_exercise_name", {})
        out[cat_name] = {v: int(k) for k, v in sub.items()}
    return out


def categories() -> list[str]:
    return sorted(_category_name_to_id())


def exercises_in(category: str) -> list[str]:
    return sorted(_exercises_by_category().get(category, {}))


def category_id(name: str) -> int:
    try:
        return _category_name_to_id()[name]
    except KeyError as e:
        raise KeyError(f"Unknown Garmin exercise_category: {name!r}") from e


def exercise_name_id(category: str, exercise_name: str) -> int:
    sub = _exercises_by_category().get(category)
    if sub is None:
        raise KeyError(f"Unknown Garmin exercise_category: {category!r}")
    if exercise_name not in sub:
        raise KeyError(
            f"Unknown exercise_name {exercise_name!r} in category {category!r}"
        )
    return sub[exercise_name]


def catalog_text() -> str:
    """Compact `category: name1, name2, ...` dump for LLM prompts."""
    lines = []
    for cat in categories():
        names = exercises_in(cat)
        if names:
            lines.append(f"{cat}: {', '.join(names)}")
        else:
            lines.append(f"{cat}: (no sub-types; use category alone)")
    return "\n".join(lines)
