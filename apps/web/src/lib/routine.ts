/** The daily mobility routine on this device: its last state (so Today opens drawn the way it
 *  will stay, and it can be done without a connection), a routine left part-way, and what was
 *  done but couldn't be sent yet. */
import { useCallback, useEffect, useState } from 'react'
import { HttpError, getRoutine, routineDone } from '../api'
import { accountId } from '../auth'
import type { Routine, RoutineBuilt, RoutineDone, RoutineItem } from '../types'
import { useFeatureState } from './features'
import { isoDay } from './plan'

const ROUTINE_RUN_KEY = 'alpeak.routineRun'
const KEY = 'alpeak.routine'

/** A routine left part-way: what was on it that day, and where they were. */
export interface RoutineRun {
  day: string
  short: boolean
  items: RoutineItem[]
  at: number
  /** Time spent so far, in seconds. */
  spent: number
  done: string[]
  changed: Record<string, number>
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
  return k && k.owner === accountId() && k.state ? k : null
}
function keep(state: Routine, unsent: RoutineDone[]): void {
  // Never the plan: it has its own copy on the device.
  write(KEY, { owner: accountId(), day: isoDay(), state: { ...state, plan: null }, unsent })
}

export function forgetRoutine(): void {
  write(KEY, null)
  write(ROUTINE_RUN_KEY, null)
}

export const saveRun = (run: RoutineRun | null) => write(ROUTINE_RUN_KEY, run)
/** Today's routine left part-way. */
export function savedRun(): RoutineRun | null {
  const run = read<RoutineRun>(ROUTINE_RUN_KEY)
  return run && run.day === isoDay() && run.at < steps(run.items).length ? run : null
}

/** One go at an exercise: one side, one round. */
export interface Step { item: RoutineItem; index: number; side: 0 | 1 | 2; round: number }

/** The routine one go at a time. `side`: 0 for both at once, else the first or the second. */
export function steps(items: RoutineItem[]): Step[] {
  return items.flatMap((item, index) => Array.from({ length: item.rounds }, (_, r) =>
    (item.sides ? [1, 2] as const : [0] as const).map((side) => ({ item, index, side, round: r + 1 }))).flat())
}

export const minutesOf = (seconds: number) => Math.max(1, Math.round(seconds / 60))
export const minutesOn = (built: RoutineBuilt) => minutesOf(built.seconds)

/** Yesterday's state shows the routine, but nothing about today. */
function carriedOver(k: Kept): Routine {
  if (k.day === isoDay() || !k.state.today) return k.state
  return { ...k.state, today: { ...k.state.today, day: isoDay(), feel: null, area: null, done: [], finished: false, minutes: 0 } }
}

/** What they did, kept until the server has it. */
async function send(done: RoutineDone): Promise<Routine | null> {
  const k = kept()
  const waiting = [...(k?.unsent ?? []), done]
  let state: Routine | null = null
  while (waiting.length) {
    try {
      state = await routineDone(waiting[0])
      waiting.shift()
    } catch (e) {
      // Refused for good (too old, routine turned off): asking again changes nothing.
      if (e instanceof HttpError && e.status >= 400 && e.status < 500 && e.status !== 401) { waiting.shift(); continue }
      break
    }
  }
  if (state) keep(state, waiting)
  else if (k) write(KEY, { ...k, unsent: waiting })
  return state
}

/** Their routine. Undefined until known, null where there is none to have (switched off). */
export function useRoutine(offline: boolean, backOnScreen: number) {
  const on = useFeatureState('mobility_routine')
  const [state, setState] = useState<Routine | null | undefined>(() => { const k = kept(); return k ? carriedOver(k) : undefined })
  const save = useCallback((next: Routine) => { keep(next, kept()?.unsent ?? []); setState(next) }, [])
  useEffect(() => {
    if (!on || offline) return
    let live = true
    const waiting = kept()?.unsent ?? []
    if (waiting.length) { const k = kept(); if (k) write(KEY, { ...k, unsent: waiting.slice(0, -1) }) }
    const ask = waiting.length ? send(waiting[waiting.length - 1]).then(() => getRoutine(isoDay())) : getRoutine(isoDay())
    ask.then((r) => { if (live) save(r) }).catch((e) => {
      if (live && e instanceof HttpError && e.status === 404) { forgetRoutine(); setState(null) }
      else if (live) setState((s) => s ?? null)
    })
    return () => { live = false }
  }, [on, offline, backOnScreen, save])
  const did = useCallback(async (done: RoutineDone) => {
    // Shown at once, whether or not it can be sent now.
    setState((s) => s && s.today && done.done.length ? {
      ...s,
      today: { ...s.today, done: [...new Set([...s.today.done, ...done.done])], finished: s.today.finished || done.finished, minutes: Math.max(s.today.minutes, done.minutes) },
      week: [...new Set([...s.week, done.day])],
    } : s)
    const next = await send(done)
    if (next) setState(next)
  }, [])
  return { routine: on === false ? null : on === undefined ? undefined : state, save, did }
}
