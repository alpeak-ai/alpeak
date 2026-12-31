import { t } from '@lingui/core/macro'
import { parseDecimal } from '../i18n'
import type { ActualEntry, LighterSet, Plan, Prescription, Session, SkipReason, WarmUpStep } from '../types'
import { isTimed, lastActual, lastLoadFor, loadToLift, repRange, repsToDo, switchesSides } from './plan'
import { fitStep } from './weights'
import { toHaveReady } from './equipment'

/** The workout in progress as one state, and the named actions that move it on. The live
 *  screen's buttons call these actions, and so can any other remote (a watch), so the
 *  workout moves the same way whichever one was tapped. Actions are pure: state in, state out. */

/** One set: what to lift (kg) and how many reps (seconds for timed work). `range`: the reps
 *  asked for ("6–12"), shown until they say how many they did, which the phone's Done asks;
 *  a watch's Done logs `reps`, and shows it to fix during the rest. `felt`: what they said of
 *  it during the rest, if anything. `typed`: the exercise they set the weight themselves for,
 *  so a change to the plan leaves it. */
export type SetRow = { kg: string; reps: string; range?: string; done: boolean; skipped?: boolean; felt?: Felt; typed?: string }
/** A set's reps, as shown. */
export const repsText = (r: Pick<SetRow, 'reps' | 'range'>): string => r.range ?? r.reps
/** A set is behind them: done, or skipped. */
export const closed = (r?: SetRow) => !!r && (r.done || !!r.skipped)
/** How an exercise felt, asked after its last set: the reps left in the tank it stands for
 *  (stored as effort, 10 − left), which the next workouts' weights are set from. */
export type Feel = 'easy' | 'right' | 'hard'
export const LEFT: Record<Feel, number> = { easy: 4, right: 2, hard: 0 }
/** How a first-guess weight felt on the first set: the sets after it move a step. */
export type Fit = 'light' | 'right' | 'heavy'
/** How any set felt, said in the rest after it if they want to. */
export type Felt = Exclude<Feel, 'right'>
/** One step of the workout: a set of one exercise, in the order they are done (an
 *  exercise's sets in a row; two done back to back alternate, round by round). */
export type Step = { pid: string; set: number }
/** A timed set running: counting from `start` (after a short get-ready) to `until`. `first`:
 *  the seconds done on the first side of a one-sided exercise, once on the other. */
export type Work = { start: number; until: number; lead: boolean; first?: number }
/** A countdown (ms since epoch), with its full length in seconds for the ring; `added`:
 *  seconds added to a rest because the set was hard (the rest screen says so). */
export type Timer = { until: number; total: number; added?: number; short?: number }

/** Seconds added to the rest after a hard set: reps short of the plan (or a first weight
 *  that was too heavy). A longer rest after a hard set keeps the next sets' reps up
 *  (Willardson & Burkett 2006; Schoenfeld 2016: 3 min beat 1 min for strength and size),
 *  so a set that fell short gets more time back instead of the same short rest. */
export const HARD_SET_REST = 30
const hardSetExtra = (short: number) => (short >= 2 ? 2 * HARD_SET_REST : short === 1 ? HARD_SET_REST : 0)

export interface LiveState {
  startedAt: number
  /** When the workout ended (the summary is on screen): its clock stops there. */
  endedAt: number | null
  /** Paused since then: nothing counts down or moves on until it goes on. */
  pausedAt: number | null
  /** The time paused, and spent on the summary before going back: not part of the workout's
   *  time. `startedAt` never moves: a watch knows one go at a workout from another by it. */
  pausedMs: number
  sets: Record<string, SetRow[]>
  /** The step on screen, by name: the coach can add or remove exercises around it. */
  step: Step
  rest: Timer | null
  /** The set just done, while its rest screen shows (for the questions about it). */
  after: Step | null
  work: Work | null
  /** Short hard efforts ended the workout: a few easy minutes before the summary. */
  easy: Timer | null
  /** The warm-up step on screen, or how the warm-up ended ('done' too when there is none). */
  warm: number | 'done' | 'skipped'
  warmUntil: number | null
  /** Lighter sets done before each lift's first working set (-1: skipped); never logged. */
  lighter: Record<string, number>
  /** The exercise just skipped: the next screen asks why (one tap, never in the way). */
  askWhy: string | null
  feel: Record<string, Feel>
  weight: Record<string, Fit>
  /** The exercise's sets as they were before its last set was rated: a rating changed or
   *  taken back starts from them. */
  unrated: SetRow[] | null
  /** The set on screen as it was when they went back to it: what Cancel puts back. */
  was: SetRow | null
  /** Why an exercise's sets were skipped, when they said. */
  skipWhy: Record<string, SkipReason>
}

/** What the actions read from the workout around the state, and the time of the tap. */
export interface LiveCtx {
  /** The exercises in the order they are done. */
  list: Prescription[]
  warmSteps: WarmUpStep[]
  lighterSets: Record<string, LighterSet[]>
  /** Nothing known about this lift: the weight filled in is the coach's first guess. */
  isGuess: (x: Prescription) => boolean
  /** Asks how a weight or an exercise felt (a setting). */
  asks: boolean
  /** Says what two exercises done back to back take before them (a switch). */
  readies: boolean
  now: number
}

/** Seconds to get in place before a timed set started by a tap (or straight after another
 *  exercise); a rest's last three ticks already count down when it ends by itself. */
const LEAD_MS = 3000
/** Seconds to switch sides (the weight to the other hand, the other foot forward) in a timed set. */
const SWITCH_MS = 5000

/** A typed number, or null when the box is empty or not a number. */
export const num = (v: string) => {
  const n = parseDecimal(v)
  return Number.isNaN(n) ? null : n
}

/** The time as the workout counts it: it stands still while paused, and once it ended. */
export const clockNow = (s: Pick<LiveState, 'endedAt' | 'pausedAt'>, now: number) => s.endedAt ?? s.pausedAt ?? now
/** How long the workout has lasted, the time paused left out. */
export const elapsedMs = (s: Pick<LiveState, 'startedAt' | 'endedAt' | 'pausedAt' | 'pausedMs'>, now: number) => clockNow(s, now) - s.startedAt - s.pausedMs

/** The exercises as they are done: one on its own, or two done back to back together. */
function groupsOf(list: Prescription[]): Prescription[][] {
  const out: Prescription[][] = []
  for (let i = 0; i < list.length; i++) {
    const p = list[i]
    if (p.superset_group && list[i + 1]?.superset_group === p.superset_group) { out.push([p, list[i + 1]]); i++ } else out.push([p])
  }
  return out
}

/** The exercise done back to back with this one, set by set (they alternate). */
export const partnerOf = (list: Prescription[], pid: string): Prescription | undefined =>
  groupsOf(list).find((g) => g.some((x) => x.id === pid))?.find((x) => x.id !== pid)

/** The sets in the order they are done: each exercise's sets in a row, and exercises done
 *  back to back alternate set by set (A1, B1, A2, B2…). */
export function stepsOf(list: Prescription[], sets: Record<string, SetRow[]>): Step[] {
  const out: Step[] = []
  for (const group of groupsOf(list)) {
    const rounds = Math.max(...group.map((x) => sets[x.id]?.length ?? x.sets))
    for (let r = 0; r < rounds; r++) for (const x of group) if (r < (sets[x.id]?.length ?? x.sets)) out.push({ pid: x.id, set: r })
  }
  return out
}

const sameStep = (a: Step) => (b: Step) => a.pid === b.pid && a.set === b.set

/** The first step after `from` whose set isn't done yet (wrapping round), if any. */
export function nextOpen(list: Prescription[], s: Record<string, SetRow[]>, from?: Step): Step | undefined {
  const all = stepsOf(list, s)
  const i = from ? all.findIndex(sameStep(from)) + 1 : 0
  return [...all.slice(i), ...all.slice(0, i)].find((x) => !closed(s[x.pid]?.[x.set]))
}

/** The workout's exercises with those moved to the end last, in the order they were moved
 *  ("Do it later", or added along the way). Two done back to back move together. */
export function withLater(list: Prescription[], later: string[]): Prescription[] {
  if (!later.length) return list
  const groups = groupsOf(list)
  const rank = (g: Prescription[]) => Math.max(...g.map((x) => later.indexOf(x.id)))
  return [...groups.filter((g) => rank(g) < 0), ...groups.filter((g) => rank(g) >= 0).sort((a, b) => rank(a) - rank(b))].flat()
}

/** The coach added exercises to today's workout while it runs (those in `list` with no sets
 *  yet): one placed before the exercise on screen, or before a started one that came after
 *  the planned ones, goes to the end instead. The set on screen stays, unless it was the last one done: the first new
 *  one is up. Before the first set, the workout is simply the new one, from its start. */
export function withNew(s: LiveState, list: Prescription[], later: string[]): { later: string[]; step: Step } {
  const isNew = (x: Prescription) => !s.sets[x.id]
  if (!list.some(isNew)) return { later, step: s.step }
  const begun = Object.values(s.sets).some((rows) => rows.some(closed)) || Object.values(s.lighter).some((n) => n !== 0)
  if (!begun) return { later, step: stepsOf(list, s.sets)[0] }
  const reached = Math.max(...list.map((x, i) => (x.id === s.step.pid || (later.includes(x.id) && s.sets[x.id]?.some(closed)) ? i : 0)))
  const missed = list.slice(0, reached).filter(isNew)
  const out = [...later, ...missed.map((x) => x.id)]
  const here = s.sets[s.step.pid]?.[s.step.set]
  return { later: out, step: closed(here) ? nextOpen(withLater(list, out), s.sets, s.step) ?? s.step : s.step }
}

/** The sets to start from: the planned count, each with the weight and reps to do. */
export function firstSets(p: Prescription, prev: number | null): SetRow[] {
  const a = lastActual(p)
  const kg = a?.weight_kg ?? loadToLift(p, prev)
  const reps = isTimed(p) ? (a?.duration_seconds ?? p.work_seconds ?? null) : (a?.reps ?? repsToDo(p, prev))
  const range = !a && !isTimed(p) && p.rep_low && p.rep_high && p.rep_high !== p.rep_low ? { range: repRange(p) } : {}
  return Array.from({ length: Math.max(1, p.sets) }, () => ({ kg: kg != null ? String(kg) : '', reps: reps != null ? String(reps) : '', ...range, done: false }))
}

/** The sets done of an exercise as they are saved: how many, the heaviest one's numbers, and
 *  each set's own when they weren't all the same. */
export function loggedSets(rows: Pick<SetRow, 'kg' | 'reps'>[], timed: boolean): Pick<ActualEntry, 'sets' | 'reps' | 'weight_kg' | 'duration_seconds' | 'each_set'> {
  const each = rows.map((r) => ({ ...(timed ? { reps: null, duration_seconds: num(r.reps) } : { reps: num(r.reps) }), weight_kg: num(r.kg) }))
  const top = each.reduce((a, b) => ((b.weight_kg ?? 0) > (a.weight_kg ?? 0) ? b : a))
  const same = rows.every((r) => num(r.kg) === num(rows[0].kg) && num(r.reps) === num(rows[0].reps))
  return { sets: rows.length, ...top, ...(same ? {} : { each_set: each }) }
}

/** The sets logged for an exercise, one by one: by hand, else as the watch recorded them. */
export function setsLogged(p: Prescription): Pick<SetRow, 'kg' | 'reps'>[] {
  const a = lastActual(p)
  if (!a || a.sets === 0) return []
  const sets = a.each_set ?? (a.source === 'garmin' ? p.actuals.filter((x) => x.source === 'garmin') : Array.from({ length: a.sets ?? p.sets }, () => a))
  return sets.map((x) => ({ kg: String(x.weight_kg ?? ''), reps: String((isTimed(p) ? x.duration_seconds : x.reps) ?? '') }))
}

/** What the actions read for a session: its exercises in the order done, and what is known of them. */
export function ctxFor(plan: Plan | null, session: Session, list: Prescription[], asks: boolean, readies: boolean): Omit<LiveCtx, 'now'> {
  return {
    list, asks, readies, warmSteps: session.warm_up?.steps ?? [], lighterSets: session.lighter_sets ?? {},
    isGuess: (x) => !!plan && !isTimed(x) && x.guess_kg != null && x.start_kg == null && !lastActual(x)
      && lastLoadFor(plan, x.display_name, session.date) == null,
  }
}

/** A session's workout as it starts, at `startedAt`. */
export function startOf(plan: Plan | null, session: Session, list: Prescription[], startedAt: number): LiveState {
  const warm = session.warm_up?.steps ?? []
  return {
    startedAt, endedAt: null, pausedAt: null, pausedMs: 0, step: { pid: list[0]?.id ?? '', set: 0 }, rest: null, after: null, work: null, easy: null,
    sets: Object.fromEntries(list.map((p) => [p.id, firstSets(p, plan ? lastLoadFor(plan, p.display_name, session.date) : null)])),
    warm: warm.length ? 0 : 'done', warmUntil: warm.length ? startedAt + warm[0].seconds * 1000 : null,
    lighter: {}, askWhy: null, feel: {}, weight: {}, unrated: null, was: null, skipWhy: {},
  }
}

/** Where the workout is: the step on screen (the next one still to do, if the coach removed
 *  it), its exercise and its set row. */
export function position(s: LiveState, c: LiveCtx) {
  const steps = stepsOf(c.list, s.sets)
  const cur = steps.find(sameStep(s.step)) ?? nextOpen(c.list, s.sets) ?? steps[steps.length - 1]
  const p = cur ? c.list.find((x) => x.id === cur.pid) : undefined
  const row = cur ? s.sets[cur.pid]?.[cur.set] : undefined
  return { steps, cur, p, row }
}

/** The lighter set to do now, before this lift's first working set (never logged). */
export function lighterNow(s: LiveState, c: LiveCtx): LighterSet | null {
  const { cur, p, row } = position(s, c)
  if (!cur || !p || cur.set !== 0 || closed(row)) return null
  const done = s.lighter[p.id] ?? 0
  const list = c.lighterSets[p.id] ?? []
  return done >= 0 && done < list.length ? list[done] : null
}

/** The exercise on screen is done back to back with another and neither has begun: what each
 *  takes, to fetch now, as there is no time between the two. */
export function pairToFetch(s: LiveState, c: LiveCtx): { p: Prescription; takes: string[] }[] | null {
  const { p } = position(s, c)
  const partner = p && partnerOf(c.list, p.id)
  if (!c.readies || !partner) return null
  const pair = [p, partner].map((x) => ({ p: x, rows: s.sets[x.id] ?? [] }))
  if (pair.some(({ rows }) => !rows.length || rows.some(closed))) return null
  const out = pair.map(({ p: x, rows }, i) => ({ p: x, takes: toHaveReady(x, (i === 0 ? lighterNow(s, c)?.kg : null) ?? num(rows[0].kg)) }))
  return out.some((x) => x.takes.length) ? out : null
}

/** A timed set's countdown, from now: right away, or after a short get-ready. */
function startWork(s: LiveState, c: LiveCtx, at: Step | undefined, lead: boolean): LiveState {
  const x = at && c.list.find((q) => q.id === at.pid)
  const secs = at ? num(s.sets[at.pid]?.[at.set]?.reps ?? '') ?? 0 : 0
  if (!at || !x || !isTimed(x) || secs <= 0) return s
  const start = c.now + (lead ? LEAD_MS : 0)
  return { ...s, work: { start, until: start + secs * 1000, lead } }
}

/** The first side of a timed set on screen, with the other still to do. */
export const onFirstSide = (s: LiveState, p: Prescription): boolean => !!s.work && s.work.first == null && switchesSides(p)

/** Which side a one-sided timed set is on, in words: before it starts, any side will do. */
export const sideWords = (s: LiveState, p: Prescription, ready: boolean): string =>
  !onFirstSide(s, p) ? t`Other side` : ready ? t`Either side first` : t`First side`

/** A timed set's time is up, or it was stopped (`at`), after `seconds`: on to the other side
 *  of a one-sided exercise, or the set is done, with the seconds done on each side. */
function endWork(s: LiveState, c: LiveCtx, at: number, seconds: number): LiveState {
  const { p, row } = position(s, c)
  if (!s.work || !p || !row) return s
  if (onFirstSide(s, p)) {
    const start = at + SWITCH_MS
    return { ...s, work: { start, until: start + (num(row.reps) ?? 0) * 1000, lead: true, first: seconds } }
  }
  return done(s, c, at, Math.max(1, Math.round(s.work.first == null ? seconds : (s.work.first + seconds) / 2)))
}
const secondsOf = (w: Work) => Math.round((w.until - w.start) / 1000)

/** The workout ends here: the clock stops, and so do the rest, any timed set and the easy minutes. */
function finish(s: LiveState, c: LiveCtx): LiveState {
  return { ...s, rest: null, work: null, easy: null, endedAt: c.now }
}

/** Everything stops where it is: the workout's clock, and what is counting down. */
function pause(s: LiveState, c: LiveCtx): LiveState {
  return s.endedAt != null || s.pausedAt != null ? s : { ...s, pausedAt: c.now }
}

/** On again, from a pause or back from the summary: the time since doesn't count, and what
 *  was counting down has as long left as it had. */
function resume(s: LiveState, c: LiveCtx): LiveState {
  const since = s.endedAt ?? s.pausedAt
  if (since == null) return s
  const by = Math.max(0, c.now - since)
  const later = <T extends { until: number }>(x: T | null) => x && { ...x, until: x.until + by }
  return {
    ...s, endedAt: null, pausedAt: null, pausedMs: s.pausedMs + by,
    rest: later(s.rest), easy: later(s.easy), work: s.work && { ...s.work, start: s.work.start + by, until: s.work.until + by },
    warmUntil: s.warmUntil && s.warmUntil + by,
  }
}

/** The reps of a set just done, for the exercise's sets still to do. Reps short of the plan's
 *  lowest don't carry: one hard set isn't the new target for the sets after it. */
function carriedReps(p: Prescription, row: Pick<SetRow, 'reps' | 'range'>): Partial<SetRow> {
  const fellShort = !isTimed(p) && p.rep_low != null && (num(row.reps) ?? p.rep_low) < p.rep_low
  return fellShort ? {} : { reps: row.reps, range: row.range }
}

/** `to` is a set of the exercise done back to back with `p`. */
const inPair = (c: LiveCtx, p: Prescription, to: Step) =>
  !!p.superset_group && to.pid !== p.id && c.list.find((q) => q.id === to.pid)?.superset_group === p.superset_group

/** The rest running, as long as the set just done asks for: reps short of the plan's lowest
 *  make it longer (not between two exercises done back to back: their rest comes after the
 *  pair), and so does a set, or a first weight, they said was too much. */
function hardSetRest(s: LiveState, c: LiveCtx): LiveState {
  const p = s.after && c.list.find((q) => q.id === s.after?.pid)
  if (!s.rest || !s.after || !p) return s
  const row = s.sets[p.id]?.[s.after.set]
  if (!row) return s
  const total = s.rest.total - (s.rest.added ?? 0)
  const short = !isTimed(p) && !inPair(c, p, s.step) && total > 1 ? Math.max(0, (p.rep_low ?? 0) - (num(row.reps) ?? p.rep_low ?? 0)) : 0
  const tooMuch = row.felt === 'hard' || (s.after.set === 0 && s.weight[p.id] === 'heavy')
  const added = hardSetExtra(short) || (tooMuch ? HARD_SET_REST : 0)
  return { ...s, rest: { until: s.rest.until + (added - (s.rest.added ?? 0)) * 1000, total: total + added, ...(added ? { added } : {}), ...(short ? { short } : {}) } }
}

/** This set is done (`at`: when it ended, if not now; `seconds`: how long a timed set
 *  really lasted). */
function done(s: LiveState, c: LiveCtx, at?: number, seconds?: number): LiveState {
  const { cur, p, row } = position(s, c)
  if (!cur || !p || !row) return s
  const rows = s.sets[p.id]
  if (row.done && !s.work) return fixed(s, c, cur)
  // This set is done; its numbers carry to the sets of this exercise still to do.
  const thisRow = seconds != null ? { ...row, reps: String(seconds) } : row
  const sets = { ...s.sets, [p.id]: rows.map((r, k) => (k === cur.set ? { ...thisRow, range: undefined, done: true, skipped: false } : k > cur.set && !closed(r) ? { ...r, kg: row.kg, ...carriedReps(p, row) } : r)) }
  let out: LiveState = { ...s, sets, work: null, askWhy: null }
  const to = nextOpen(c.list, sets, cur)
  if (!to) {
    // Every set done: the last exercise's question is on the summary.
    out = { ...out, after: null }
    // The last thing was short hard efforts: a few easy minutes first, not the summary
    // straight after the hardest moment.
    const easySecs = p.rest_seconds ?? 0
    if (isTimed(p) && p.sets > 1 && easySecs > 0) return { ...out, easy: { until: c.now + easySecs * 1000, total: easySecs } }
    return finish(out, c)
  }
  const secs = (inPair(c, p, to) ? p.rest_after_seconds : p.rest_seconds) ?? 0
  out = { ...out, step: to }
  const lastOfExercise = sets[p.id].every(closed)
  const asks = c.asks && (lastOfExercise || (cur.set === 0 && c.isGuess(p) && !s.weight[p.id] && sets[p.id].some((r) => !closed(r))))
  if (secs > 0 || asks) return hardSetRest({ ...out, after: cur, rest: { until: (at ?? c.now) + secs * 1000, total: Math.max(1, secs) } }, c)
  // No rest (the next exercise of a circuit): a timed one starts after a get-ready.
  return startWork(out, c, to, true)
}

/** Back from a set done earlier, its numbers put right: on to the next set still to do. The
 *  other sets keep theirs, and there is nothing to rest from. */
function fixed(s: LiveState, c: LiveCtx, at: Step): LiveState {
  const to = nextOpen(c.list, s.sets, at)
  return to ? { ...s, work: null, was: null, step: to } : finish({ ...s, was: null }, c)
}

/** Back from a set done earlier, left as it was. */
function cancelFix(s: LiveState, c: LiveCtx): LiveState {
  const { pid, set } = s.step
  const { was } = s
  return was ? fixed({ ...s, sets: { ...s.sets, [pid]: s.sets[pid].map((r, k) => (k === set ? was : r)) } }, c, s.step) : s
}

/** The Done button: a set done; a timed set stopped early counts the seconds really done
 *  (on one side: the other is next), and one still getting ready starts now. */
function tapDone(s: LiveState, c: LiveCtx): LiveState {
  if (!s.work) return done(s, c)
  if (c.now < s.work.start) return { ...s, work: { ...s.work, start: c.now, until: s.work.until - (s.work.start - c.now) } }
  // Time already up (the phone's clock stopped while locked, the watch says so late): it's the whole set.
  if (c.now >= s.work.until) return endWork(s, c, s.work.until, secondsOf(s.work))
  return endWork(s, c, c.now, Math.round((c.now - s.work.start) / 1000))
}

/** Skip this set, or (`whole`) every set of this exercise still to do: nothing was done, so
 *  no rest; the next set is on screen, which asks why once. */
function skip(s: LiveState, c: LiveCtx, whole = false): LiveState {
  const { cur, p } = position(s, c)
  if (!cur || !p) return s
  const sets = { ...s.sets, [p.id]: s.sets[p.id].map((r, k) => (k === cur.set || (whole && !closed(r)) ? { ...r, skipped: true } : r)) }
  let out: LiveState = { ...s, sets, work: null, askWhy: s.skipWhy[p.id] ? s.askWhy : p.id }
  const to = nextOpen(c.list, sets, cur)
  if (!to) return finish(out, c)
  out = { ...out, step: to }
  // Into a circuit's timed station: it starts after a get-ready, like after Done.
  return to.pid !== p.id ? startWork(out, c, to, true) : out
}

/** Why the exercise was skipped (one tap under the next set). */
function skipReason(s: LiveState, _c: LiveCtx, pid: string, why: SkipReason): LiveState {
  return { ...s, skipWhy: { ...s.skipWhy, [pid]: why }, askWhy: null }
}

/** Off the rest to the set it showed as next; a timed one starts counting. `byItself`:
 *  the rest ran out (its last ticks were the get-ready), not tapped away. */
function leaveRest(s: LiveState, c: LiveCtx, byItself = false): LiveState {
  const out = { ...s, rest: null, after: null }
  return startWork(out, c, position(s, c).cur, !byItself)
}

/** The rest, 15 seconds shorter or longer (`by`, in seconds). */
function moveRest(s: LiveState, c: LiveCtx, by: number): LiveState {
  if (!s.rest) return s
  return { ...s, rest: { ...s.rest, until: (by > 0 ? Math.max(c.now, s.rest.until) : s.rest.until) + by * 1000 } }
}

/** The weight or reps typed in for the set on screen. */
function edit(s: LiveState, c: LiveCtx, f: 'kg' | 'reps', v: string): LiveState {
  const { cur, p } = position(s, c)
  if (!cur || !p) return s
  return { ...s, sets: { ...s.sets, [p.id]: s.sets[p.id].map((r, k) => (k === cur.set ? { ...r, [f]: v.replace(/[^\d.,]/g, ''), ...(f === 'reps' ? { range: undefined } : { typed: p.exercise_id }) } : r)) } }
}

/** The weight or reps of any set, as typed (the reps of the set just done, fixed during its rest). */
function editSet(s: LiveState, _c: LiveCtx, pid: string, set: number, f: 'kg' | 'reps', v: string): LiveState {
  const rows = s.sets[pid]
  if (!rows?.[set]) return s
  return { ...s, sets: { ...s.sets, [pid]: rows.map((r, k) => (k === set ? { ...r, [f]: v.replace(/[^\d.,]/g, ''), ...(f === 'reps' ? { range: undefined } : {}) } : r)) } }
}

/** The weight or reps of the set on screen, a step up or down (`by`). */
function bump(s: LiveState, c: LiveCtx, f: 'kg' | 'reps', by: number): LiveState {
  const { row } = position(s, c)
  if (!row) return s
  const n = Math.max(0, Math.round(((num(row[f]) ?? 0) + by) * 10) / 10)
  return edit(s, c, f, n ? String(n) : '')
}

/** A lighter set done: its short rest, if it has one. */
function doneLighter(s: LiveState, c: LiveCtx): LiveState {
  const l = lighterNow(s, c)
  const { p } = position(s, c)
  if (!l || !p) return s
  const out = { ...s, lighter: { ...s.lighter, [p.id]: (s.lighter[p.id] ?? 0) + 1 } }
  const secs = l.rest_seconds ?? 0
  return secs > 0 ? { ...out, after: null, rest: { until: c.now + secs * 1000, total: secs } } : out
}

/** This lift's lighter sets, skipped. */
function skipLighter(s: LiveState, c: LiveCtx): LiveState {
  const { p } = position(s, c)
  return p ? { ...s, lighter: { ...s.lighter, [p.id]: -1 } } : s
}

/** The next warm-up step, or the workout once the last one is done (or `skip`ped). */
function nextWarm(s: LiveState, c: LiveCtx, skipIt = false): LiveState {
  if (typeof s.warm !== 'number') return s
  const to = s.warm + 1
  if (skipIt || to >= c.warmSteps.length) {
    const out: LiveState = { ...s, warm: skipIt ? 'skipped' : 'done', warmUntil: null }
    // A timed first set starts after a get-ready, as after a rest.
    return lighterNow(out, c) ? out : startWork(out, c, position(s, c).cur, true)
  }
  return { ...s, warm: to, warmUntil: c.now + c.warmSteps[to].seconds * 1000 }
}

/** An answer during the rest: a moment to see it taken before the rest moves on. */
function answered(s: LiveState, c: LiveCtx): LiveState {
  return s.rest ? { ...s, rest: { ...s.rest, until: Math.max(s.rest.until, c.now + 1200) } } : s
}

/** How an exercise felt. */
function feel(s: LiveState, c: LiveCtx, pid: string, f: Feel): LiveState {
  return answered({ ...s, feel: { ...s.feel, [pid]: f } }, c)
}

/** Reps more or fewer after a set that felt too easy or too hard, with no weight to change:
 *  what brings it back to the effort asked for (LEFT). */
const FELT_REPS = LEFT.right - LEFT.hard

/** A set still to do, a step harder (`by` 1) or easier (-1) than planned: its weight (a step
 *  for `kg`, the set it's judged from), else its reps or seconds. Never down to nothing. */
function moved(x: Prescription, r: SetRow, by: 1 | -1, kg: number): SetRow {
  if (r.kg !== '') {
    const to = (num(r.kg) ?? 0) + by * fitStep(x, kg)
    return to > 0 ? { ...r, kg: String(to) } : r
  }
  const reps = num(r.reps)
  if (reps == null) return r
  const to = reps + by * (isTimed(x) ? Math.max(1, Math.round(reps / 50)) * 5 : FELT_REPS)
  return to > 0 ? { ...r, reps: String(to), range: undefined } : r
}

/** The sets once `set` felt so: the ones still to do are those of `from`, a step harder or easier. */
function withFelt(x: Prescription, rows: SetRow[], from: SetRow[], set: number, felt?: Felt): SetRow[] {
  return rows.map((r, k) => {
    if (k === set) return { ...r, felt }
    if (closed(r)) return r
    return felt ? moved(x, from[k], felt === 'easy' ? 1 : -1, num(rows[set].kg) ?? 0) : from[k]
  })
}

/** The set just done was too easy or too hard: this exercise's sets still to do move a step,
 *  and a hard one gets a longer rest. The same answer again takes it back. */
function rate(s: LiveState, c: LiveCtx, pid: string, set: number, f: Felt): LiveState {
  const rows = s.sets[pid]
  const row = rows?.[set]
  const x = c.list.find((q) => q.id === pid)
  if (!x || !row?.done) return s
  const from = row.felt && s.unrated ? s.unrated : rows
  const felt = row.felt === f ? undefined : f
  const out = { ...s, sets: { ...s.sets, [pid]: withFelt(x, rows, from, set, felt) }, unrated: felt ? from : null }
  return answered(hardSetRest(out, c), c)
}

/** The reps of the set just done, put right in the rest after it: the sets still to do and
 *  the rest follow as if it had been logged so. (`editSet`, a watch's fix, only changes the
 *  set: a watch alone logs the next ones as it showed them.) */
function fixReps(s: LiveState, c: LiveCtx, v: string): LiveState {
  const x = s.after && c.list.find((q) => q.id === s.after?.pid)
  if (!s.after || !x) return s
  const { pid, set } = s.after
  const out = editSet(s, c, pid, set, 'reps', v)
  const rows = out.sets[pid]
  const { felt } = rows[set]
  const from = (felt && s.unrated ? s.unrated : rows).map((r, k) => (k > set && !closed(r) ? { ...r, ...carriedReps(x, rows[set]) } : r))
  return hardSetRest({ ...out, sets: { ...out.sets, [pid]: withFelt(x, rows, from, set, felt) }, unrated: felt ? from : null }, c)
}

/** How the sets logged for an exercise felt (the heaviest ones): what they said of the whole
 *  exercise if it ended on that weight, else what they said of a set at that weight. */
export function feltAs(rows: SetRow[], said?: Feel): Feel | undefined {
  const done = rows.filter((r) => r.done)
  const kg = (r: SetRow) => num(r.kg) ?? 0
  const top = Math.max(...done.map(kg))
  const rated = done.filter((r) => kg(r) === top && r.felt).pop()?.felt
  return done.length && kg(done[done.length - 1]) === top ? said ?? rated : rated ?? said
}

/** How a first-guess weight felt: the sets still to do move a step, and a weight that was
 *  too heavy gets a longer rest before the next set (once). */
function fit(s: LiveState, c: LiveCtx, pid: string, f: Fit): LiveState {
  const out = answered(hardSetRest({ ...s, weight: { ...s.weight, [pid]: f } }, c), c)
  const x = c.list.find((q) => q.id === pid)
  if (f === 'right' || !x) return out
  const first = num(s.sets[pid]?.[0]?.kg ?? '') ?? 0
  return { ...out, sets: { ...out.sets, [pid]: out.sets[pid].map((r) => (r.done ? r : moved(x, r, f === 'light' ? 1 : -1, first))) } }
}

/** Jump to an exercise: its first set still to do. */
function goTo(s: LiveState, c: LiveCtx, pid: string): LiveState {
  const set = (s.sets[pid] ?? []).findIndex((r) => !closed(r))
  return goToSet(s, c, pid, Math.max(0, set))
}

/** Back to one set of an exercise, done or skipped, to put it right. */
function goToSet(s: LiveState, _c: LiveCtx, pid: string, set: number): LiveState {
  const row = s.sets[pid]?.[set]
  return { ...s, rest: null, after: null, work: null, was: row?.done ? row : null, step: { pid, set } }
}

/** Start the timed set on screen (after a get-ready). */
function startTimed(s: LiveState, c: LiveCtx): LiveState {
  return startWork(s, c, position(s, c).cur, true)
}

/** The time ran out on whatever is counting down: the next warm-up step, the summary after
 *  the easy minutes, the next set after a rest (unless `asking`: its question waits for an
 *  answer), or a timed set done. */
function tick(s: LiveState, c: LiveCtx, asking: boolean): LiveState {
  if (s.endedAt != null || s.pausedAt != null) return s
  if (typeof s.warm === 'number' && c.warmSteps[s.warm]) return s.warmUntil && c.now >= s.warmUntil ? nextWarm(s, c) : s
  if (s.easy) return c.now >= s.easy.until ? finish(s, c) : s
  if (s.rest) return c.now >= s.rest.until && !asking ? leaveRest(s, c, true) : s
  if (s.work && c.now >= s.work.until) return endWork(s, c, s.work.until, secondsOf(s.work))
  return s
}

/** Every action, by name: what the phone's buttons and a watch's taps both call. */
export const actions = {
  done: tapDone, skip, skipReason, leaveRest, moveRest, finish, resume, edit, editSet, fixReps, bump,
  doneLighter, skipLighter, nextWarm, feel, fit, rate, goTo, goToSet, cancelFix, startTimed, tick, pause,
}
export type LiveAction = keyof typeof actions
export type ArgsOf<K extends LiveAction> = (typeof actions)[K] extends (s: LiveState, c: LiveCtx, ...a: infer A) => LiveState ? A : never

/** Runs one named action on the state. Any of them but the clock's own ends a pause. */
export function apply<K extends LiveAction>(s: LiveState, c: LiveCtx, k: K, ...a: ArgsOf<K>): LiveState {
  if (s.pausedAt != null && k !== 'tick' && k !== 'pause') s = resume(s, c)
  return (actions[k] as unknown as (s: LiveState, c: LiveCtx, ...a: ArgsOf<K>) => LiveState)(s, c, ...a)
}
