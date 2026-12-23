import { t } from '@lingui/core/macro'
import { deleteSessionLog, logSession, moveWorkout, plainDetail, setSessionStatus, type WarmUpOutcome } from '../api'
import { queueLog } from '../offlineQueue'
import type { ActualEntry, Plan, Session } from '../types'
import { isTimed, repsToDo } from './plan'

/** Return a copy of `plan` with one session patched (for optimistic updates). */
export function patchSession(plan: Plan, sessionId: string, patch: Partial<Session>): Plan {
  return {
    ...plan,
    blocks: plan.blocks.map((b) => ({
      ...b,
      weeks: b.weeks.map((w) => ({
        ...w,
        sessions: w.sessions.map((s) => (s.id === sessionId ? { ...s, ...patch } : s)),
        ...(w.walks ? { walks: w.walks.map((s) => (s.id === sessionId ? { ...s, ...patch } : s)) } : {}),
        ...(w.mobility ? { mobility: w.mobility.map((s) => (s.id === sessionId ? { ...s, ...patch } : s)) } : {}),
      })),
    })),
  }
}

/** Log a session; on network failure the log is queued locally (manual wins on reconnect). */
export async function saveLog(planId: string, session: Session, entries: ActualEntry[], offline: boolean, warmUp?: WarmUpOutcome, startedAt?: string): Promise<'saved' | 'queued'> {
  if (!offline) {
    try {
      await logSession(planId, session.id, entries, true, warmUp, startedAt)
      return 'saved'
    } catch {
      /* fall through to the queue */
    }
  }
  await queueLog(planId, session.id, entries, true, warmUp, startedAt)
  return 'queued'
}

export function asPrescribedEntries(session: Session, last: Record<string, number | null>): ActualEntry[] {
  return session.prescriptions.map((p) => ({
    prescription_id: p.id,
    sets: p.sets,
    reps: isTimed(p) ? null : repsToDo(p, last[p.id] ?? null),
    duration_seconds: isTimed(p) ? p.work_seconds ?? null : null,
    weight_kg: p.start_kg ?? last[p.id] ?? null,
    rpe: null,
  }))
}

/** Has sets entered by hand (log sheet, "done as prescribed", or the coach's log tools),
 * or a log the coach corrected (another exercise done, the watch's numbers replaced). */
export function hasManualLog(s: Session): boolean {
  return s.prescriptions.some(
    (p) => p.actuals.some((a) => a.source !== 'garmin') || !!p.planned_exercise_id || !!p.added_in_log || !!p.replaced_actuals?.length,
  )
}

/** Deleting the log removes the session itself: a workout logged after the fact. */
export function deleteRemovesSession(s: Session): boolean {
  return (
    !!s.ad_hoc &&
    s.status === 'done' &&
    s.prescriptions.every((p) => p.actuals.every((a) => a.source !== 'garmin') && !p.replaced_actuals?.length)
  )
}

export const deleteLog = (planId: string, s: Session) => deleteSessionLog(planId, s.id)
export const skipSession = (planId: string, s: Session) => setSessionStatus(planId, s.id, 'skipped')
export const moveSession = (planId: string, s: Session, date: string) => moveWorkout(planId, s.id, date)
export function errMsg(e: unknown): string {
  const m = e instanceof Error ? e.message : String(e)
  // Whatever reaches a toast is words for the person: never a server's JSON, an HTML
  // error page or a bare status code.
  const said = plainDetail(m)
  if (!said || /^HTTP \d+$/.test(said)) return t`Something went wrong. Try again.`
  return said.length > 140 ? said.slice(0, 137) + '…' : said
}
