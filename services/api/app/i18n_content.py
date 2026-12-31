"""Saved text, shown in the reader's language (translation plan, PR 4).

Some text is saved with the plan: the decision trace (`Why.text`), exercise names on a
workout. It was written once, in English, but the reader may read the app in another
language, or change it later. So what is shown is worked out when it is read:

* a `Why` is the rule's plain text (`rules.json` `why`) with the athlete's facts filled in.
  Its translation is in the catalog (context "rulebook", `python -m app.i18n_catalog`).
  A Why whose text no rule template gives (written by hand) is shown as saved;
* an exercise name comes from `locales/<lang>/exercises.json` (`{id: {"name", "steps",
  "cue", "mistake"}}`), by the exercise's id; an exercise without one keeps its saved name.

Only what is sent to the reader changes: the saved copy stays as written (the store
serializes with `STORE`, see `app.data.repository_sql`).
"""

from __future__ import annotations

import json
import re
from datetime import date as date_
from functools import cache
from typing import TYPE_CHECKING, Any

from app import i18n

if TYPE_CHECKING:
    from pydantic import SerializationInfo

    from app.models.plan import Why

#: Serialization context the store passes: keep saved text as written.
STORE = {"store": True}


def for_reader(info: SerializationInfo | None) -> bool:
    """Is this serialization for someone to read (not for the store)?"""
    ctx = info.context if info is not None else None
    return not (isinstance(ctx, dict) and ctx.get("store"))


# ------------------------------------------------------------------------------ the trace


def _show(value: Any) -> str:
    if isinstance(value, float) and value.is_integer():
        return str(int(value))
    return str(value)


def _fill(template: str, facts: dict[str, Any]) -> str | None:
    try:
        from app.rulebook import shown

        return template.format(**shown(facts))
    except (KeyError, IndexError, ValueError):
        return None


_REPS = re.compile(r"^(\d+(?:\.\d+)?) reps?$")
#: A decimal number saved as text (a weight in a trace saved as "52.5").
_DECIMAL = re.compile(r"^\d+\.\d+$")
_DAYS = re.compile(r"^[A-Z][a-z]+day(, [A-Z][a-z]+day)*( and [A-Z][a-z]+day)?$")


#: Stretching practices an athlete may already have (mobility.stretches.v1
#: own_practice_words), as a fact in a trace line.
PRACTICES = {
    "yoga": i18n.N_("yoga"), "Pilates": i18n.N_("Pilates"), "stretching": i18n.N_("stretching"),
    "mobility work": i18n.N_("mobility work"), "tai chi": i18n.N_("tai chi"),
    "qi gong": i18n.N_("qi gong"),
}


def _fact(value: Any) -> Any:
    """A fact as the reader reads it: "2 reps", weekdays ("Monday, Thursday and Friday")."""
    if not isinstance(value, str) or i18n.current() == i18n.SOURCE:
        return value
    if value in PRACTICES:
        return i18n._(PRACTICES[value])
    if _DECIMAL.match(value):
        return i18n.number(float(value))
    if m := _REPS.match(value):
        n = float(m.group(1))
        return i18n.ngettext("{reps} rep", "{reps} reps", int(n) if n.is_integer() else 2, reps=m.group(1))
    if _DAYS.match(value):
        return i18n.join_and([i18n.day_name(d) for d in re.split(r", | and ", value)])
    return value


def why_text(w: Why) -> str:
    """`w`'s text in the current language (its saved text when no rule template gives it)."""
    from app import rulebook

    try:
        rule = rulebook.get().rule(w.rule)
    except KeyError:
        return w.text
    templates = rule.why if isinstance(rule.why, dict) else {"default": rule.why} if rule.why else {}
    if w.variant is not None:
        names = [w.variant if w.variant in templates else "default"]
        names = [n for n in names if n in templates]
    else:
        # Saved before the variant was kept: the one whose English is the saved text.
        with i18n.use(i18n.SOURCE):  # the saved text is English
            names = [n for n, t in templates.items() if _fill(t, w.facts) == w.text]
    if not names:
        return w.text
    template = templates[names[0]]
    shown = _fill(i18n.pgettext("rulebook", template), {k: _fact(v) for k, v in rulebook.bare_reserve(w.facts).items()})
    return shown if shown is not None else w.text


# ------------------------------------------------------------------------------ exercises


@cache
def _exercises(locale: str) -> dict[str, dict[str, Any]]:
    path = i18n.LOCALES_DIR / locale / "exercises.json"
    if locale == i18n.SOURCE or not path.exists():
        return {}
    return json.loads(path.read_text(encoding="utf-8"))


def exercise(exercise_id: str | None) -> dict[str, Any]:
    """The current language's text for an exercise ({} when it has none)."""
    if not exercise_id:
        return {}
    return _exercises(i18n.current()).get(exercise_id, {})


def exercise_name(exercise_id: str | None, saved: str) -> str:
    """An exercise's name in the current language, else the name it was saved with (today's,
    when the exercise was renamed since)."""
    from app.data.exercise_db import current_name

    return exercise(exercise_id).get("name") or current_name(saved)


#: The equipment a name spells out, which nobody says aloud, per language.
_EQUIPMENT = {
    "en": r"(?:^|(?<=\s))(?:barbell|dumbbell|db|cable|kettlebell|bodyweight)\s",
    "fr": r" (?:à la barre|aux haltères|à l’haltère|à la poulie|au kettlebell|à la machine"
          r"|au poids du corps)$",
    "de": r" (?:mit (?:der )?(?:Langhantel|Kurzhanteln?|Kettlebell)|am Kabelzug"
          r"|an der Maschine|mit Körpergewicht)$",
    "it": r" (?:con (?:bilanciere|manubrio?|kettlebell)|a[il] cav[oi]|alla macchina"
          r"|a corpo libero)$",
}
#: Words of the English names that keep their capital in a sentence.
_CAPITALS = {"Arnold", "Bradford", "Bulgarian", "Cuban", "Frankenstein", "Jefferson", "Pallof", "Romanian",
             "Russian", "Smith", "Svend", "Tate", "Turkish", "Zercher", "Zottman"}


def everyday_name(exercise_id: str | None, saved: str) -> str:
    """An exercise as someone says it mid-sentence: "rear lunge" for "Dumbbell Rear Lunge",
    « squat arrière » for « Squat arrière à la barre ». The equipment stays when only one word
    would be left ("dumbbell row")."""
    full = re.split(r",| - | \(", exercise_name(exercise_id, saved))[0].strip()
    lang = i18n.current()
    short = re.sub(_EQUIPMENT[lang], "", full, flags=re.IGNORECASE).strip()
    name = short if " " in short else full
    if lang == "de":  # nouns keep their capital
        return name
    words = name.split(" ")
    lowered = words if lang == "en" else words[:1]
    return " ".join([w if w in _CAPITALS or re.match(r"\w-?[A-Z]", w) else w.lower()
                     for w in lowered] + words[len(lowered):])


# ------------------------------------------------------------------------------ vocabulary

#: A session's focus key ("upper_body") as the reader reads it.
_FOCUS = {
    "full_body": i18n.N_("full body"),
    "upper_body": i18n.N_("upper body"),
    "lower_body": i18n.N_("lower body"),
    "upper": i18n.N_("upper body"),
    "lower": i18n.N_("lower body"),
    "push": i18n.N_("push"),
    "pull": i18n.N_("pull"),
    "legs": i18n.N_("legs"),
    "cardio": i18n.N_("cardio"),
    "mobility": i18n.N_("mobility"),
    "loosen_up": i18n.N_("loosen up"),
    "logged_workout": i18n.N_("logged workout"),
    "session": i18n.N_("workout"),
}

#: The catalog's muscle names (packages/exercise-db).
_MUSCLE = {
    "abdominals": i18n.N_("abs"),
    "abductors": i18n.N_("abductors"),
    "adductors": i18n.N_("adductors"),
    "biceps": i18n.N_("biceps"),
    "calves": i18n.N_("calves"),
    "chest": i18n.N_("chest"),
    "forearms": i18n.N_("forearms"),
    "glutes": i18n.N_("glutes"),
    "hamstrings": i18n.N_("hamstrings"),
    "hip flexors": i18n.N_("hip flexors"),
    "lats": i18n.N_("lats"),
    "lower back": i18n.N_("lower back"),
    "middle back": i18n.N_("middle back"),
    "neck": i18n.N_("neck"),
    "obliques": i18n.N_("obliques"),
    "quadriceps": i18n.N_("quads"),
    "shoulders": i18n.N_("shoulders"),
    "traps": i18n.N_("traps"),
    "triceps": i18n.N_("triceps"),
}


def focus_name(focus: str | None) -> str:
    """'upper body' for "upper_body" (a logged session's " (done …)" tail dropped)."""
    key = (focus or "session").split(" (done")[0].strip()
    shown = _FOCUS.get(key.lower())
    return i18n._(shown) if shown else key.replace("_", " ")


def muscle_name(muscle: str) -> str:
    shown = _MUSCLE.get(muscle.lower())
    return i18n._(shown) if shown else muscle


#: Muscles someone may feel working but shouldn't aim for: a squat's lower back is a
#: helper, and feeling it there is a sign of form slipping, not of the exercise working.
_NOT_TO_FEEL = {"lower back", "neck"}


def _felt(muscle: str) -> str | None:
    """Where a muscle is, in words anyone knows ("the back of your thighs")."""
    # Spelled out so the catalog lists each one.
    return {
        "abdominals": i18n.pgettext("feel it in", "your stomach"),
        "abductors": i18n.pgettext("feel it in", "the outside of your hips"),
        "adductors": i18n.pgettext("feel it in", "your inner thighs"),
        "biceps": i18n.pgettext("feel it in", "the front of your upper arms"),
        "calves": i18n.pgettext("feel it in", "your calves"),
        "chest": i18n.pgettext("feel it in", "your chest"),
        "forearms": i18n.pgettext("feel it in", "your forearms"),
        "glutes": i18n.pgettext("feel it in", "your glutes"),
        "hamstrings": i18n.pgettext("feel it in", "the back of your thighs"),
        "hip flexors": i18n.pgettext("feel it in", "the front of your hips"),
        "lats": i18n.pgettext("feel it in", "the sides of your back"),
        "lower back": i18n.pgettext("feel it in", "your lower back"),
        "middle back": i18n.pgettext("feel it in", "the middle of your back"),
        "neck": i18n.pgettext("feel it in", "your neck"),
        "obliques": i18n.pgettext("feel it in", "the sides of your waist"),
        "quadriceps": i18n.pgettext("feel it in", "the front of your thighs"),
        "shoulders": i18n.pgettext("feel it in", "your shoulders"),
        "traps": i18n.pgettext("feel it in", "the top of your shoulders"),
        "triceps": i18n.pgettext("feel it in", "the back of your upper arms"),
    }.get(muscle.lower())


def feel_it_in(primary: list[str], secondary: list[str]) -> str | None:
    """Where the reader should feel an exercise working, from the muscles the catalog
    lists: "the front of your thighs, and a little in your glutes and the back of your
    thighs". The main muscles first, then at most two helpers; None when it lists none."""
    main = list(dict.fromkeys(filter(None, map(_felt, primary))))
    also = [m for m in dict.fromkeys(_felt(s) for s in secondary
                                     if s.lower() not in _NOT_TO_FEEL and s not in primary)
            if m and m not in main][:2]
    if not main:
        return None
    if not also:
        return i18n.join_and(main)
    return i18n.pgettext("feel it in", "{main}, and a little in {also}",
                         main=i18n.join_and(main), also=i18n.join_and(also))


def grip(key: str | None) -> str | None:
    """Which way the palms face, from the catalog's grip (packages/exercise-db/grips.py)."""
    # Spelled out so the catalog lists each one.
    return {
        "over_away": i18n.pgettext("grip", "Overhand, palms facing away from you."),
        "over_legs": i18n.pgettext("grip", "Overhand, palms facing your legs."),
        "over_down": i18n.pgettext("grip", "Overhand, palms facing down."),
        "over_feet": i18n.pgettext("grip", "Overhand, palms facing your feet."),
        "over_back": i18n.pgettext("grip", "Overhand, palms facing back."),
        "under_you": i18n.pgettext("grip", "Underhand, palms facing you."),
        "under_up": i18n.pgettext("grip", "Underhand, palms facing up."),
        "under_forward": i18n.pgettext("grip", "Underhand, palms facing forward."),
        "under_head": i18n.pgettext("grip", "Underhand, palms facing your head."),
        "mixed": i18n.pgettext("grip", "One palm facing you, the other facing away."),
        "palms_together": i18n.pgettext("grip", "Palms facing each other."),
        "palms_in": i18n.pgettext("grip", "Palms facing your body."),
        "palms_side": i18n.pgettext("grip", "Palms facing your body, then down as your arms come up."),
        "palms_forward": i18n.pgettext("grip", "Palms facing forward."),
        "palms_feet": i18n.pgettext("grip", "Palms facing your feet."),
        "palms_legs": i18n.pgettext("grip", "Palms facing your legs."),
        "palms_down": i18n.pgettext("grip", "Palms facing down."),
        "palms_up": i18n.pgettext("grip", "Palms facing up."),
        "palms_curl": i18n.pgettext("grip", "Palms facing forward, then up as you curl."),
        "palm_in": i18n.pgettext("grip", "Palm facing your body."),
        "palm_side": i18n.pgettext("grip", "Palm facing your body, then down as your arm comes up."),
        "palm_forward": i18n.pgettext("grip", "Palm facing forward."),
        "palm_feet": i18n.pgettext("grip", "Palm facing your feet."),
        "palm_head": i18n.pgettext("grip", "Palm facing your head."),
        "palm_legs": i18n.pgettext("grip", "Palm facing your legs."),
        "palm_you": i18n.pgettext("grip", "Palm facing you."),
        "palm_down": i18n.pgettext("grip", "Palm facing down."),
        "palm_up": i18n.pgettext("grip", "Palm facing up."),
        "turn_forward": i18n.pgettext("grip", "Palms facing you at the bottom, facing forward at the top."),
        "turn_forward_one": i18n.pgettext("grip", "Palm facing you at the bottom, facing forward at the top."),
        "turn_down": i18n.pgettext("grip", "Palms up on the way up, palms down on the way down."),
        "turn_down_one": i18n.pgettext("grip", "Palm up on the way up, palm down on the way down."),
        "turn_over": i18n.pgettext("grip", "Palm facing up, then turned down."),
        "turn_up": i18n.pgettext("grip", "Palm facing down, then turned up."),
        "turn_together": i18n.pgettext("grip", "Palms facing each other, turned towards you as your hands meet."),
    }.get(key or "")


def short_date(d: date_) -> str:
    """'Wed 3 Dec' in the current language ('mer. 3 déc.')."""
    day = (i18n.pgettext("weekday short", "Mon"), i18n.pgettext("weekday short", "Tue"),
           i18n.pgettext("weekday short", "Wed"), i18n.pgettext("weekday short", "Thu"),
           i18n.pgettext("weekday short", "Fri"), i18n.pgettext("weekday short", "Sat"),
           i18n.pgettext("weekday short", "Sun"))[d.weekday()]
    month = (i18n.pgettext("month short", "Jan"), i18n.pgettext("month short", "Feb"),
             i18n.pgettext("month short", "Mar"), i18n.pgettext("month short", "Apr"),
             i18n.pgettext("month short", "May"), i18n.pgettext("month short", "Jun"),
             i18n.pgettext("month short", "Jul"), i18n.pgettext("month short", "Aug"),
             i18n.pgettext("month short", "Sep"), i18n.pgettext("month short", "Oct"),
             i18n.pgettext("month short", "Nov"), i18n.pgettext("month short", "Dec"))[d.month - 1]
    return i18n.pgettext("short date", "{weekday} {day} {month}", weekday=day, day=d.day, month=month)
