import type { Plan, Prescription, Session } from '../types'
import { allSessions, allWeeks, planWeeks } from './plan'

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

/** The workouts before week 1 (someone who joins mid-week) that count on the climb: those
 *  done, and those still to do until week 1 is under way. One left behind drops out, so it
 *  never keeps them from the top. */
function beforeWeekOne(plan: Plan): Session[] {
  const started = planWeeks(plan).some(({ week }) => week.sessions.some(done))
  return allWeeks(plan).filter((w) => w.extra).flatMap(({ week }) => week.sessions)
    .filter((s) => done(s) || (!started && open(s)))
}

/** How far the plan is, in workouts: done, out of all of them (skipped ones don't count), the
 *  ids of those still to do, and how many there are by the end of each of its weeks. */
export function planProgress(plan: Plan): { done: number; total: number; open: string[]; byWeek: number[] } {
  const all = beforeWeekOne(plan)
  const byWeek = planWeeks(plan).map(({ week }) => all.push(...week.sessions.filter((s) => s.status !== 'skipped')))
  return { done: all.filter(done).length, total: all.length, open: all.filter(open).map((s) => s.id), byWeek }
}

/** Nothing left to train in this plan: no workout still to do today or later. */
export function planOver(plan: Plan, today: string): boolean {
  return !allSessions(plan).some((s) => open(s) && s.date >= today)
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

/** A moment on the climb worth stopping for, reached by finishing `sessionId` now:
 *  the first week done, halfway up, the last week started, or the top. */
export type ClimbMoment = { kind: 'top' | 'last_stretch' | 'halfway' | 'first_week'; done: number; left: number; weeks: number }

export function climbMoment(plan: Plan, sessionId: string): ClimbMoment | null {
  const weeks = planWeeks(plan)
  const all = weeks.flatMap(({ week }) => week.sessions)
  const me = all.find((s) => s.id === sessionId)
  if (!me || !open(me)) return null
  const counted = all.filter((s) => s.status !== 'skipped')
  const before = counted.filter(done).length
  const after = before + 1
  const left = counted.length - after
  const base = { done: after + beforeWeekOne(plan).filter(done).length, left, weeks: weeks.length }
  if (left === 0) return { kind: 'top', ...base }
  const last = weeks[weeks.length - 1]?.week.sessions ?? []
  const restAfter = all.filter((s) => s.id !== sessionId && open(s))
  const lastIds = new Set(last.map((s) => s.id))
  if (weeks.length > 2 && !lastIds.has(sessionId) && restAfter.length > 0 && restAfter.every((s) => lastIds.has(s.id))) return { kind: 'last_stretch', ...base }
  const half = counted.length / 2
  if (counted.length >= 6 && before < half && after >= half) return { kind: 'halfway', ...base }
  const first = weeks[0]?.week.sessions ?? []
  if (weeks.length > 2 && first.some((s) => s.id === sessionId) && first.every((s) => s.id === sessionId || !open(s))) return { kind: 'first_week', ...base }
  return null
}
