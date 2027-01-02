import { formatNumber, i18n, intlLocale } from '../i18n'
import type { Activity, Actual, Plan, Prescription, Session, Week } from '../types'
import type { MessageDescriptor } from '@lingui/core'
import { msg, plural, t } from '@lingui/core/macro'

/** Local-date ISO (YYYY-MM-DD) — avoids the UTC shift of toISOString(). */
export function isoDay(d = new Date()): string {
  const y = d.getFullYear()
  const m = String(d.getMonth() + 1).padStart(2, '0')
  const day = String(d.getDate()).padStart(2, '0')
  return `${y}-${m}-${day}`
}

/** Parse YYYY-MM-DD as a local date (new Date('YYYY-MM-DD') is UTC midnight). */
export function parseDay(s: string): Date {
  const [y, m, d] = s.slice(0, 10).split('-').map(Number)
  return new Date(y, m - 1, d)
}

export function addDays(s: string, n: number): string {
  const d = parseDay(s)
  d.setDate(d.getDate() + n)
  return isoDay(d)
}

export function fmtDay(s: string, opts: Intl.DateTimeFormatOptions = { weekday: 'short', day: 'numeric', month: 'short' }): string {
  return parseDay(s).toLocaleDateString(intlLocale(), opts)
}

/** "Today", "Tomorrow", "Thu 26 Nov". */
export function relDay(s: string, today = isoDay()): string {
  if (s === today) return t`Today`
  if (s === addDays(today, 1)) return t`Tomorrow`
  if (s === addDays(today, -1)) return t`Yesterday`
  return fmtDay(s)
}

/** A workout's kind, as the plan names it. */
const FOCUS: Record<string, MessageDescriptor> = {
  full_body: msg`Full body`,
  upper_body: msg`Upper body`,
  lower_body: msg`Lower body`,
  upper: msg`Upper`,
  lower: msg`Lower`,
  push: msg`Push`,
  pull: msg`Pull`,
  legs: msg`Legs`,
  cardio: msg`Cardio`,
  loosen_up: msg`Loosen up`,
  mobility: msg`Stretching`,
  walk: msg`Walk`,
  logged_workout: msg`Logged workout`,
}

const DONE_ON = /\s*\(done (\d{4}-\d{2}-\d{2})\)/

/** The day a done workout was trained, when it was done on another day than planned: the
 *  server notes it in the focus ("upper_body (done 2026-11-26)"). */
export function trainedOn(s: { focus: string }): string | null {
  return DONE_ON.exec(s.focus)?.[1] ?? null
}

export function focusLabel(focus: string): string {
  focus = focus.replace(DONE_ON, '')
  const known = FOCUS[focus]
  if (known) return i18n._(known)
  const s = focus.replace(/_/g, ' ')
  return s.charAt(0).toUpperCase() + s.slice(1)
}

export interface WeekRef {
  week: Week
  blockName: string
  /** 1-based position among the plan's own weeks; a lead-in week keeps its index (<= 0). */
  ordinal: number
  /** A lead-in week: only extra sessions, before the block starts (index <= 0). */
  extra: boolean
}

export function allWeeks(plan: Plan): WeekRef[] {
  const out: WeekRef[] = []
  let n = 0
  for (const b of plan.blocks) {
    for (const w of b.weeks) {
      const extra = w.index <= 0
      out.push({ week: w, blockName: b.name, ordinal: extra ? w.index : ++n, extra })
    }
  }
  return out
}

/** The plan's own weeks, without lead-in weeks of extra sessions. */
export function planWeeks(plan: Plan): WeekRef[] {
  return allWeeks(plan).filter((w) => !w.extra)
}

export function allSessions(plan: Plan): Session[] {
  return plan.blocks.flatMap((b) => b.weeks.flatMap((w) => w.sessions)).sort((a, b) => a.date.localeCompare(b.date))
}

/** The short stretching workouts the coach adds on rest days (rule mobility.stretches.v1).
 *  Kept apart from allSessions: they never count as workouts (week totals, misses, pick-ups). */
export function mobilitySessions(plan: Plan): Session[] {
  return plan.blocks.flatMap((b) => b.weeks.flatMap((w) => w.mobility ?? [])).sort((a, b) => a.date.localeCompare(b.date))
}

export const isMobility = (s: Session) => s.focus === 'mobility'

/** A workout of the mobility programme (rule mobility.daily_routine.v1): followed on the
 *  phone, one exercise after the other, never logged by hand. */
export const isRoutine = (s: Session) => s.focus === 'loosen_up'
export const isRoutinePlan = (plan: Plan | null) => !!plan && allSessions(plan).some(isRoutine)

/** The brisk walks between the workouts (rule cardio.walks.v1), apart from them the same way. */
export function walkSessions(plan: Plan): Session[] {
  return plan.blocks.flatMap((b) => b.weeks.flatMap((w) => w.walks ?? [])).sort((a, b) => a.date.localeCompare(b.date))
}

export const isWalk = (s: Session) => s.focus === 'walk'

/** The minutes a walk takes, or took once it's done. */
export function walkMinutes(s: Session): number {
  const p = s.prescriptions[0]
  const took = s.status === 'done' ? p.actuals[p.actuals.length - 1]?.duration_seconds : null
  return Math.round((took ?? p.work_seconds ?? 0) / 60)
}

/** The week's minutes on the move: walks done, plus what a phone or watch recorded besides
 *  (`other`). The server sets the next week's aim from the same sum (app/coach/walks.py). */
export function weekMoved(plan: Plan, activities: Activity[], monday: string): { minutes: number; other: boolean } {
  const sunday = addDays(monday, 6)
  const walked = walkSessions(plan).filter((s) => s.status === 'done' && s.date >= monday && s.date <= sunday)
  const rest = activities.filter((a) => a.moving && a.day >= monday && a.day <= sunday)
  return {
    minutes: [...walked.map(walkMinutes), ...rest.map((a) => a.minutes ?? 0)].reduce((n, m) => n + m, 0),
    other: rest.length > 0,
  }
}

/** Any session of the plan by id: workout, stretching or walk. */
export function findSession(plan: Plan, id: string): Session | undefined {
  return allSessions(plan).find((s) => s.id === id) ?? [...mobilitySessions(plan), ...walkSessions(plan)].find((s) => s.id === id)
}

export const isOpen = (s: Session) => s.status === 'planned' || s.status === 'synced'

/** The week containing `today`, else the nearest upcoming week, else the last one. */
export function currentWeek(plan: Plan, today = isoDay()): WeekRef | null {
  const weeks = allWeeks(plan)
  if (weeks.length === 0) return null
  for (const w of weeks) {
    const dates = w.week.sessions.map((s) => s.date).sort()
    if (dates.length === 0) continue
    const start = weekStart(dates[0])
    if (today >= start && today <= addDays(start, 6)) return w
  }
  const upcoming = weeks.find((w) => w.week.sessions.some((s) => s.date >= today))
  return upcoming ?? weeks[weeks.length - 1]
}

/** A week's workouts done and planned (skipped ones left out), Monday `start` to Sunday:
 *  Today's week card and the Progress screen both count with this. */
export function weekCounts(sessions: { date: string; status: string }[], start: string): { done: number; planned: number } {
  const week = sessions.filter((s) => s.date >= start && s.date <= addDays(start, 6))
  return { done: week.filter((s) => s.status === 'done').length, planned: week.filter((s) => s.status !== 'skipped').length }
}

/** Monday of the week containing `s`. */
export function weekStart(s: string): string {
  const d = parseDay(s)
  const dow = (d.getDay() + 6) % 7
  d.setDate(d.getDate() - dow)
  return isoDay(d)
}

export function todaySession(plan: Plan, today = isoDay()): Session | null {
  const on = allSessions(plan).filter((s) => s.date === today)
  return on.find((s) => s.status !== 'skipped') ?? on[0] ?? null
}

/** A workout from the last few days that didn't happen and can still be done: the latest
 *  one, when nothing after it was done (training moved on) and today is free. */
export function missedToPickUp(plan: Plan, today = isoDay(), days = 3): Session | null {
  const sessions = allSessions(plan)
  if (sessions.some((s) => s.date === today && s.status !== 'skipped')) return null
  const from = addDays(today, -days)
  const missed = sessions.filter((s) => s.date >= from && s.date < today && isOpen(s) && !s.ad_hoc)
  const last = missed[missed.length - 1]
  if (!last) return null
  return sessions.some((s) => s.date > last.date && s.status === 'done') ? null : last
}

/** Away from the plan long enough to pick it up again: a week or more since their last
 *  workout, with two or more missed (services/api/app/coach/welcome_back.py `away`, which
 *  decides). `since`: the last workout done, or the first one missed. `moves`: the plan
 *  moves to later dates, unless a trip, a race or a busy stretch ties it to its own. */
export function awayFrom(plan: Plan, today = isoDay()): { days: number; since: string; trained: boolean; moves: boolean } | null {
  if (plan.sick_since || isRoutinePlan(plan)) return null
  const all = allSessions(plan)
  const last = all.filter((s) => s.status === 'done').map((s) => s.date).sort().pop()
  const missed = all.filter((s) => s.date < today && isOpen(s) && !s.ad_hoc && (!last || s.date > last)).map((s) => s.date).sort()
  if (missed.length < 2) return null
  const since = last ?? missed[0]
  const days = Math.round((Date.parse(today + 'T12:00:00Z') - Date.parse(since + 'T12:00:00Z')) / 86_400_000)
  const tied = !!plan.keep || (plan.events ?? []).some((e) => (e.end_date ?? e.date) >= today)
    || plan.blocks.some((b) => (b.why ?? []).some((w) => w.rule === 'block.length.event.v1'))
  return days >= 7 ? { days, since, trained: !!last, moves: !tied } : null
}

export function nextSession(plan: Plan, today = isoDay()): Session | null {
  return allSessions(plan).find((s) => s.date > today && isOpen(s)) ?? null
}

/** Sessions due so far (date < today, or today and closed) → share done. */
export function adherence(plan: Plan, today = isoDay()): { done: number; due: number; pct: number | null } {
  const due = allSessions(plan).filter((s) => s.date < today || (s.date === today && !isOpen(s)))
  const done = due.filter((s) => s.status === 'done').length
  return { done, due: due.length, pct: due.length ? Math.round((done / due.length) * 100) : null }
}

/** A set that ends on time: explicit work seconds, or a hold with no rep range. */
export function isTimed(p: Prescription): boolean {
  return p.work_seconds != null || (p.rep_low == null && p.rep_high == null)
}

/** 60 → "1 min", 90 → "1:30", 45 → "45 s". */
export function fmtWork(seconds: number): string {
  const s = Math.round(seconds)
  if (s < 60) return `${s} s`
  if (s % 60 === 0) return `${s / 60} min`
  return fmtRest(s)
}

/** A timed set done on one side, then as long on the other (a server from before it said so:
 *  any one-sided one). */
export const switchesSides = (p: Prescription): boolean => p.switch_sides ?? (p.per_side && isTimed(p))

/** The reps asked for: "6–12", or "10" when there is only one number. */
export const repRange = (p: Prescription): string =>
  p.rep_high && p.rep_high !== p.rep_low ? `${p.rep_low}–${p.rep_high}` : `${p.rep_low}`

export function scheme(p: Prescription): string {
  // Spelled out, the way fitness apps say it: "3 sets · 6–12 reps", "3 sets · 30 s each side".
  return `${plural(p.sets, { one: '# set', other: '# sets' })} · ${oneSet(p)}`
}

/** " each side" after the reps or seconds of an exercise whose number is for each side (a lunge:
 *  that many on each leg), wherever a set is written; nothing for the others. */
export const eachSide = (p: Prescription): string =>
  (isTimed(p) ? switchesSides(p) : p.per_side) ? ` ${t`each side`}` : ''

/** What one set is: "6–12 reps", "30 s each side". */
export function oneSet(p: Prescription): string {
  const side = eachSide(p)
  if (p.work_seconds != null) return `${fmtWork(p.work_seconds)}${side}`
  if (!p.rep_low) return `${t`hold`}${side}`
  const range = repRange(p)
  return `${range === '1' ? t`1 rep` : t`${range} reps`}${side}`
}

/** What the number of a set counts: "reps", "seconds each side". */
export function repsLabel(p: Prescription): string {
  if (isTimed(p)) return switchesSides(p) ? t`seconds each side` : t`seconds`
  return p.per_side ? t`reps each side` : t`reps`
}

/** What was done in one logged record: "3 × 10 @ 40 kg", "3 × 1 min". */
export function actualScheme(a: Actual): string {
  const per = a.duration_seconds != null && a.reps == null ? fmtWork(a.duration_seconds) : `${a.reps ?? '?'}`
  return `${a.sets ?? '?'} × ${per}${a.weight_kg != null ? ` @ ${a.weight_kg} kg` : ''}`
}

export function lastActual(p: Prescription) {
  return p.actuals.length ? p.actuals[p.actuals.length - 1] : null
}

/** Last load used for an exercise anywhere in the plan before `beforeDate` (for target hints). */
export function lastLoadFor(plan: Plan, displayName: string, beforeDate: string): number | null {
  let best: { date: string; kg: number } | null = null
  for (const s of allSessions(plan)) {
    if (s.date >= beforeDate) continue
    for (const p of s.prescriptions) {
      if (p.display_name !== displayName) continue
      const a = lastActual(p)
      if (a?.weight_kg != null && (!best || s.date > best.date)) best = { date: s.date, kg: a.weight_kg }
    }
  }
  return best?.kg ?? null
}

/** The weight to fill in for an exercise: the coach's, which the screen tells them to start
 *  with, else what they lifted last time, else a first guess. */
export function loadToLift(p: Prescription, prev: number | null): number | null {
  return p.start_kg ?? prev ?? (isTimed(p) ? null : p.guess_kg) ?? null
}

/** The reps to fill in with it: the top of the range, or its bottom when the coach asks for
 *  more weight than last time (that weight is worked out for the bottom). */
export function repsToDo(p: Prescription, prev: number | null): number | null {
  const heavier = p.start_kg != null && prev != null && p.start_kg > prev
  return (heavier ? p.rep_low : null) ?? p.rep_high ?? p.rep_low ?? null
}

/** 150 → "2:30", 45 → "0:45". */
export function fmtRest(seconds: number): string {
  const s = Math.round(seconds)
  return `${Math.floor(s / 60)}:${String(s % 60).padStart(2, '0')}`
}

/** Average rest actually taken between sets (Garmin actuals), excluding the last set's rest
 * which is the transition to the next exercise. Null when nothing was recorded. */
export function actualRestBetweenSets(p: Prescription): number | null {
  const rests = p.actuals.filter((a) => a.source === 'garmin').map((a) => a.rest_seconds)
  const between = rests.slice(0, -1).filter((r): r is number => r != null)
  if (between.length === 0) return null
  return between.reduce((a, b) => a + b, 0) / between.length
}

/** The effort target in plain words: "2–3 reps in reserve" (never "RIR 2"). The API
 * sends it as `effort`; this covers a plan cached before it did. */
export function intensityLabel(p: Prescription): string | null {
  if (p.effort !== undefined) return p.effort ?? null
  if (p.intensity_value == null) return null
  if (p.intensity_type === 'rir') return inTheTank(p.intensity_value)
  const v = p.intensity_value
  if (p.intensity_type === 'rpe') return t`effort ${v} out of 10`
  if (p.intensity_type === 'percent_1rm') return t`${v}% of your best single`
  return null
}

export function inTheTank(rir: number): string {
  const n = Math.floor(rir)
  const m = n + 1
  return n <= 0 ? t`0 reps in reserve` : t`${n}–${m} reps in reserve`
}

/** What to lift, in plain words, for every exercise: the starting weight when one is known,
 * else a cue to choose one. The API sends it as `cue`. */
export function liftCue(p: Prescription): string {
  if (p.cue) return p.cue
  const kg = p.start_kg == null ? null : formatNumber(p.start_kg)
  if (kg != null) return [t`Start at ${kg} kg`, intensityLabel(p)].filter(Boolean).join(' · ')
  if (isTimed(p)) {
    if (p.work_seconds == null) return t`Hold steady`
    const time = fmtWork(p.work_seconds)
    return t`Hold steady for ${time}`
  }
  const effort = intensityLabel(p)
  return effort ?? t`Pick a weight that makes the last reps hard`
}

/** A workout split in two: the exercises done in it, and the easy steady cardio that comes
 *  after the lifting (a brisk walk, the bike at an easy pace). That moving is a different
 *  kind of thing from a set: offered once the workout is done, never stepped through set
 *  by set. Steady cardio before any lift, or a day that is only cardio, stays the workout. */
export function afterWorkout(s: Session): { main: Prescription[]; after: Prescription[] } {
  const first = s.prescriptions.findIndex((p) => !p.steady_cardio)
  if (first < 0) return { main: s.prescriptions, after: [] }
  const later = (p: Prescription, i: number) => i > first && !!p.steady_cardio
  return {
    main: s.prescriptions.filter((p, i) => !later(p, i)),
    after: s.prescriptions.filter(later),
  }
}

/** How long the easy cardio after a workout lasts, all sets together: "10 min". */
export function steadyTime(p: Prescription): string {
  return fmtWork(Math.max(1, p.sets) * (p.work_seconds ?? 0))
}

/** Group a session's prescriptions into blocks: a single exercise, a superset pair, or a
 * circuit (any run of adjacent exercises with the same superset tag). */
export function exerciseBlocks(s: Session, ps: Prescription[] = s.prescriptions): Prescription[][] {
  const out: Prescription[][] = []
  for (const p of ps) {
    const prev = out[out.length - 1]
    if (prev && p.superset_group && prev[prev.length - 1].superset_group === p.superset_group) prev.push(p)
    else out.push([p])
  }
  return out
}

/** A week named by its dates, the way a person says it: "This week", "Next week",
 *  "Last week", else "Week of 30 Nov". `monday` is the week's Monday. */
export function weekLabel(monday: string, today = isoDay()): string {
  const cur = weekStart(today)
  if (monday === cur) return t`This week`
  if (monday === addDays(cur, 7)) return t`Next week`
  if (monday === addDays(cur, -7)) return t`Last week`
  // The year only when it isn't the obvious one: a week in January seen in December needs none.
  const far = Math.abs(parseDay(monday).getTime() - parseDay(today).getTime()) > 180 * 86_400_000
  const day = fmtDay(monday, { day: 'numeric', month: 'short', ...(far ? { year: 'numeric' } : {}) })
  return t`Week of ${day}`
}

/** Monday of a plan week (from its first session), or null for an empty week. */
export function weekMonday(w: Week): string | null {
  const dates = w.sessions.map((s) => s.date).sort()
  return dates.length ? weekStart(dates[0]) : null
}
