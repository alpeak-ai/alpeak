import type { Plan, Prescription, Session } from '../types'
import { allSessions, planWeeks } from './plan'

/** How hard a lift is that week: its sets, a little more for each rep less left in the
 *  tank. Only the shape matters (the ridge is drawn relative to the plan's hardest week). */
export function effort(p: Prescription): number {
  const rir = p.intensity_type === 'rir' && p.intensity_value != null ? Math.max(0, Math.min(5, p.intensity_value)) : 2
  return p.sets * (1 + 0.12 * (4 - rir))
}

/** Each plan week's load (the ridge's heights, before scaling). */
export function weekLoads(plan: Plan): number[] {
  return planWeeks(plan).map(({ week }) => week.sessions.reduce((n, s) => n + s.prescriptions.reduce((m, p) => m + effort(p), 0), 0))
}

const done = (s: Session) => s.status === 'done'

/** How far up the ridge the workouts done so far go, in weeks (2.5 = two weeks done and half
 *  of the third): each week counts the share of its workouts done. A missed workout leaves
 *  its step unclimbed; nothing is climbed by the calendar alone. */
export function climbed(plan: Plan): number {
  return planWeeks(plan).reduce((n, { week }) => n + (week.sessions.length ? week.sessions.filter(done).length / week.sessions.length : 0), 0)
}

const open = (s: Session) => s.status !== 'done' && s.status !== 'skipped'

/** The top is the programme's last workout: the workouts still to do before it (skipped
 *  ones don't count), the day of the last one, and whether every one is behind you. */
export function toTheTop(plan: Plan): { left: number; reached: boolean; lastDay: string | null } {
  const all = planWeeks(plan).flatMap(({ week }) => week.sessions)
  const left = all.filter(open).length
  const lastDay = all.map((s) => s.date).sort().pop() ?? null
  return { left, reached: all.length > 0 && left === 0, lastDay }
}

/** Workouts done so far in this plan. */
export function workoutsDone(plan: Plan): number {
  return allSessions(plan).filter(done).length
}

/** Whether finishing `sessionId` now is what brings the programme to its top: it's the last
 *  workout still to do. */
export function reachesTheTop(plan: Plan, sessionId: string): boolean {
  const left = planWeeks(plan).flatMap(({ week }) => week.sessions).filter(open)
  return left.length === 1 && left[0].id === sessionId
}
