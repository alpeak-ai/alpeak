import { isTimed } from './plan'
import { t } from '@lingui/core/macro'
import { followDoneInstead, followTaste, undoChange, type DoneOption } from '../api'
import { useStore } from '../store'
import type { Plan, Prescription, Session } from '../types'
import { errMsg } from './sessionOps'

/** Another exercise done in a slot, as picked on the log or live workout screen. */
export type Instead = DoneOption

/** The exercise as it was planned (before any "did another exercise" in its log). */
export function plannedOf(p: Prescription): { exercise_id: string; display_name: string } {
  return p.planned_exercise_id
    ? { exercise_id: p.planned_exercise_id, display_name: p.planned_display_name ?? p.display_name }
    : { exercise_id: p.exercise_id, display_name: p.display_name }
}

/** The slot as done: the picked exercise in place of the planned one. Its name, how its
 *  weight is logged, what it says to lift and its how-to follow the pick; a weight the coach
 *  set for the planned exercise doesn't carry over (the pick's own first guess shows, when the server sent one). */
export function asDone(p: Prescription, instead: Instead | undefined): Prescription {
  if (!instead || instead.exercise_id === p.exercise_id) return p
  const planned = plannedOf(p)
  const back = instead.exercise_id === planned.exercise_id
  return {
    ...p,
    exercise_id: instead.exercise_id,
    display_name: instead.display_name,
    load_per: instead.load_per ?? null,
    one_implement: instead.one_implement ?? false,
    cue: instead.cue ?? null,
    needs_weight: instead.weighted !== false && !isTimed(p),
    can_add_weight: instead.can_add_weight ?? false,
    start_kg: null,
    guess_kg: instead.guess_kg ?? null,
    needs_station: instead.needs_station ?? false,
    equipment: instead.equipment,
    easier: null,
    harder: null,
    planned_exercise_id: back ? null : planned.exercise_id,
    planned_display_name: back ? null : planned.display_name,
  }
}

/** What to send for the slot: the exercise done, when it isn't the one the plan has. */
export function insteadEntry(p: Prescription, instead: Instead | undefined): { exercise_id?: string } {
  return instead && instead.exercise_id !== p.exercise_id ? { exercise_id: instead.exercise_id } : {}
}

/** After a save with another exercise done: the second time it's the same one, the plan
 *  takes it in the workouts ahead, said in one line with Undo. */
export function useAfterInstead() {
  const { offline, replacePlan, toast } = useStore()
  return async (plan: Plan, session: Session, changed: boolean) => {
    if (offline || !changed) return
    const out = await followDoneInstead(plan.id, session.id)
    if (!out) return
    replacePlan(out.plan)
    const planId = plan.id
    toast(out.note, 'ok', {
      label: t`Undo`,
      run: () => {
        undoChange(planId, out.undo_version)
          .then((p) => { replacePlan(p); toast(t`Undone`) })
          .catch((e) => toast(errMsg(e), 'error'))
      },
    })
  }
}

/** After a save with exercises newly marked as not liked: the workouts ahead swap them for
 *  another pick, said in one line with Undo (app/coach/exercise_taste.py). */
export function useAfterTaste() {
  const { offline, replacePlan, toast } = useStore()
  return async (plan: Plan, session: Session, disliked: boolean) => {
    if (offline || !disliked) return
    const out = await followTaste(plan.id, session.id)
    if (!out) return
    replacePlan(out.plan)
    const planId = plan.id
    toast(out.note, 'ok', {
      label: t`Undo`,
      run: () => {
        undoChange(planId, out.undo_version)
          .then((p) => { replacePlan(p); toast(t`Undone`) })
          .catch((e) => toast(errMsg(e), 'error'))
      },
    })
  }
}
