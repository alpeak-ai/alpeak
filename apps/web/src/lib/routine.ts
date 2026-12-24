/** The daily routine on this device: its last state (so Today opens drawn the way it
 *  will stay, and it can be done without a connection), a routine left part-way, and what was
 *  done but couldn't be sent yet. */
import { useCallback, useEffect, useState } from 'react'
import { HttpError, getRoutine, routineDone } from '../api'
import { accountId } from '../auth'
import type { Routine, RoutineAfter, RoutineDone, RoutineItem } from '../types'
import { useFeatureState } from './features'
import { isoDay, weekStart } from './plan'

const ROUTINE_RUN_KEY = 'alpeak.routineRun'
const KEY = 'alpeak.routine'

/** A routine left part-way: what was on it that day, and where they were. */
export interface RoutineRun {
  day: string
  /** Where they feel it, and what that makes the question after. */
  areas: string[]
  ask: string
  items: RoutineItem[]
  at: number
  /** Time spent so far, in seconds. */
  spent: number
  done: string[]
  changed: Record<string, number>
  liked: Record<string, boolean>
  hidden: string[]
}

interface Kept { owner: string; day: string; state: Routine; unsent: RoutineDone[] }

function read<T>(key: string): T | null {
  try {
    const raw = localStorage.getItem(key)
    return raw ? JSON.parse(raw) as T : null
  } catch { return null }
}
function write(key: string, value: unknown): void {
  try {
    if (value === null) localStorage.removeItem(key)
    else localStorage.setItem(key, JSON.stringify(value))
  } catch { /* storage full or blocked */ }
}
function kept(): Kept | null {
  const k = read<Kept>(KEY)
  // `started`: a copy an older version of the app left has another shape.
  return k && k.owner === accountId() && k.state?.started !== undefined ? k : null
}
function keep(state: Routine, unsent: RoutineDone[]): void {
  // Never the plan: it has its own copy on the device.
  write(KEY, { owner: accountId(), day: state.today.day, state: { ...state, plan: null }, unsent })
}

export function forgetRoutine(): void {
  write(KEY, null)
  write(ROUTINE_RUN_KEY, null)
}

export const saveRun = (run: RoutineRun | null) => write(ROUTINE_RUN_KEY, run)
/** Today's routine left part-way. */
export function savedRun(): RoutineRun | null {
  const run = read<RoutineRun>(ROUTINE_RUN_KEY)
  return run && run.areas && run.day === isoDay() && run.at < steps(run.items).length ? run : null
}
/** What a run did, as the server takes it. */
export const runDone = (r: RoutineRun, finished: boolean, after?: RoutineAfter): RoutineDone => ({
  day: r.day, areas: r.areas, done: r.done, minutes: minutesOf(r.spent), finished, after, changed: r.changed, liked: r.liked, hidden: r.hidden,
})
/** Today's routine changed (where they feel it, how long it is), or its day is over: what was left
 *  part-way goes, and what they did of it is returned to be sent. */
export function dropRun(): RoutineDone | null {
  const run = read<RoutineRun>(ROUTINE_RUN_KEY)
  saveRun(null)
  return run?.areas && run.done.length ? runDone(run, false) : null
}

/** One go at an exercise: one side, one round. */
export interface Step { item: RoutineItem; index: number; side: 0 | 1 | 2; round: number }

/** The routine one go at a time. `side`: 0 for both at once, else the first or the second. */
export function steps(items: RoutineItem[]): Step[] {
  return items.flatMap((item, index) => Array.from({ length: item.rounds }, (_, r) =>
    (item.sides ? [1, 2] as const : [0] as const).map((side) => ({ item, index, side, round: r + 1 }))).flat())
}

export const minutesOf = (seconds: number) => Math.max(1, Math.round(seconds / 60))
/** How long it is, in the minutes they asked for when it's within one of them. */
export const minutesOn = (built: { seconds: number }, asked: number) => Math.abs(built.seconds - asked * 60) <= 60 ? asked : minutesOf(built.seconds)

/** Yesterday's state shows the routine, but nothing that was about that day. */
function carriedOver(k: Kept): Routine {
  const { today, days } = k.state
  if (k.day === isoDay()) return k.state
  const monday = weekStart(isoDay())
  return {
    ...k.state,
    today: { ...today, day: isoDay(), worse: false, done: [], finished: false, minutes: 0, after: null, eased: false, changed: '' },
    days: days.filter((d) => d >= monday),
  }
}

/** The state with what they just did in it, before the server knows. */
function withDone(s: Routine, done: RoutineDone): Routine {
  if (s.today.day !== done.day || !done.done.length) return s
  const today = { ...s.today, done: [...new Set([...s.today.done, ...done.done])], finished: s.today.finished || done.finished, minutes: Math.max(s.today.minutes, done.minutes), after: done.after ?? s.today.after }
  return { ...s, started: true, today, days: [...new Set([...s.days, done.day])] }
}

/** Sends what is waiting, oldest first and one at a time; each stays on the device until the
 *  server has it. Resolves to the last state it answered with. */
let sending: Promise<Routine | null> | null = null
function flush(): Promise<Routine | null> {
  sending ??= (async () => {
    let state: Routine | null = null
    for (let k = kept(); k?.unsent.length; k = kept()) {
      try {
        state = await routineDone(k.unsent[0])
      } catch (e) {
        // Refused for good (too long ago): asking again changes nothing. Anything else waits.
        if (!(e instanceof HttpError && e.status === 422)) break
      }
      const now = kept()
      if (!now) break
      const rest = now.unsent.slice(1)
      keep(state?.today.day === isoDay() && !rest.length ? state : now.state, rest)
    }
    return kept()?.unsent.length ? null : state
  })().finally(() => { sending = null })
  return sending
}

/** Their routine. Undefined until known, null where there is none to have (switched off). */
export function useRoutine(offline: boolean, backOnScreen: number) {
  const on = useFeatureState('mobility_routine')
  const [state, setState] = useState<Routine | null | undefined>(() => { const k = kept(); return k ? carriedOver(k) : undefined })
  const save = useCallback((next: Routine) => { keep(next, kept()?.unsent ?? []); setState(next) }, [])
  const did = useCallback(async (done: RoutineDone) => {
    const k = kept()
    if (!k) return
    const next = withDone(k.state, done)
    keep(next, [...k.unsent, done])
    setState(next)
    const answered = await flush()
    if (answered?.today.day === isoDay()) setState(answered)
  }, [])
  useEffect(() => {
    if (!on || offline) return
    let live = true
    const left = savedRun() ? null : dropRun()
    const ask = async () => {
      if (left) await did(left)
      else await flush()
      return getRoutine(isoDay())
    }
    ask().then((r) => { if (live) save(r) }).catch((e) => {
      if (live && e instanceof HttpError && e.status === 404) setState(null)
      else if (live) setState((s) => s ?? null)
    })
    return () => { live = false }
  }, [on, offline, backOnScreen, save, did])
  return { routine: on === false ? null : on === undefined ? undefined : state, save, did }
}
