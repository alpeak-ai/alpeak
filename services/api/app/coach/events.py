"""Planned events: commitments ahead that the plan works around (DESIGN.md §9).

A `PlannedEvent` on the plan is a sport ("bouldering Wednesday, 90 min, hard"), or a stretch
the athlete can't train (`unavailable`: travel, illness). It loads the muscles the sport map
names (`athlete_state.sport_muscles`, the same one Garmin activities are read with), so the
rescheduler (`app/coach/rescheduler.py`) keeps lifting for them 48 h away.

A recurring event ("I boulder every Wednesday") is two things: a declared schedule trait
(`recurring_events`) the planner builds the next block around, and weekly copies on the
current plan (one `series` id) so this block works around it too.

Everything here is deterministic: days are resolved in code (`ad_hoc.resolve_day`), never by
the model.
"""

from __future__ import annotations

import re
import unicodedata
from datetime import date, timedelta
from typing import Any

from app import clock, i18n
from app.coach import ad_hoc
from app.coach.athlete_state import MIN_LOADING_MINUTES, sport_known, sport_muscles
from app.models import EventIntensity, Plan, PlannedEvent, ProfileTrait, SessionStatus
from app.models.common import new_id
from app.rulebook import get as rulebook

_UNKNOWN_SPORT = rulebook().rule("events.unknown_sport.v1")

#: The declared trait holding weekly events: {series id: {weekday, activity, minutes,
#: intensity, muscles, unavailable}}.
RECURRING_KEY = "recurring_events"
#: A planned sport with no stated length is assumed to last this long.
DEFAULT_MINUTES = 60
#: How long an event stays on the athlete-state note before it happens.
UPCOMING_DAYS = 14
#: Longest stretch one event may cover (a holiday is two weeks at most here).
MAX_EVENT_DAYS = 14
#: Note on a stretch away whose equipment the athlete hasn't said yet (they were asked).
KIT_ASKED = "equipment asked"
WEEKDAYS = ("monday", "tuesday", "wednesday", "thursday", "friday", "saturday", "sunday")

#: Muscle words the athlete or the coach may name → catalog muscles.
_MUSCLE_WORDS: dict[str, tuple[str, ...]] = {
    "legs": ("quadriceps", "hamstrings", "glutes", "calves"),
    "quads": ("quadriceps",), "quadriceps": ("quadriceps",),
    "hamstrings": ("hamstrings",), "glutes": ("glutes",), "calves": ("calves",),
    "back": ("lats", "middle back"), "lats": ("lats",), "upper back": ("middle back",),
    "biceps": ("biceps",), "arms": ("biceps", "triceps", "forearms"),
    "forearms": ("forearms",), "grip": ("forearms",), "fingers": ("forearms",),
    "triceps": ("triceps",), "shoulders": ("shoulders",), "chest": ("chest",),
    "core": ("abdominals",), "abs": ("abdominals",), "abdominals": ("abdominals",),
    "lower back": ("lower back",),
}


class EventError(ValueError):
    """An event the server can't place (no day, past day, outside the plan)."""


# A plan holds at most this many events (a weekly sport for a year is 52).
MAX_EVENTS_PER_PLAN = 200


class TooManyEventsError(EventError):
    """The plan is full of events."""

    def __init__(self) -> None:
        super().__init__(
            f"A plan holds up to {MAX_EVENTS_PER_PLAN} events. Remove some before adding more.")


def intensity_of(text: str | None) -> EventIntensity:
    raw = (text or "").strip().lower()
    if raw in ("hard", "intense", "high", "max", "heavy", "tough", "race", "competition"):
        return EventIntensity.hard
    if raw in ("easy", "light", "low", "gentle", "recovery", "casual"):
        return EventIntensity.easy
    return EventIntensity.moderate


def muscles_for(activity: str, minutes: int | None, named: list[str] | None = None,
                intensity: EventIntensity = EventIntensity.moderate) -> list[str]:
    """The muscles an event loads: the sport map's, plus any named for it. Named muscles
    add to a known sport and never replace it (a model naming "shoulders" for bouldering
    must not drop the grip and pulling the climbing loads). A sport the map doesn't know,
    with nothing named for it, loads the whole body unless it is easy
    (`events.unknown_sport.v1`): guessing "nothing" would leave the workouts beside it
    untouched, and an easier set is a cheap mistake next to a missed recovery."""
    length = max(minutes or DEFAULT_MINUTES, MIN_LOADING_MINUTES)
    out: set[str] = set(sport_muscles(activity, None, length))
    for word in named or []:
        out.update(_MUSCLE_WORDS.get(word.strip().lower(), ()))
    if (not out and not sport_known(activity)
            and intensity.value != _UNKNOWN_SPORT["unless_intensity"]):
        out = set(_UNKNOWN_SPORT["muscles"])
    return sorted(out)


def refresh_muscles(events_: list[PlannedEvent]) -> list[PlannedEvent]:
    """Fill in the muscles of sports saved with none (saved before the sport map knew their
    name, e.g. a sport named in French): read again with today's map, in place. Returns
    the events that changed (empty: nothing to save)."""
    changed: list[PlannedEvent] = []
    for e in events_:
        if e.muscles or e.unavailable or e.equipment is not None:
            continue
        found = muscles_for(e.activity, e.minutes, None, e.intensity)
        if found:
            e.muscles = found
            changed.append(e)
    return changed


def label(event: PlannedEvent) -> str:
    """'bouldering' / 'away' — how the event reads in a sentence."""
    if event.unavailable:
        return (event.activity if event.activity not in ("", "event") else "away").lower()
    return event.activity.lower()


#: Common sports in the app's languages (English, then French, German and Italian, accents folded,
#: ß as "ss"): an activity the athlete typed in one reads in the reader's language ("escalade"
#: in an English app reads "climbing"). The first name per language is the one shown.
#: Anything else keeps the athlete's own words.
_SPORT_NAMES: dict[str, tuple[tuple[str, ...], tuple[str, ...], tuple[str, ...]]] = {
    "climbing": (("escalade",), ("klettern",), ("arrampicata",)),
    "bouldering": (("bloc",), ("bouldern",), ("boulder",)),
    "running": (("course à pied", "course"), ("laufen", "joggen", "jogging"), ("corsa", "correre")),
    "cycling": (("vélo",), ("radfahren", "rennrad", "radeln"), ("bici", "ciclismo", "bicicletta")),
    "swimming": (("natation",), ("schwimmen",), ("nuoto", "piscina")),
    "hiking": (("randonnée", "rando"), ("wandern",), ("escursione", "trekking", "camminata in montagna")),
    "skiing": (("ski",), ("skifahren",), ("sci",)),
    "dance": (("danse",), ("tanzen",), ("danza", "ballo")),
    "football": (("foot",), ("fußball",), ("calcio", "calcetto")),
    "walking": (("marche",), ("spazieren", "spaziergang"), ("camminata", "passeggiata")),
    "mountain biking": (("vtt",), ("mountainbiken", "mountainbike"), ("mountain bike", "mtb")),
}


def _folded(word: str) -> str:
    return "".join(c for c in unicodedata.normalize("NFKD", word.strip().lower().replace("ß", "ss"))
                   if not unicodedata.combining(c))


def _reader_name(activity: str) -> str:
    """The athlete's activity word in the reader's language when it's a common sport."""
    key = _folded(activity)
    lang = i18n.current()
    for en, (fr_names, de_names, it_names) in _SPORT_NAMES.items():
        if key != en and key not in {_folded(n) for n in (*fr_names, *de_names, *it_names)}:
            continue
        if lang.startswith("fr"):
            return fr_names[0]
        if lang.startswith("de"):
            return de_names[0].capitalize()  # a German noun
        if lang.startswith("it"):
            return it_names[0]
        return en
    return activity


def _generic_name(name: str) -> str:
    """The app's own default names, in the reader's language (the athlete's words stay)."""
    return {"away": i18n.pgettext("planned days", "away"),
            "short on time": i18n.pgettext("planned days", "short on time"),
            "busy": i18n.pgettext("planned days", "busy")}.get(name.strip().lower(), name)


#: French elision in front of a vowel ("de escalade" → "d’escalade").
_ELIDE = re.compile(r"\bde ([aeiouéèêàâîôûAEIOUÉÈÊÀÂÎÔÛ])")


def in_sentence(event: PlannedEvent) -> str:
    """How a planned sport reads inside a sentence, in the reader's language: "climbing"
    in English, « ta séance d’escalade » in French (the activity is in the athlete's own
    words, so it carries no article of its own). A stretch away keeps its label."""
    name = label(event)
    if event.unavailable or event.equipment is not None or event.max_minutes:
        return _generic_name(name)
    name = _reader_name(name)
    return _ELIDE.sub(r"d’\1", i18n.pgettext("planned sport in a sentence", "{activity}",
                                               activity=name))


def shown(event: PlannedEvent) -> str:
    """The event as the athlete reads it, in their language: 'Climbing, Wed 16 Dec (60 min,
    moderate)'. `describe` is the model's English version."""
    from app import i18n_content

    name = _generic_name(_reader_name(event.activity.strip()))
    name = name[:1].upper() + name[1:]
    day = i18n_content.short_date(event.date)
    if event.end_date and event.end_date > event.date:
        day = i18n._("{start} to {end}", start=day, end=i18n_content.short_date(event.end_date))
    if event.unavailable or event.equipment is not None:
        return f"{name}, {day}"
    if event.max_minutes:
        return f"{name}, {day} ({i18n._('{minutes} min', minutes=event.max_minutes)})"
    bits = [i18n._("{minutes} min", minutes=event.minutes) if event.minutes else "",
            _intensity_word(event.intensity)]
    return f"{name}, {day} ({', '.join(b for b in bits if b)})"


def _intensity_word(intensity: EventIntensity) -> str:
    return {
        EventIntensity.easy: i18n.pgettext("event intensity", "easy"),
        EventIntensity.moderate: i18n.pgettext("event intensity", "moderate"),
        EventIntensity.hard: i18n.pgettext("event intensity", "hard"),
    }[intensity]


def when(event: PlannedEvent) -> str:
    """'Wed 3 Dec' or 'Fri 5 – Sun 7 Dec'."""
    first = f"{event.date.strftime('%a')} {event.date.day} {event.date.strftime('%b')}"
    if event.end_date and event.end_date > event.date:
        e = event.end_date
        return f"{first} – {e.strftime('%a')} {e.day} {e.strftime('%b')}"
    return first


def describe(event: PlannedEvent) -> str:
    """One line for the coach's context and the card: what, when, how hard, what it loads."""
    text = f"{event.activity} {when(event)}"
    if event.unavailable:
        return text + " (can't train)" + (" every week" if event.series else "")
    if event.equipment is not None:
        return text + f" (away, training with: {', '.join(event.equipment)})"
    if event.max_minutes:
        return text + f" (short on time: workouts at most {event.max_minutes} min)"
    bits = [f"{event.minutes} min" if event.minutes else "", event.intensity.value]
    text += " (" + ", ".join(b for b in bits if b) + ")"
    if event.muscles:
        text += f", loads {', '.join(event.muscles)}"
    if event.series:
        text += ", every week"
    return text


# ------------------------------------------------------------------ building

def make_event(
    *,
    activity: str,
    day: str = "",
    iso: str = "",
    end_day: str = "",
    minutes: int | None = None,
    intensity: str | None = None,
    unavailable: bool = False,
    muscles: list[str] | None = None,
    note: str | None = None,
    peak: bool = False,
    equipment: list[str] | None = None,
    max_minutes: int | None = None,
    said: str = "",
    today: date,
) -> PlannedEvent:
    """An event from what the athlete said: the day as they said it ('wednesday', 'next
    friday') or an ISO date; the weekday wins when both disagree. `said` is the athlete's
    own message: a stretch of days (away or can't train) runs at least as long as it says."""
    activity = (activity or "").strip() or ("away" if unavailable else "event")
    try:
        start, _ = ad_hoc.resolve_op_day(day or None, iso or None, today)
    except ad_hoc.AdHocError as e:
        raise EventError(str(e)) from e
    if start < today:
        raise EventError(f"{start.isoformat()} is in the past")
    end = None
    if end_day:
        end = _end_day(end_day, start)
        if end < start:
            end = None
    if said and (unavailable or equipment is not None or max_minutes):
        # The athlete's own words, read in code, decide the length when they give one
        # ("for 3 days", "until the 27th"): the model's reading can be off either way.
        heard = stretch_end_in(said, start)
        if heard is not None:
            end = heard if heard > start else None
    if end is not None and (end - start).days >= MAX_EVENT_DAYS:
        raise EventError(f"an event covers at most {MAX_EVENT_DAYS} days")
    if minutes is not None and minutes <= 0:
        minutes = None
    if equipment is not None and not unavailable:
        # Away, still training: no sport to plan around, only other equipment.
        return PlannedEvent(
            date=start, end_date=end if end and end > start else None,
            activity=(activity if activity != "event" else "away"), minutes=None,
            muscles=[], note=note, equipment=list(equipment) or ["body only"],
        )
    if max_minutes and not unavailable:
        # Short on time those days: no sport to plan around, only less time.
        return PlannedEvent(
            date=start, end_date=end if end and end > start else None,
            activity=(activity if activity != "event" else "short on time"), minutes=None,
            muscles=[], note=note, max_minutes=int(max_minutes),
        )
    if not unavailable and minutes is None:
        minutes = DEFAULT_MINUTES
    return PlannedEvent(
        date=start, end_date=end if end and end > start else None, activity=activity,
        minutes=None if unavailable else minutes,
        intensity=intensity_of(intensity),
        muscles=[] if unavailable else muscles_for(activity, minutes, muscles,
                                                   intensity_of(intensity)),
        unavailable=unavailable, note=note, peak=peak and not unavailable,
    )


_NUMBER_WORDS = {"a": 1, "an": 1, "one": 1, "two": 2, "couple": 2, "three": 3, "four": 4,
                 "un": 1, "une": 1, "deux": 2, "trois": 3, "quatre": 4,
                 "ein": 1, "eine": 1, "einen": 1, "zwei": 2, "drei": 3, "vier": 4,
                 "uno": 1, "una": 1, "due": 2, "tre": 3, "quattro": 4}
_FOLLOWING = re.compile(
    r"\b(?:the\s+)?(?:week|weekend)\s+after\b|\bfollowing\s+week\b"
    r"|\bsemaine\s+(?:d['’]?\s*apres|suivante|d['’]?\s*ensuite)\b"
    r"|\bla\s+semaine\s+qui\s+suit\b"
    r"|\b(?:die\s+)?woche\s+danach\b|\bubernachste\s+woche\b"
    r"|\bsettimana\s+(?:dopo|successiva)\b")
#: "This weekend" / « ce week-end »: Saturday and Sunday.
_WEEKEND = re.compile(r"\bweek-?ends?\b")
_DAY_NAMES = {*WEEKDAYS, "lundi", "mardi", "mercredi", "jeudi", "vendredi", "samedi",
              "dimanche", "montag", "dienstag", "mittwoch", "donnerstag", "freitag", "samstag",
              "sonntag", "lunedi", "martedi", "mercoledi", "giovedi", "venerdi", "sabato",
              "domenica"}
#: "All next week" is that one week, Monday to Sunday (not the week after it too).
_NEXT_WEEK = re.compile(r"\bnext\s+week\b|\bsemaine\s+prochaine\b|\bprochaine\s+semaine\b"
                        r"|\bnachste(?:n)?\s+woche\b|\bkommende(?:n)?\s+woche\b"
                        r"|\bsettimana\s+prossima\b|\bprossima\s+settimana\b")
_SPAN = re.compile(r"\b(\d+|[a-z]+)\s+(?:of\s+)?(days?|weeks?|jours?|semaines?|tage?n?|wochen?|giorni|giorno|settimane|settimana)\b")
_WEEK_WORDS = ("week", "semaine", "woche", "settiman")


def _end_day(text: str, start: date) -> date:
    """The last day of a stretch: an ISO or calendar date ("27/12", "27 Dec"), a length
    ("for a week", "two weeks", "10 days"), "the week after" (to the end of the week after
    the start's), or the first such weekday on or after the start ("Thursday to next
    Sunday" ends that Sunday, not a week later: the "next" is relative to today, which the
    start already took care of)."""
    try:
        return date.fromisoformat(text.strip()[:10])
    except ValueError:
        pass
    folded = "".join(ch for ch in unicodedata.normalize("NFKD", text.lower())
                     if not unicodedata.combining(ch))
    if (m := _SPAN.search(folded)) is not None:
        n = int(m.group(1)) if m.group(1).isdigit() else _NUMBER_WORDS.get(m.group(1))
        if n:
            days = n * 7 if m.group(2).startswith(_WEEK_WORDS) else n
            return start + timedelta(days=days - 1)
    if _FOLLOWING.search(folded):
        return ad_hoc.monday(start) + timedelta(days=13)
    words = folded.split()
    names = list(WEEKDAYS)
    wd = next((names.index(w.strip(".,")) for w in words if w.strip(".,") in names), None)
    if wd is None:
        try:
            return ad_hoc.resolve_day(text, start)
        except ad_hoc.AdHocError as e:
            raise EventError(str(e)) from e
    return start + timedelta(days=(wd - start.weekday()) % 7)


def end_of(text: str, start: date) -> date | None:
    """`_end_day`, or None when it can't tell."""
    try:
        return _end_day(text, start)
    except EventError:
        return None


_UNTIL = re.compile(r"\b(?:until|till|til|through|back on|back the|jusqu['’]?\s*(?:au|a|le)?|retour le"
                    r"|bis(?:\s+zum|\s+am)?|zuruck am|fino\s+al|fino\s+a|torno\s+il|rientro\s+il)\b(.*)")


def stretch_end_in(text: str, start: date) -> date | None:
    """The last day of a stretch as the athlete's own message puts it, or None when it
    says no length: "until 27/12" / "back on the 27th", "the week after" (to the end of
    the week after the start's), "for two weeks", "10 days". The model's reading of the
    message can come out shorter than what was said; this is the athlete's words read in
    code. A weekday alone is not read here (it is often the start, not the end)."""
    folded = "".join(ch for ch in unicodedata.normalize("NFKD", (text or "").lower())
                     if not unicodedata.combining(ch))
    if (m := _UNTIL.search(folded)) is not None:
        found = ad_hoc._on_calendar(m.group(1), start, past=False)
        if found is not None and found >= start:
            return found
    if _FOLLOWING.search(folded):
        return ad_hoc.monday(start) + timedelta(days=13)
    if (m := _SPAN.search(folded)) is not None:
        n = int(m.group(1)) if m.group(1).isdigit() else _NUMBER_WORDS.get(m.group(1))
        if n:
            days = n * 7 if m.group(2).startswith(_WEEK_WORDS) else n
            return start + timedelta(days=days - 1)
    if _WEEKEND.search(folded) and start.weekday() >= 4:
        # A weekend runs to its Sunday (live run: "away this weekend, can't train" was
        # saved as the Saturday alone).
        return start + timedelta(days=6 - start.weekday())
    if _NEXT_WEEK.search(folded) and not any(w.strip(".,!?") in _DAY_NAMES
                                             for w in folded.split()):
        # "All next week" with no day named: to that week's Sunday ("Monday to Thursday
        # next week" names its end, the model's reading of it stands).
        return ad_hoc.monday(start) + timedelta(days=6)
    return None


def overlaps(a: PlannedEvent, b: PlannedEvent) -> bool:
    return a.date <= (b.end_date or b.date) and b.date <= (a.end_date or a.date)


def outside(event: PlannedEvent, cut: PlannedEvent) -> list[PlannedEvent]:
    """The parts of `event` on days `cut` doesn't cover (none, one or two): what the
    athlete said before still holds on the days the newer message doesn't name."""
    end, cut_end = event.end_date or event.date, cut.end_date or cut.date
    parts: list[PlannedEvent] = []
    if event.date < cut.date:
        last = cut.date - timedelta(days=1)
        parts.append(event.model_copy(update={
            "id": new_id(), "end_date": last if last > event.date else None, "originals": {}}))
    if end > cut_end:
        first = cut_end + timedelta(days=1)
        parts.append(event.model_copy(update={
            "id": new_id(), "date": first, "end_date": end if end > first else None,
            "originals": {}}))
    return parts


def plan_days(plan: Plan) -> tuple[date, date] | None:
    """First and last day of the plan's weeks (Monday of the first to Sunday of the last)."""
    days = [s.date for s in plan.all_sessions()]
    if not days:
        return None
    return ad_hoc.monday(min(days)), ad_hoc.monday(max(days)) + timedelta(days=6)


def weekly_copies(plan: Plan, event: PlannedEvent, *, until: date | None = None
                  ) -> list[PlannedEvent]:
    """The event and its copies every week to the end of the plan, as one series."""
    span = plan_days(plan)
    last = until or (span[1] if span else event.date)
    series = event.series or new_id()
    out: list[PlannedEvent] = []
    length = (event.end_date - event.date) if event.end_date else None
    day = event.date
    while day <= last:
        out.append(event.model_copy(update={
            "id": event.id if day == event.date else new_id(),
            "date": day, "end_date": day + length if length else None, "series": series,
        }))
        day += timedelta(weeks=1)
    return out


def add_events(plan: Plan, events: list[PlannedEvent]) -> list[PlannedEvent]:
    """Put events on the plan (replacing an earlier one of the same activity on the same
    day, so saying it twice doesn't double it). Returns the ones added. Past events make
    room first; a plan still over `MAX_EVENTS_PER_PLAN` raises `TooManyEventsError` and
    is left as it was."""
    before = list(plan.events)
    try:
        return _add_events(plan, events)
    except TooManyEventsError:
        plan.events = before
        raise


def _add_events(plan: Plan, events: list[PlannedEvent]) -> list[PlannedEvent]:
    added: list[PlannedEvent] = []
    for ev in events:
        plan.events = [
            e for e in plan.events
            if not (e.date == ev.date and e.activity.lower() == ev.activity.lower())
        ]
        plan.events.append(ev)
        added.append(ev)
    if len(plan.events) > MAX_EVENTS_PER_PLAN:
        today = clock.today()
        keep = {id(e) for e in added}
        plan.events = [e for e in plan.events
                       if id(e) in keep or (e.end_date or e.date) >= today]
        if len(plan.events) > MAX_EVENTS_PER_PLAN:
            raise TooManyEventsError
    plan.events.sort(key=lambda e: (e.date, e.created_at))
    return added


def remove_event(plan: Plan, event_id: str, *, series: bool = False) -> list[PlannedEvent]:
    """Take an event (or, with `series`, its whole weekly series) off the plan."""
    target = next((e for e in plan.events if e.id == event_id), None)
    if target is None:
        return []
    if series and target.series:
        gone = [e for e in plan.events if e.series == target.series]
    else:
        gone = [target]
    ids = {e.id for e in gone}
    plan.events = [e for e in plan.events if e.id not in ids]
    return gone


def find_event(plan: Plan, *, event_id: str = "", activity: str = "", day: date | None = None
               ) -> PlannedEvent | None:
    """An event by id, else by activity words and/or day (the next one that matches)."""
    if event_id:
        hit = next((e for e in plan.events if e.id == event_id), None)
        if hit is not None:
            return hit
    words = [w for w in (activity or "").lower().split() if len(w) > 2]
    for e in sorted(plan.events, key=lambda e: e.date):
        if day is not None and not e.covers(day):
            continue
        if words and not any(w in e.activity.lower() for w in words):
            continue
        if words or day is not None:
            return e
    return None


def upcoming(plan: Plan | None, today: date, days: int = UPCOMING_DAYS) -> list[PlannedEvent]:
    if plan is None:
        return []
    horizon = today + timedelta(days=days)
    return [e for e in plan.events
            if max(e.end_date or e.date, e.date) >= today and e.date <= horizon]


def unavailable_days(plan: Plan) -> set[date]:
    return {d for e in plan.events if e.unavailable for d in e.days()}


def loading_near(plan: Plan, day: date, *, hours: int = 48) -> list[PlannedEvent]:
    """Sport events that load muscles less than `hours` from a session on `day`."""
    reach = hours // 24 - 1 if hours >= 24 else 0
    return [e for e in plan.events if e.muscles and not e.unavailable
            and any(abs((d - day).days) <= reach for d in e.days())]


def open_sessions_on(plan: Plan, days: set[date]) -> list[str]:
    return [s.id for s in plan.all_sessions()
            if s.date in days and s.status in (SessionStatus.planned, SessionStatus.synced)]


# ------------------------------------------------------------------ recurring trait

def recurring_entry(event: PlannedEvent) -> dict[str, Any]:
    return {
        "weekday": WEEKDAYS[event.date.weekday()],
        "activity": event.activity,
        "minutes": event.minutes,
        "intensity": event.intensity.value,
        "muscles": list(event.muscles),
        "unavailable": event.unavailable,
    }


def recurring_from(traits: list[ProfileTrait]) -> list[dict[str, Any]]:
    """The athlete's weekly events from the declared trait (empty when none)."""
    from app.models import TraitSource, TraitStatus

    t = next((t for t in traits if t.key == RECURRING_KEY
              and t.source == TraitSource.declared
              and t.status not in (TraitStatus.rejected, TraitStatus.superseded)), None)
    if t is None or not isinstance(t.value, dict):
        return []
    out = []
    for series, raw in t.value.items():
        if isinstance(raw, dict) and str(raw.get("weekday", "")).lower() in WEEKDAYS:
            out.append({**raw, "series": series, "weekday": str(raw["weekday"]).lower()})
    return out


def recurring_events_on(plan: Plan, entries: list[dict[str, Any]], *, start: date
                        ) -> list[PlannedEvent]:
    """Weekly copies of the declared recurring events from `start` to the plan's end."""
    out: list[PlannedEvent] = []
    for raw in entries:
        wd = WEEKDAYS.index(raw["weekday"])
        first = start + timedelta(days=(wd - start.weekday()) % 7)
        ev = PlannedEvent(
            date=first, activity=str(raw.get("activity") or "event"),
            minutes=raw.get("minutes") if isinstance(raw.get("minutes"), int) else None,
            intensity=intensity_of(str(raw.get("intensity") or "")),
            muscles=[str(m) for m in raw.get("muscles") or []],
            unavailable=bool(raw.get("unavailable")), series=str(raw.get("series") or new_id()),
        )
        out.extend(weekly_copies(plan, ev))
    return out


def summary_for_profile(entries: list[dict[str, Any]]) -> list[str]:
    """'bouldering every Wednesday (90 min, hard)' per recurring event."""
    out = []
    for raw in entries:
        text = f"{raw.get('activity', 'event')} every {str(raw['weekday']).capitalize()}"
        if raw.get("unavailable"):
            text += " (can't train)"
        else:
            bits = [f"{raw['minutes']} min" if raw.get("minutes") else "",
                    str(raw.get("intensity") or "")]
            bits = [b for b in bits if b]
            if bits:
                text += f" ({', '.join(bits)})"
        out.append(text)
    return out
