"""Away mode: a few days somewhere else, still training, with whatever is there.

The holidays at family with no equipment, a work trip with a hotel gym, a week at a rented
flat with two dumbbells: the plan keeps its days, its focus and its sets, and only the
exercises change to ones that work with what is there. On the first day back the usual
workouts are simply the next ones: nothing to undo.

An away stretch is a `PlannedEvent` with `equipment` set (what they will have; `body only`
for nothing at all). It is a fact, saved straight away like any event; what it does to the
workouts is the event's one option (`options`), a `set_exercises` change on every open
workout in those days, saved and undone like every coach change. The workouts as they were
are kept on the event (`originals`), so taking the event off puts them back
(`restore_ops`), as long as a workout still has the away exercises.

The choice of each replacement is the planner's (`planner.alternatives_for`): the same
job (same main muscle, push for push), inside the athlete's level, injuries and dislikes, with the away
equipment instead of theirs. When nothing of the same kind fits (an isolation curl with
only body weight), any exercise of the same movement that fits takes it; when nothing
fits at all, the exercise is left out for those days. Weights don't carry across
equipment, so a replacement starts without one.
"""

from __future__ import annotations

import re
import unicodedata
from datetime import date

from app import clock, i18n, i18n_content
from app.coach import novelty, planner, safety
from app.data.exercise_db import ExerciseCatalog, fits
from app.data.repository import Repository
from app.models import DiffOp, DiffOpType, Plan, PlannedEvent, Prescription, SessionStatus

BODY_ONLY = "body only"

#: What the athlete can say they'll have, as equipment kinds the catalog knows.
KITS: dict[str, tuple[str, ...]] = {
    "nothing": (BODY_ONLY,),
    "dumbbells": ("dumbbell",),
    "bands": ("bands",),
    "hotel_gym": ("dumbbell", "bench"),
    "kettlebell": ("kettlebell",),
    "full_gym": ("barbell", "dumbbell", "kettlebell", "machine", "cable", "bench",
                 "pull-up bar"),
}

#: Words the coach (or a typed answer) may use for each kit.
_KIT_WORDS: dict[str, tuple[str, ...]] = {
    "nothing": ("nothing", "none", "no equipment", "bodyweight", "body weight", "body only",
                "rien", "sans matériel", "poids du corps",
                "nichts", "ohne ausrüstung", "ohne geräte", "eigengewicht", "körpergewicht",
                "niente", "senza attrezzi", "senza attrezzatura", "corpo libero"),
    "dumbbells": ("dumbbell", "haltère", "haltere", "hantel", "manubri"),
    "bands": ("band", "élastique", "elastique", "elastic"),
    "hotel_gym": ("hotel", "hôtel"),
    "kettlebell": ("kettlebell",),
    "full_gym": ("gym", "salle", "fitnessstudio", "palestra"),
}


def equipment_for(kit: str | list[str] | None) -> list[str]:
    """Equipment kinds for a kit name ('nothing', 'hotel_gym'), a list of kinds, or words
    ('a pair of dumbbells'). Unknown words mean body weight only: the safe guess."""
    if isinstance(kit, list):
        kinds = [k for k in (str(x).strip().lower() for x in kit) if k]
        named = [k for k in kinds if k in KITS]
        out = [e for k in named for e in KITS[k]] + [k for k in kinds if k not in KITS]
        return sorted(set(out)) or [BODY_ONLY]
    text = (kit or "").strip().lower()
    if text in KITS:
        return list(KITS[text])
    for key in ("hotel_gym", "nothing", "dumbbells", "bands", "kettlebell", "full_gym"):
        if any(w in text for w in _KIT_WORDS[key]):
            return list(KITS[key])
    return [BODY_ONLY]


def kit_named(kit: str, words: str) -> bool:
    """Whether the athlete's own `words` name the kit the coach picked (or any kit, for an
    empty pick). Equipment is never assumed: "limited equipment" names none."""
    text = (words or "").lower()
    key = kit.strip().lower() if kit.strip().lower() in KITS else next(
        (k for k, ws in _KIT_WORDS.items() if any(w in kit.lower() for w in ws)), None)
    keys = [key] if key else list(_KIT_WORDS)
    return any(w in text for k in keys for w in _KIT_WORDS[k])


_EQUIPMENT_TALK = ("equipment", "kit", "gear", "materiel", "dumbbell", "haltere", "band",
                   "elastique", "kettlebell", "hotel gym", "gym", "salle de sport",
                   "bodyweight", "body weight", "poids du corps", "ausrustung", "gerate",
                   "hantel", "kurzhantel", "fitnessstudio", "eigengewicht", "korpergewicht",
                   "attrezz", "manubri", "elastic", "palestra", "corpo libero")
#: Words saying they want their workouts kept going while away ("can you adapt my
#: workouts?", "keep training", « adapter mes séances »).
_KEEP_TRAINING = re.compile(
    r"\b(?:adapt|adjust|change|fit|rework)\w*\s+(?:my\s+|the\s+)?(?:workouts?|training|sessions?)"
    r"|\b(?:keep|still|continue)\s+(?:on\s+)?(?:training|working out|to train|train)"
    r"|\btrain\s+(?:there|while)"
    r"|\badapt\w*\s+(?:mes\s+|les\s+)?(?:seances|entrainements?)"
    r"|\bcontinuer\s+(?:a\s+)?(?:m['’]?\s*)?entrain|\bgarder\s+le\s+rythme"
    r"|\b(?:workouts?|training|trainings)\s+(?:\S+\s+){0,2}?(?:anpassen|umbauen|umplanen)"
    r"|\b(?:weiter\s+)?trainieren\s+(?:dort|vor ort|im urlaub|unterwegs)|\bweiter\s*trainieren"
    r"|\bdranbleiben"
    r"|\badatt\w*\s+(?:i\s+(?:miei\s+)?|gli\s+)?allenamenti"
    r"|\bcontinuare\s+ad?\s+allenarmi|\ballenarmi\s+(?:li|la|in vacanza|in viaggio)"
    r"|\bnon\s+perdere\s+il\s+ritmo")
_NO_TRAINING = re.compile(
    r"\b(?:can['’]?t|cannot|won['’]?t|will not|unable to|not going to|no)\s+"
    r"(?:be able to\s+)?(?:train|training|work ?out|exercise|sport)"
    r"|\bpas\s+(?:pouvoir\s+|m['’]?\s*)?(?:m['’]?\s*)?entrain|\bpas\s+d['’]?\s*entrainement"
    r"|\bpas\s+de\s+sport"
    r"|\b(?:kann|konnen|werde)\s+(?:\S+\s+){0,3}?(?:nicht|kaum)\s+(?:\S+\s+){0,2}?trainieren"
    r"|\bkein(?:e|en)?\s+(?:training|sport|workouts?)\b"
    r"|\bnon\s+(?:\S+\s+){0,2}?(?:potro|posso|riusciro|riesco)\s+(?:\S+\s+){0,1}?allenarmi"
    r"|\bniente\s+(?:allenamenti|allenamento|sport|palestra)\b")


def trains_there(words: str) -> bool:
    """Whether the athlete's words say they'll train while away: they talk about the
    equipment they'll have ("very limited equipment", "only dumbbells") or ask to keep their
    workouts going ("can you adapt my workouts?"), and don't say they can't train. A stretch the coach read as "can't train" is then away mode instead."""
    text = "".join(c for c in unicodedata.normalize("NFKD", (words or "").lower())
                   if not unicodedata.combining(c))
    return ((any(re.search(rf"\b{re.escape(w)}", text) for w in _EQUIPMENT_TALK)
             or _KEEP_TRAINING.search(text) is not None)
            and _NO_TRAINING.search(text) is None)


def says_no_training(words: str) -> bool:
    """Whether the athlete's words say they can't train ("I can't work out on the 19th",
    « je ne pourrai pas m'entraîner »)."""
    text = "".join(c for c in unicodedata.normalize("NFKD", (words or "").lower())
                   if not unicodedata.combining(c))
    return _NO_TRAINING.search(text) is not None


#: What the athlete can tap when they didn't say what they'll have (kit, label).
KIT_CHOICES = ("nothing", "dumbbells", "bands", "hotel_gym")


def is_away(event: PlannedEvent) -> bool:
    return event.equipment is not None and not event.unavailable


def _open_sessions(plan: Plan, event: PlannedEvent, today: date):
    return [s for s in plan.all_sessions()
            if event.covers(s.date) and s.date >= today
            and s.status in (SessionStatus.planned, SessionStatus.synced)]


_NOT_A_STAND_IN = frozenset({"cardio", "plyometrics", "stretching", "mobility", "warm_up"})
#: Loaded work: a stand-in for one of these is one of these too (never a stretch).
_LOADED = frozenset({"strength", "powerlifting", "olympic weightlifting", "strongman"})
_FAMILIES = (frozenset({"horizontal_pull", "vertical_pull"}),
             frozenset({"horizontal_push", "vertical_push"}),
             frozenset({"squat", "lunge"}))


def _family(ex) -> frozenset[str]:
    pattern = getattr(ex.movement_pattern, "value", ex.movement_pattern)
    return next((f for f in _FAMILIES if pattern in f), frozenset({str(pattern)}))


def _replacement(presc: Prescription, catalog: ExerciseCatalog, equipment: list[str],
                 constraints, history: novelty.History, taken: set[str],
                 present: frozenset[str] = frozenset()):
    """(the stand-in, needed): an exercise for `equipment` that works the same muscles,
    at the athlete's level and inside their limits: the same movement first, then the
    same kind (a big lift for a big lift), the step closest to their level, one they
    know, and never a second lift for a main movement the workout already has (`present`)
    (rule change.balanced_patterns.v1). None when nothing fits."""
    ex = catalog.get(presc.exercise_id)
    if ex is None or fits(ex, equipment):
        return ex, False
    shared = set(ex.primary_muscles or [])
    pool = [c for c in catalog.available(equipment)
            if c.id not in taken and c.id != ex.id and c.primary_muscles
            and shared & set(c.primary_muscles) and c.category not in _NOT_A_STAND_IN
            and (ex.category not in _LOADED or c.category in _LOADED)
            and constraints.allows(c)
            and (constraints.familiar(c) or history.offerable(c))]

    def key(c):
        v = constraints.verdict(c)
        gap = abs(v.gap) if v.placed else 0
        pattern = getattr(c.movement_pattern, "value", c.movement_pattern)
        doubles = pattern in present and pattern in safety.MAIN_PATTERNS and (
            c.movement_pattern != ex.movement_pattern)
        return (doubles, c.movement_pattern != ex.movement_pattern, _family(c) != _family(ex),
                constraints.below_level(c), (c.mechanic == "isolation") != (
                    ex.mechanic == "isolation"),
                gap, -len(shared & set(c.primary_muscles)), not constraints.familiar(c),
                planner._selection_rank(c), c.name)

    pool.sort(key=key)
    if pool and key(pool[0])[0]:
        # Only a second lift for a main movement the workout already has fits: none, so
        # its sets go to an exercise already there (adapt_session) rather than the
        # workout ending with two of one movement and none of another
        # (change.balanced_patterns.v1).
        return None, True
    return (pool[0] if pool else None), True


def adapt_session(session, catalog: ExerciseCatalog, equipment: list[str], user, inputs,
                  history: novelty.History, *, rationale: str
                  ) -> list[Prescription] | None:
    """The session's exercises for `equipment`, or None when every one already fits."""
    taken = {p.exercise_id for p in session.prescriptions}
    away_user = user.model_copy(update={"equipment": list(equipment)})
    constraints = planner._constraints_for(away_user, inputs, history)
    out: list[Prescription] = []
    changed = False
    for i, p in enumerate(session.prescriptions):
        present = frozenset(
            str(getattr(e.movement_pattern, "value", e.movement_pattern))
            for q in [*out, *session.prescriptions[i + 1:]]
            if (e := catalog.get(q.exercise_id)) is not None)
        new, needed = _replacement(p, catalog, equipment, constraints, history, taken, present)
        if not needed:
            out.append(p.model_copy(deep=True))
            continue
        changed = True
        if new is None:
            # Nothing else fits: its sets go to an exercise already in the workout that
            # works the same muscles, so the week keeps its work; else it's left out.
            old = catalog.get(p.exercise_id)
            muscles = set(old.primary_muscles or []) if old else set()

            def _hosts(q: Prescription, old=old, muscles=muscles) -> bool:
                c = catalog.get(q.exercise_id)
                return c is not None and old is not None and (
                    bool(muscles & set(c.primary_muscles or []))
                    or _family(c) == _family(old))

            host = next((q for q in out if q.stands_for and _hosts(q)
                         and q.sets + p.sets <= safety.MAX_SETS_PER_SESSION), None)
            if host is not None:
                host.sets += p.sets
                for ex_id, sets in (p.stands_for or {p.exercise_id: p.sets}).items():
                    host.stands_for[ex_id] = host.stands_for.get(ex_id, 0) + sets
            continue
        taken.add(new.id)
        q = p.model_copy(deep=True, update={
            "exercise_id": new.id, "display_name": new.name, "notes": rationale,
            "start_kg": None, "start_from": None, "easier": None, "harder": None,
            "actuals": [], "replaced_actuals": [], "stands_for": dict(p.stands_for) or {p.exercise_id: p.sets},
        })
        out.append(q)
    if not changed or not out:
        return None
    return out


def kit_words(equipment: list[str]) -> str:
    """'with no equipment' / 'with dumbbells' / 'at a hotel gym': how the kit reads after
    a verb."""
    have = set(equipment)
    if have == {BODY_ONLY}:
        return i18n._("with no equipment")
    if have == set(KITS["full_gym"]):
        return i18n._("at a gym")
    if have == set(KITS["hotel_gym"]):
        return i18n._("at a hotel gym")
    if have == set(KITS["dumbbells"]):
        return i18n._("with dumbbells")
    if have == set(KITS["bands"]):
        return i18n._("with resistance bands")
    return i18n._("with what you'll have")


def options(repo: Repository, catalog: ExerciseCatalog, plan: Plan, event: PlannedEvent, *,
            today: date | None = None):
    """The away stretch's one option: every open workout in those days with exercises
    for the away equipment. Also records on `event.originals` what each changed workout
    was (the caller saves the event)."""
    from app.coach import adaptation
    from app.coach.profile import ProfileService
    from app.coach.rescheduler import Option, OptionScore, Reschedule, changed_workouts
    from app.models import PlanDiff

    today = today or clock.today()
    equipment = list(event.equipment or [BODY_ONLY])
    user = repo.get_user_model(plan.user_id)
    others = [p for p in repo.list_plans(plan.user_id) if p.id != plan.id]
    history = novelty.history_for(others, user, catalog)
    inputs = ProfileService(repo).get_planning_inputs(plan.user_id)
    kit = kit_words(equipment)
    rationale = i18n._("Away, {kit}.", kit=kit)
    ops: list[DiffOp] = []
    summary: list[str] = []
    planned = 0
    for s in _open_sessions(plan, event, today):
        planned += sum(p.sets for p in s.prescriptions)
        new = adapt_session(s, catalog, equipment, user, inputs, history,
                            rationale=rationale)
        if new is None:
            continue
        event.originals.setdefault(s.id, [p.model_copy(deep=True) for p in s.prescriptions])
        ops.append(DiffOp(op=DiffOpType.set_exercises, session_id=s.id,
                          new_prescriptions=new, rationale=rationale))
        names = ", ".join(i18n_content.exercise_name(p.exercise_id, p.display_name)
                          for p in new[:3])
        summary.append(i18n._("{day}: {names}", day=i18n.day_name(s.date), names=names))
    out = Reschedule(event=event)
    if not ops:
        out.fits = True
        out.note = i18n._("Your workouts in those days already work {kit}.", kit=kit)
        return out
    kept = sum(p.sets for op in ops for p in op.new_prescriptions or [])
    out.rationale = rationale
    out.note = i18n._("Your workouts in those days now work {kit}. The usual ones are back "
                      "after.", kit=kit)
    tried = adaptation.validate_and_apply(plan, PlanDiff(ops=ops), catalog, today=today)
    if not tried.applied:
        # Alpeak's own picks follow its own rules: each workout that can't take its away
        # version within them is dropped instead, so the card always applies.
        kept_ops: list[DiffOp] = []
        for op in ops:
            trial = adaptation.validate_and_apply(plan, PlanDiff(ops=[*kept_ops, op]), catalog,
                                                  today=today)
            kept_ops.append(op if trial.applied else DiffOp(
                op=DiffOpType.set_session_status, session_id=op.session_id,
                new_status="skipped", rationale=rationale))
        ops = kept_ops
        tried = adaptation.validate_and_apply(plan, PlanDiff(ops=ops), catalog, today=today)
    out.options = [Option(
        kind="away", label=i18n._("Workouts {kit}", kit=kit), summary=summary, ops=ops,
        changes=changed_workouts(tried.plan, ops) if tried.applied else [],
        recommended=True,
        score=OptionScore(total=1.0, volume_kept=(kept / planned) if planned else 1.0,
                          sets_kept=kept, sets_planned=planned, close_sets=0.0, same_day=0,
                          moved=0, days_shifted=0, skipped=0, eased=0),
    )]
    return out


def restore_ops(plan: Plan, event: PlannedEvent, *, today: date | None = None
                ) -> list[DiffOp]:
    """Put back the workouts the away stretch changed, where they still have the away
    exercises and are still to do."""
    today = today or clock.today()
    ops: list[DiffOp] = []
    by_id = {s.id: s for s in plan.all_sessions()}
    for sid, original in event.originals.items():
        s = by_id.get(sid)
        if s is None or s.date < today or s.status not in (SessionStatus.planned,
                                                           SessionStatus.synced):
            continue
        if ([(p.exercise_id, p.sets) for p in s.prescriptions]
                == [(p.exercise_id, p.sets) for p in original]):
            continue
        ops.append(DiffOp(op=DiffOpType.set_exercises, session_id=sid,
                          new_prescriptions=[p.model_copy(deep=True) for p in original],
                          rationale=i18n._("Back to your usual workout.")))
    return ops
