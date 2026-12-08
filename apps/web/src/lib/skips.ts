import { t } from '@lingui/core/macro'
import { swapExercise, swapOptions } from '../api'
import { useStore } from '../store'
import type { Plan, Prescription, Session, SkipReason } from '../types'
import { allSessions, isOpen } from './plan'

/** The one-tap answers to "Why skip …?", in the order they show. */
export const SKIP_REASONS: SkipReason[] = ['equipment', 'pain', 'too_hard', 'not_for_me', 'no_time']

export function skipReasonLabel(w: SkipReason): string {
  return { equipment: t`Equipment taken`, pain: t`It hurts`, too_hard: t`Too hard`, not_for_me: t`Not for me`, no_time: t`No time` }[w]
}

/** What a skip's reason changes once the workout is saved, the same from the live workout
 *  and from a log after the fact: "not for me" swaps it in the workouts still to do (and it
 *  won't be picked again); "it hurts" goes to the coach, who asks and adapts. "Too hard" is
 *  already in the log as hard; the others stay in the log for the coach to read. */
export function useAfterSkips() {
  const { offline, replacePlan, toast, setCoachDraft, setTab } = useStore()
  return async (plan: Plan, session: Session, skipped: { presc: Prescription; why: SkipReason | null }[]) => {
    if (offline) return
    for (const { presc: x, why } of skipped) {
      if (why !== 'not_for_me') continue
      // Swapped from the next workout that has it: this one is done, the swap reaches every
      // workout still to do from there.
      const ahead = allSessions(plan).find((o) => o.id !== session.id && o.date >= session.date && isOpen(o)
        && o.prescriptions.some((q) => q.exercise_id === x.exercise_id))
      const target = ahead?.prescriptions.find((q) => q.exercise_id === x.exercise_id)
      if (!ahead || !target) continue
      try {
        const [best] = await swapOptions(plan.id, ahead.id, target.id)
        if (!best) continue
        const out = await swapExercise(plan.id, ahead.id, target.id, best.exercise_id, 'not_for_me')
        replacePlan(out.plan)
        toast(out.message)
      } catch { /* the workout is saved; the swap can be made from the plan */ }
    }
    const hurt = skipped.find((s) => s.why === 'pain')
    if (hurt) {
      const name = hurt.presc.display_name
      setCoachDraft(t`${name} hurts when I do it.`)
      setTab('coach')
    }
  }
}
