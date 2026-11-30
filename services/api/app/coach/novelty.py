"""Novelty budget (DESIGN.md §10): new exercises come in at block boundaries, on a budget.

A new block keeps what the athlete did last block (a lift held for a block is what lets
progress show) and brings in a new exercise only for a reason:

- a **stalled** lift (no new best in its last 3 exposures) gets a variation of the same
  pattern, main lifts included;
- an accessory run for long enough (2 blocks at moderate novelty, 1 at high) rotates to a
  fresh angle on the same pattern; main lifts never rotate for that;
- a slot nothing the athlete knows can fill (an undertrained pattern, new equipment, a
  stretch) gets a fresh pick, which the plan needs anyway and so is outside the budget.

The budget (coaching style novelty: low 0, moderate 2, high 3) caps the chosen changes. A
candidate sits within the athlete's rung and respects their equipment tiers (the planner's
`_Constraints.allows`). Every new exercise carries its reason in the decision trace and is
listed on the block for the block-start card, where the athlete keeps or vetoes it. A veto
swaps it back and is remembered: that exercise is never offered as new again, and three
vetoes in one family is a revealed dislike of new exercises there.

This module reads history (previous blocks, logged actuals, vetoes); the picking itself is
the planner's (`planner._novelty_swaps`), the swap back goes through the plan's diff path.
"""

from __future__ import annotations

from collections import Counter, defaultdict
from collections.abc import Iterable, Mapping
from dataclasses import dataclass, field
from datetime import date

from app import i18n, i18n_content, rulebook
from app.coach import capability
from app.coach.extractors import E1RMExtractor
from app.data.exercise_db import ExerciseCatalog
from app.data.repository import Repository
from app.models import Exercise, Plan, Prescription, SessionStatus, UserModel

BOOK = rulebook.get()
_BUDGET = BOOK.rule("novelty.budget.v1")
_STALLED = BOOK.rule("novelty.stalled.v1")
_VETO = BOOK.rule("novelty.veto.v1")

#: How many earlier blocks count as the athlete's recent history.
HISTORY_BLOCKS = 3
#: Exposures without a new best that make a lift stalled.
STALL_EXPOSURES = int(_STALLED["exposures"])
#: Vetoes in one family that make a revealed dislike of new exercises there.
DISLIKE_AFTER = int(_VETO["dislike_after"])


def budget(appetite: str | None) -> int:
    """New exercises a block may bring in by choice, from the coaching style novelty."""
    return int(_BUDGET["budget"].get(appetite or "moderate", _BUDGET["budget"]["moderate"]))


def stale_blocks(appetite: str | None) -> int | None:
    """Blocks an accessory runs before it rotates (None: never by choice)."""
    n = _BUDGET["stale_blocks"].get(appetite or "moderate")
    return int(n) if n else None


def family_of(ex: Exercise) -> str:
    """The family a veto counts in: its capability ladder, else its movement pattern."""
    placed = capability.place(ex)
    if placed is not None:
        return placed.family.key
    return ex.movement_pattern.value if ex.movement_pattern else "other"


def family_words(family: str) -> str:
    words = {"lunge": i18n.N_("single-leg"), "horizontal_push": i18n.N_("pressing"),
             "horizontal_pull": i18n.N_("rowing"), "vertical_pull": i18n.N_("pull-up"),
             "vertical_push": i18n.N_("overhead pressing"),
             "isolation": i18n.N_("smaller-muscle")}.get(family)
    return i18n._(words) if words else family.replace("_", " ")


@dataclass(frozen=True)
class History:
    """What the athlete already knows, for the next block's picks."""

    # Exercises in the latest earlier block (the continuity set).
    previous: frozenset[str] = frozenset()
    # "<session slot>:<pattern>" -> the exercise that filled it last block (week 1), so a
    # slot keeps its own lift rather than one from another day.
    slots: Mapping[str, str] = field(default_factory=dict)
    # Exercises they've seen last block or actually done in the recent blocks.
    familiar: frozenset[str] = frozenset()
    # Exercise -> consecutive recent blocks they trained it in (newest first).
    trained_blocks: Mapping[str, int] = field(default_factory=dict)
    # Exercise -> exposures since its last new best (only lifts that stalled).
    stalled: Mapping[str, int] = field(default_factory=dict)
    vetoed: frozenset[str] = frozenset()
    disliked_families: frozenset[str] = frozenset()

    @property
    def known(self) -> bool:
        """There is a history to be new against (a first block for someone with nothing
        logged is all new, and the card would only be noise)."""
        return bool(self.familiar)

    def offerable(self, ex: Exercise) -> bool:
        """May `ex` come in as a new exercise?"""
        return ex.id not in self.vetoed and family_of(ex) not in self.disliked_families


def _score(p: Prescription) -> float | None:
    """The best set of one exposure: e1RM when loaded, else reps (or seconds held)."""
    best: float | None = None
    for a in p.actuals:
        if a.weight_kg and a.reps:
            s = E1RMExtractor.estimate_1rm(a.reps, a.weight_kg)
        else:
            s = float(a.reps or a.duration_seconds or 0) or None
        if s is not None and (best is None or s > best):
            best = s
    return best


def _trained(plan: Plan) -> bool:
    return any(s.status == SessionStatus.done or any(p.actuals for p in s.prescriptions)
               for s in plan.all_sessions())


def _done_ids(plan: Plan) -> set[str]:
    return {p.exercise_id for s in plan.all_sessions() for p in s.prescriptions
            if p.actuals or s.status == SessionStatus.done}


def stalled_ids(plans: Iterable[Plan], exposures: int = STALL_EXPOSURES) -> dict[str, int]:
    """Lifts with no new best in their last `exposures` logged sessions: exercise -> how
    many sessions since its last new best (the first session sets the best to beat)."""
    seen: dict[str, list[tuple[date, float]]] = defaultdict(list)
    for plan in plans:
        for s in plan.all_sessions():
            for p in s.prescriptions:
                score = _score(p)
                if score is not None:
                    seen[p.exercise_id].append((s.date, score))
    out: dict[str, int] = {}
    for ex_id, rows in seen.items():
        rows.sort()
        last_best, top = 0, rows[0][1]
        for i, (_, v) in enumerate(rows):
            if v > top:
                last_best, top = i, v
        since = len(rows) - 1 - last_best
        if since >= exposures:
            out[ex_id] = since
    return out


def slot_key(slot: int, pattern: str) -> str:
    return f"{slot}:{pattern}"


def history_for(plans: Iterable[Plan], user: UserModel,
                catalog: ExerciseCatalog | None = None) -> History:
    """The athlete's history from their earlier plans (newest first) and vetoes."""
    recent = sorted(plans, key=lambda p: p.created_at, reverse=True)[:HISTORY_BLOCKS]
    previous: set[str] = set()
    slots: dict[str, str] = {}
    if recent:
        previous = {p.exercise_id for s in recent[0].all_sessions() if not s.ad_hoc
                    for p in s.prescriptions}
        first = next((w for b in recent[0].blocks for w in b.weeks if w.index >= 1), None)
        for i, session in enumerate(s for s in (first.sessions if first else []) if not s.ad_hoc):
            for p in session.prescriptions:
                ex = catalog.get(p.exercise_id) if catalog is not None else None
                if ex is not None and ex.movement_pattern is not None:
                    slots.setdefault(slot_key(i, ex.movement_pattern.value), p.exercise_id)
    familiar = set(previous)
    for plan in recent:
        familiar |= _done_ids(plan)
    trained = [_done_ids(p) for p in recent if _trained(p)]
    blocks: dict[str, int] = {}
    for ex_id in familiar:
        n = 0
        for ids in trained:
            if ex_id not in ids:
                break
            n += 1
        if n:
            blocks[ex_id] = n
    vetoed = frozenset(v["exercise_id"] for v in user.novelty_vetoes if v.get("exercise_id"))
    return History(
        previous=frozenset(previous), slots=slots, familiar=frozenset(familiar), trained_blocks=blocks,
        stalled=stalled_ids(recent), vetoed=vetoed,
        disliked_families=frozenset(disliked_families(user)),
    )


def disliked_families(user: UserModel) -> list[str]:
    counts = Counter(v.get("family") for v in user.novelty_vetoes if v.get("family"))
    return sorted(f for f, n in counts.items() if f and n >= DISLIKE_AFTER)


def record_veto(user: UserModel, ex: Exercise, on: date) -> str | None:
    """Remember a veto on `user`. Returns the family when this veto makes it a revealed
    dislike (the third in that family), else None."""
    fam = family_of(ex)
    before = set(disliked_families(user))
    user.novelty_vetoes = [v for v in user.novelty_vetoes if v.get("exercise_id") != ex.id]
    user.novelty_vetoes.append({"exercise_id": ex.id, "family": fam, "on": on.isoformat()})
    return fam if fam in set(disliked_families(user)) - before else None


@dataclass
class Decision:
    plan: Plan
    message: str
    # The family that this veto made a revealed dislike, if any.
    disliked: str | None = None


class NoveltyError(ValueError):
    pass


def decide(repo: Repository, catalog: ExerciseCatalog, plan_id: str, exercise_id: str, *,
           keep: bool, today: date) -> Decision:
    """The athlete's answer on the block-start card. Keep: the exercise stays. Veto: it is
    swapped back in every session still to do (the lift it replaced, else a lift they know,
    else the next fresh pick, which then shows on the card in its place), the veto is
    remembered, and the third in a family is a revealed dislike."""
    from app.coach import plan_service, planner
    from app.coach.profile import ProfileService
    from app.models import DiffOp, DiffOpType, LoopType, NewExercise, NoveltyStatus, PlanDiff
    from app.models.plan import SessionStatus as Status

    plan = repo.get_plan(plan_id)
    if plan is None:
        raise NoveltyError("plan not found")
    entry = next((e for b in plan.blocks for e in b.novelty if e.exercise_id == exercise_id
                  and e.status != NoveltyStatus.vetoed), None)
    if entry is None:
        raise NoveltyError(f"{exercise_id} is not a new exercise on this plan")

    def mark(status: NoveltyStatus, added: NewExercise | None = None):
        def _mut(p: Plan) -> None:
            for b in p.blocks:
                for e in b.novelty:
                    if e.exercise_id == exercise_id and e.status != NoveltyStatus.vetoed:
                        e.status = status
                if added is not None and any(e.exercise_id == exercise_id for e in b.novelty):
                    b.novelty = [e for e in b.novelty if e.exercise_id != added.exercise_id]
                    b.novelty.append(added)
            p.version += 1
        return plan_service.update_plan(repo, plan_id, _mut)

    if keep:
        return Decision(mark(NoveltyStatus.kept), f"{entry.display_name} stays in the plan.")

    ex = catalog.get(exercise_id)
    if ex is None:
        raise NoveltyError(f"unknown exercise {exercise_id}")
    user = repo.get_user_model(plan.user_id)
    disliked = record_veto(user, ex, today)
    repo.save_user_model(user)
    others = [p for p in repo.list_plans(plan.user_id) if p.id != plan.id]
    history = history_for(others, user, catalog)
    todo = [s for s in plan.all_sessions()
            if s.status in (Status.planned, Status.synced) and s.date >= today]
    targets = [(s, p) for s in todo for p in s.prescriptions if p.exercise_id == exercise_id]
    taken = {p.exercise_id for s in plan.all_sessions() for p in s.prescriptions}
    back = catalog.get(entry.replaces_id) if entry.replaces_id else None
    if back is None:
        inputs = ProfileService(repo).get_planning_inputs(plan.user_id)
        back = planner.alternative_for(ex, catalog, user, inputs, history, taken=taken,
                                       focuses={s.focus for s, _ in targets})
    words = [_VETO.said(kept=i18n_content.exercise_name(back.id, back.name) if back
                        else i18n._("the plan as it was"),
                        vetoed=i18n_content.exercise_name(ex.id, ex.name))]
    if disliked:
        n = sum(1 for v in user.novelty_vetoes if v.get("family") == disliked)
        words.append(_VETO.said("dislike", count=n, family=family_words(disliked)))
    added = None
    if back is not None and targets:
        rationale = i18n._("Swapped back to {kept}: you'd rather not take on {vetoed} now.",
                           kept=i18n_content.exercise_name(back.id, back.name),
                           vetoed=i18n_content.exercise_name(ex.id, ex.name))
        ops = [DiffOp(op=DiffOpType.swap_exercise, session_id=s.id, prescription_id=p.id,
                      new_exercise_id=back.id, new_display_name=back.name, rationale=rationale)
               for s, p in targets]
        result = plan_service.apply_diff_versioned(
            repo, catalog, plan_id,
            PlanDiff(ops=ops, scope="block", rationale=rationale, loop_type=LoopType.manual),
            expected_version=plan.version)
        if not result.applied:
            raise NoveltyError(result.rejected_reason or "the swap back failed validation")
        if back.id not in history.familiar and back.id != entry.replaces_id:
            added = NewExercise(
                exercise_id=back.id, display_name=back.name, need="swap",
                text=BOOK.rule("novelty.new.v1").text("swap", old=ex.name),
                replaces_id=None, replaces_name=ex.name)
    elif back is None:
        words = [i18n._("Nothing else fits in place of {exercise}, so it stays for now; it won't "
                        "be offered as new again.", exercise=i18n_content.exercise_name(ex.id, ex.name))]
    return Decision(mark(NoveltyStatus.vetoed, added), " ".join(words), disliked)
