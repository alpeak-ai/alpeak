"""Checks on a proposed edit before it reaches a card: the day the athlete named, and the
exercises they said they'd rather not do.

Live, 2026-12-01: "I just want to push harder tomorrow on upper body" (tomorrow was a
Wednesday) came back as a card adding sets to *Monday's* workout, with a chest-supported
row the athlete had said they'd rather swap for the row machine. The model picked the
next session that looked like upper body instead of the day the athlete named, and an
exercise kept by its id is never screened like a new pick.

Both checks answer the model once per turn (`ToolContext.day_checked` /
`dislikes_checked`): it gets told what is off and proposes again. A second proposal is
taken as meant, so a reading the check got wrong costs one round, never the change.
Words a model reads, not the athlete: nothing here is shown in the app.
"""

from __future__ import annotations

import re
import unicodedata
from datetime import date

from app import clock
from app.coach import ad_hoc
from app.models import DiffOpType, Plan, PlanDiff

# Longest first, so "day after tomorrow" isn't read as "tomorrow".
_DAY = re.compile(
    r"\b(?:(?:this|next|ce|diesen|kommenden|nachsten|questo|questa|prossimo|prossima)\s+)?"
    r"(day after tomorrow|apres[- ]demain|ubermorgen|today|tonight|tomorrow|aujourd'hui|ce soir|"
    r"demain|heute abend|heute|morgen|"
    r"monday|tuesday|wednesday|thursday|friday|saturday|sunday|"
    r"lundi|mardi|mercredi|jeudi|vendredi|samedi|dimanche|"
    r"montag|dienstag|mittwoch|donnerstag|freitag|samstag|sonntag|"
    r"dopodomani|oggi|stasera|domani|"
    r"lunedi|martedi|mercoledi|giovedi|venerdi|sabato|domenica)\b(?:\s+(?:prochain|prossim[oa])\b)?"
)
# Words that ask for a change to hold beyond the day named ("every Sunday", "from now on").
_EVERY = re.compile(
    r"\b(?:every|each|all|always|from now on|going forward|weekly|each week|"
    r"chaque|tous les|toutes les|toujours|desormais|dorenavant|a partir de maintenant|"
    r"jeden|jede|jedes|immer|ab jetzt|von jetzt an|ab sofort|kunftig|wochentlich|"
    r"montags|dienstags|mittwochs|donnerstags|freitags|samstags|sonntags|"
    r"ogni|tutti i|tutte le|sempre|d'ora in poi|da ora in poi|da adesso in poi|settimanalmente)\b"
)
# A sentence about what already happened ("Monday was rough", "j'ai raté mardi") names a
# day it doesn't ask to change.
_PAST = re.compile(
    r"\b(?:did|was|were|had|went|felt|skipped|missed|ago|last|yesterday|j'ai|etait|hier|"
    r"war|waren|hatte|hatten|habe|hab|bin|gestern|letzten|letzte|verpasst|ausgelassen|"
    r"ho saltato|ho perso|ho fatto|ho mancato|era|ero|e stato|e stata|ieri|scorso|scorsa|"
    r"giorni fa|settimana fa)\b"
)


# Words right before a day that take it back ("not tomorrow", "instead of Friday").
_NOT_THIS = re.compile(r"(?:\bnot|\binstead of|\brather than|\bpas|\bau lieu de|\bplutot que"
                       r"|\bnicht|\bstatt|\banstatt|\bnon|\binvece di|\bpiuttosto che)"
                       r"(?:\s+(?:the|on|for|le|la|de|du|am|an|il|di|del))?\s*$")


def _fold(text: str) -> str:
    text = (text or "").lower().replace("’", "'").replace("ß", "ss")
    return "".join(c for c in unicodedata.normalize("NFKD", text) if not unicodedata.combining(c))


def named_days(message: str | None, today: date) -> set[date]:
    """The days from today on that the athlete's message points at for a change:
    today / tonight / tomorrow / a weekday ("this friday", "next monday"), English or
    French, German or Italian. Days in a sentence about the past don't count."""
    out: set[date] = set()
    for sentence in re.split(r"(?<=[.!?\n])\s*", _fold(message or "")):
        if _PAST.search(sentence):
            continue
        for m in _DAY.finditer(sentence):
            phrase = m.group(0)
            if _NOT_THIS.search(sentence[:m.start()]):
                continue  # "Sunday, not tomorrow": the day they take back isn't asked
            if ("tonight" in phrase or "ce soir" in phrase or "heute" in phrase
                    or "stasera" in phrase):
                out.add(today)
                continue
            try:
                d = ad_hoc.resolve_day(phrase, today)
            except ad_hoc.AdHocError:
                continue
            if d >= today:
                out.add(d)
    return out


def names_a_weekday(text: str | None) -> bool:
    """Any day word at all, past sentences included ("Saturday works?", "the weekend")."""
    return bool(_DAY.search(_fold(text or "")) or re.search(
        r"\b(?:weekend|week-end|\d{1,2}(?:st|nd|rd|th)?\s+(?:dec|jan|feb|mar|apr|may|jun|"
        r"jul|aug|sep|oct|nov)|\d{4}-\d{2}-\d{2})", _fold(text or "")))


def _label(d: date, today: date) -> str:
    tag = {0: " (today)", 1: " (tomorrow)"}.get((d - today).days, "")
    return f"{d.strftime('%A')} {d.isoformat()}{tag}"


def _scope(message: str | None, earlier: str, today: date) -> tuple[set[date], str]:
    """The days the request is about, and the words that say so: the ones this message
    names, else the ones the athlete named in their last few messages (answering the
    coach's question, "yes, cut it down" is about the day they asked about)."""
    named = named_days(message, today)
    if named:
        return named, f"{message or ''} {earlier}"
    return named_days(earlier, today), earlier


def _edited(diff: PlanDiff, plan: Plan) -> set[date]:
    dates = {s.id: s.date for s in plan.all_sessions()}
    return {dates[op.session_id] for op in diff.ops if op.session_id in dates}


def _checked(diff: PlanDiff) -> bool:
    # Adding or moving a day carries its own day, so it isn't checked.
    return bool(diff.ops) and not any(
        op.op in (DiffOpType.add_session, DiffOpType.move_session) for op in diff.ops)


def keep_to_named(message: str | None, diff: PlanDiff, plan: Plan, context: dict,
                  earlier: str = "") -> str | None:
    """An edit for the day the athlete named that also changes other days (later weeks),
    when they never said every week: the other days' edits are left out (`diff.ops` is
    narrowed in place) and the note for the model says so; else None. Doing more than was
    asked is never what they meant, so this holds on every proposal, and it narrows
    instead of refusing so the coach can't loop on it."""
    if not _checked(diff):
        return None
    today = date.fromisoformat(context.get("today") or clock.today().isoformat())
    named, words = _scope(message, earlier, today)
    edited = _edited(diff, plan)
    if not named or not edited & named or _EVERY.search(_fold(words)):
        return None
    extra = edited - named
    if not extra:
        return None
    dates = {x.id: x.date for x in plan.all_sessions()}
    diff.ops = [op for op in diff.ops
                if op.session_id not in dates or dates[op.session_id] in named]
    asked = ", ".join(_label(d, today) for d in sorted(named))
    also = ", ".join(_label(d, today) for d in sorted(extra))
    return (f"kept to {asked}, the day the athlete named; left {also} as they were "
            "(later weeks change only when they say every week)")


def wrong_day(message: str | None, diff: PlanDiff, plan: Plan, context: dict,
              earlier: str = "") -> str | None:
    """The model's note when an edit changes a different day than the one the athlete
    named (or also other days), else None."""
    if not _checked(diff):
        return None
    today = date.fromisoformat(context.get("today") or clock.today().isoformat())
    named, _ = _scope(message, earlier, today)
    if not named:
        return None
    edited = _edited(diff, plan)
    asked = ", ".join(_label(d, today) for d in sorted(named))
    if edited & named or not edited:
        return None
    on_day = [s for s in context.get("sessions") or []
              if date.fromisoformat(s["date"]) in named]
    changed = ", ".join(_label(d, today) for d in sorted(edited))
    if on_day:
        listed = "; ".join(
            f"{_label(date.fromisoformat(s['date']), today)} = session_id {s['session_id']} "
            f"({s.get('focus') or 'workout'}: "
            f"{', '.join(p['exercise'] for p in s.get('prescriptions') or [])})"
            for s in on_day
        )
        what = (f"Put what they asked for into the workout on the day they named: {listed}. "
                "If that workout doesn't train it, "
                "add 2-3 exercises for it there: call propose_plan_change again now with "
                "add_exercise on that session_id (find_exercises for real names), so they "
                "get a card. Don't swap in more of what the day already trains, and never "
                "describe a change without a card.")
    else:
        what = ("They have no workout that day: offer an extra one there (add_session with "
                "`day` as they said it) or ask in one line which workout they mean.")
    return (f"not proposed: the athlete named {asked}, but this change edits {changed}. "
            f"{what} Only if they clearly meant the other day, propose the same change "
            "again.")


def disliked_kept(message: str | None, diff: PlanDiff, avoid_names: tuple[str, ...],
                  preferred: list[str]) -> str | None:
    """The model's note when an edited session still holds an exercise the athlete said
    they'd rather not do (and didn't ask for in this message), else None."""
    said = _fold(message or "")
    avoid = [a for a in avoid_names if a and a not in said]
    if not avoid:
        return None
    hits: list[str] = []
    for op in diff.ops:
        if op.op != DiffOpType.set_exercises:
            continue
        for p in op.new_prescriptions or []:
            name = (p.display_name or "").lower()
            if any(a in name for a in avoid) and p.display_name not in hits:
                hits.append(p.display_name)
    if not hits:
        return None
    likes = f" They prefer: {', '.join(preferred[:5])}." if preferred else ""
    return (f"not proposed: the session you're changing keeps {', '.join(hits)}, which the "
            f"athlete said they'd rather not do.{likes} Swap it in the same change for one "
            "they like that trains the same muscles (find_exercises lists their preferred "
            "first) and say so in a line. Only if no swap fits, propose the same change "
            "again.")
