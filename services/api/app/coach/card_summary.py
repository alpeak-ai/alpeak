"""The few lines a change card leads with when it touches several workouts.

Live feedback 2026-11-30: "more emphasis on upper body" added a set to four exercises in
each of 12 workouts, and the card listed all 12 days with four "3×6-12 → 4×6-12" rows
each, then a time line per day. Nobody reads that on a phone. The card now opens on what
changes, where, and what it costs in time; each workout's rows stay one tap away.

Built from what the card already carries (`session_edit.card_op` rows and the
`session_length` estimates), so it always says the same thing as the rows under it.
"""

from __future__ import annotations

from app import i18n

#: A card for one workout lists its rows directly: they are short enough.
MIN_DAYS = 2


def _days_with_rows(ops: list[dict]) -> list[dict]:
    return [op["card"] for op in ops if (op.get("card") or {}).get("rows")]


def _what(cards: list[dict]) -> tuple[list[str], bool]:
    """What changes, one line per kind of change, the most common first; and whether
    each line's count is the same in every workout (so it reads "per workout")."""
    groups: dict[tuple, list[set[str]]] = {}
    for card in cards:
        per_day: dict[tuple, set[str]] = {}
        for r in card["rows"]:
            kind = r["kind"]
            if r.get("warm_up"):
                key: tuple = ("warm_up", r.get("to_dose") or "")
            elif kind == "dose" and r.get("sets_more"):
                key = ("sets", r["sets_more"])
            elif kind == "swap":
                key = ("swap", r["from"], r["to"])
            else:
                key = (kind,)
            per_day.setdefault(key, set()).add(r.get("name") or r.get("to") or "")
        for key, names in per_day.items():
            groups.setdefault(key, []).append(names)
    lines: list[tuple[int, str]] = []
    uniform = True
    swaps = [k for k in groups if k[0] == "swap"]
    for key, days in groups.items():
        names = set().union(*days)
        sizes = {len(d) for d in days}
        # The same number in every workout reads as "per workout" (the line under it says
        # "in each of your 12 workouts"); else the distinct exercises. One or two: named.
        each = len(sizes) == 1 and len(days) == len(cards)
        uniform = uniform and each
        count = next(iter(sizes)) if each else len(names)
        named = len(names) <= 2
        if key[0] == "sets":
            n = key[1]
            if named:
                target = i18n.join_and(sorted(names))
                text = (i18n.ngettext("One more set on {target}", "{n} more sets on {target}",
                                      n, target=target) if n > 0 else
                        i18n.ngettext("One set fewer on {target}", "{n} fewer sets on {target}",
                                      -n, target=target))
            else:
                text = (i18n.ngettext("One more set on {count} exercises",
                                      "{n} more sets on {count} exercises", n, count=count)
                        if n > 0 else
                        i18n.ngettext("One set fewer on {count} exercises",
                                      "{n} fewer sets on {count} exercises", -n, count=count))
        elif key[0] == "warm_up":
            text = i18n._("Warm-up: {after}", after=key[1])
        elif key[0] == "swap":
            if len(swaps) > 2:
                continue
            text = f"{key[1]} → {key[2]}"
        elif key[0] == "add":
            text = (i18n._("Added: {names}", names=i18n.join_and(sorted(names)))
                    if named else i18n._("{count} exercises added", count=count))
        elif key[0] == "remove":
            text = (i18n._("Removed: {names}", names=i18n.join_and(sorted(names)))
                    if named else i18n._("{count} exercises removed", count=count))
        else:
            text = (i18n._("New sets and reps for {names}", names=i18n.join_and(sorted(names)))
                    if named else i18n._("New sets and reps for {count} exercises", count=count))
        lines.append((len(days), text))
    if len(swaps) > 2:
        lines.append((max(len(groups[k]) for k in swaps),
                      i18n._("Swaps {count} exercises", count=len(swaps))))
    lines.sort(key=lambda x: -x[0])
    return [t for _, t in lines[:2]], uniform


def _where(cards: list[dict], upcoming: int | None, uniform: bool) -> str:
    """Which workouts: "in each of your 12" when every row count reads per workout; only
    some of them say from which day."""
    n = len(cards)
    total = max(n, upcoming or 0)
    if n >= total:
        return (i18n._("In each of your {count} workouts", count=n) if uniform else
                i18n._("Across all {count} workouts", count=n))
    return i18n._("In {count} workouts, from {day}", count=n,
                  day=min(cards, key=lambda c: c["date"])["day"])


def _time(ops: list[dict], lengths: list[dict]) -> str | None:
    """How much longer (or shorter) the workouts get, and the longest one when it runs past
    the athlete's usual length."""
    ids = {op.get("session_id") for op in ops if (op.get("card") or {}).get("rows")}
    touched = [e for e in lengths if e.get("session_id") in ids and "minutes_before" in e]
    deltas = [e["minutes"] - e["minutes_before"] for e in touched]
    moved = [d for d in deltas if d]
    if not moved:
        return None
    window = next((e.get("window_minutes") for e in touched if e.get("window_minutes")), None)
    longest = max(e["minutes"] for e in touched)
    if all(d > 0 for d in moved):
        lo, hi = min(moved), max(moved)
        text = (i18n._("About {minutes} min longer each", minutes=lo) if lo == hi else
                i18n._("{low} to {high} min longer each", low=lo, high=hi))
        if window and longest > window:
            text = i18n._("{text}, up to {minutes} min (your usual is {usual})",
                          text=text, minutes=longest, usual=window)
        return text
    if all(d < 0 for d in moved):
        lo, hi = min(-d for d in moved), max(-d for d in moved)
        return (i18n._("About {minutes} min shorter each", minutes=lo) if lo == hi else
                i18n._("{low} to {high} min shorter each", low=lo, high=hi))
    return None


def lines(ops: list[dict], lengths: list[dict], upcoming: int | None = None) -> list[str]:
    """At most three short lines (what, where, time), or [] when the card touches only one
    workout and its rows are short enough to read as they are."""
    cards = _days_with_rows(ops)
    if len(cards) < MIN_DAYS:
        return []
    out, uniform = _what(cards)
    out.append(_where(cards, upcoming, uniform))
    if (t := _time(ops, lengths)) is not None:
        out.append(t)
    return out[:3] if len(out) <= 3 else [*out[:1], *out[-2:]]


def upcoming_workouts(plan, today) -> int:
    """The planned workouts from today on: what "all" means on the card."""
    return sum(1 for s in plan.all_sessions()
               if s.date >= today and getattr(s.status, "value", s.status) == "planned")
