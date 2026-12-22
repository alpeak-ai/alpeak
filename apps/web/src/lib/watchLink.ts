import { useEffect, useRef } from 'react'
import { flushSync } from 'react-dom'
import { t } from '@lingui/core/macro'
import { Capacitor, registerPlugin, type PluginListenerHandle } from '@capacitor/core'
import { formatNumber } from '../i18n'
import type { ExerciseHowTo, Prescription, SkipReason } from '../types'
import { fmtWork, isTimed } from './plan'
import { SKIP_REASONS, skipReasonLabel } from './skips'
import { loopLength, poseAt, solve, type Joint, type Movement, type Part } from '../figure/skeleton'
import { apply, closed, lighterNow, num, position, repsText, type ArgsOf, type LiveAction, type LiveCtx, type LiveState, type SetRow } from './liveWorkout'

/** A watch that shows the live workout and sends its button presses back, so the workout can
 *  be followed and moved on from the wrist with the phone in a bag. Brand-neutral: the store
 *  app adds a native plugin named WatchLink (a Garmin watch app today); without it (the web
 *  app, a self-hosted build) nothing here runs.
 *
 *  The phone stays the source of truth. It sends what the watch shows as ready-made words in
 *  the person's language (the same words as the phone's screen), and the watch sends back
 *  the name of an action from lib/liveWorkout with its arguments.
 *
 *  The link is slow (~2 s there and back) and drops messages, and a Garmin watch app can
 *  freeze when messages cross on it (Garmin bug CIQQA-4866). So the two take turns: the watch
 *  sends its presses in one message, the phone answers with one message holding everything
 *  (the screen, and what the watch lacks: its words, a stick figure). The watch sends a press
 *  again until an answer names it (`got`). Nothing on the way from a press to its answer
 *  waits for a timer: a locked phone's timers stop. */

interface WatchLinkPlugin {
  /** The workout starts: open the watch app, and keep the link alive while the phone is locked. */
  start(o: { title: string }): Promise<void>
  send(o: { message: string }): Promise<void>
  /** The workout is over (saved or thrown away) or the screen closed. */
  stop(): Promise<void>
  addListener(e: 'message', f: (m: { message: string }) => void): Promise<PluginListenerHandle>
}
const WatchLink = registerPlugin<WatchLinkPlugin>('WatchLink')
/** The link to use: a stand-in set on the page (`window.alpeakWatchLink`, for tests: the
 *  browser tests and the watch simulator use one), or the app's native plugin, or none. */
function watchLink(): WatchLinkPlugin | null {
  const standIn = (globalThis as { alpeakWatchLink?: WatchLinkPlugin }).alpeakWatchLink
  return standIn ?? (Capacitor.isPluginAvailable('WatchLink') ? WatchLink : null)
}

/** What the watch shows now. Times are ms since epoch (both clocks follow the phone's). */
export interface WatchView {
  k: 's'
  /** Goes up with every new screen (screenKey), not with a value changed on it: a press made
   *  on an older screen is dropped. */
  v: number
  scr: 'warm' | 'set' | 'work' | 'lighter' | 'rest' | 'easy' | 'done'
  /** The workout clock's start, and the countdown on screen (end, full length in seconds). */
  t0: number
  end?: number
  tot?: number
  /** A timed set's get-ready ends here. */
  go?: number
  name: string
  /** For the stick figure (the watch draws it from the phone's movement data), with the
   *  coach's one cue and where to feel it, once the phone has them. */
  ex?: string
  cue?: string
  feel?: string
  line?: string
  big?: string
  small?: string
  /** The weight on screen as a number, and one step up or down (the phone's own steps). */
  kg?: number
  step?: number
  /** Rest: what was just done (and which set it was, with its reps, for Up/Down to fix them),
   *  and what comes next. */
  last?: string
  fix?: { pid: string; set: number; reps: number }
  nextLabel?: string
  /** The rest leads to another exercise (the watch shows its figure). */
  newEx?: boolean
  next?: string
  nextWhat?: string
  /** A question over the screen, its choices, and the action each one runs. */
  ask?: { q: string; opts: string[]; act: LiveAction; args: unknown[][] }
  /** Share of the sets behind them, 0 to 1. */
  prog: number
  /** The screen the watch's main button (LAP) leads to, worked out on the phone at `at`: the
   *  watch shows it the moment LAP is pressed (its times moved to that moment) instead of
   *  waiting ~2 s for the phone's answer, which then replaces it. */
  then?: WatchView & { at: number; a: LiveAction }
}

/** One press from the watch: an action by name, the state it saw, and an id so a resend is
 *  run once. */
type WatchPress = { id: string; v: number; a: LiveAction; args?: unknown[] }
/** From the watch: its app opened, or the presses not answered yet, oldest first. */
type FromWatch = { k: 'hello' } | { k: 'a'; p: WatchPress[] }

/** Presses that move the workout on: dropped if the watch saw an older screen, so a press
 *  that crossed a change on the phone can't skip a set nobody meant to skip. The others set a
 *  value (a weight, an answer) or end the workout, and mean the same whenever they arrive. */
const MOVES = new Set<LiveAction>(['done', 'skip', 'leaveRest', 'nextWarm', 'doneLighter', 'skipLighter', 'resume', 'startTimed'])
const FROM_WATCH = new Set<LiveAction>([...MOVES, 'finish', 'edit', 'editSet', 'fit', 'feel', 'skipReason', 'moveRest'])

/** Which screen the workout is on: the same while only values on it change. */
export function screenKey(s: LiveState, c: Omit<LiveCtx, 'now'>): string {
  const { cur, p } = position(s, { ...c, now: 0 })
  return JSON.stringify([s.endedAt != null, s.warm, cur, p?.exercise_id, s.lighter, !!s.rest, !!s.work, !!s.easy])
}

/** The words the watch shows on its own screens (its menu, the finish question), once per
 *  connection. */
function labels() {
  return {
    rest: t`Rest`, go: t`Go`, menu: [t`Resume`, t`How to`, t`Skip set`, t`Skip exercise`, t`Finish`],
    save: t`Save workout`, keep: t`Keep going`, saved: t`Workout logged`,
    ready: t`Get ready`, warm: t`Warm-up`, done: t`Workout done`, open: t`Start`,
  }
}

export function watchView(s: LiveState, c: Omit<LiveCtx, 'now'>, v: number, weightStepOf: (p: Prescription, kg: number) => number,
  tips: Record<string, ExerciseHowTo | null> = {}): WatchView {
  const { cur, p, row } = position(s, { ...c, now: 0 })
  const all = c.list.reduce((n, x) => n + (s.sets[x.id] ?? []).length, 0)
  const doneN = c.list.reduce((n, x) => n + (s.sets[x.id] ?? []).filter(closed).length, 0)
  const base = { k: 's' as const, v, t0: s.startedAt, prog: all ? doneN / all : 0 }
  if (s.endedAt != null) return { ...base, scr: 'done', name: '' }
  if (typeof s.warm === 'number' && c.warmSteps[s.warm]) {
    const ws = c.warmSteps[s.warm]
    const up = c.warmSteps[s.warm + 1]
    return { ...base, scr: 'warm', name: ws.name, ex: ws.exercise_id, end: s.warmUntil ?? undefined, tot: ws.seconds,
      nextLabel: t`Next`, next: up ? up.name : c.list[0]?.display_name }
  }
  if (!cur || !p || !row) return { ...base, scr: 'done', name: '' }
  const tip = tips[p.exercise_id]
  const how = { cue: tip?.cue ?? undefined, feel: tip?.feel ? t`Feel it in ${tip.feel}.` : undefined }
  const rows = s.sets[p.id] ?? []
  const kg = num(row.kg)
  const timed = isTimed(p)
  const what = (r: SetRow) => timed ? fmtWork(num(r.reps) ?? 0)
    : r.kg ? t`${formatNumber(num(r.kg) ?? 0)} kg × ${repsText(r)}` : t`${repsText(r)} reps`
  if (s.easy) return { ...base, scr: 'easy', name: t`Easy to finish`, end: s.easy.until, tot: s.easy.total, small: t`${p.display_name}, at an easy pace` }
  const light = lighterNow(s, { ...c, now: 0 })
  if (s.rest) {
    const just = s.after ? c.list.find((x) => x.id === s.after?.pid) : undefined
    const justRows = just ? s.sets[just.id] ?? [] : []
    const askFit = !!just && s.after?.set === 0 && c.isGuess(just) && !s.weight[just.id] && justRows.some((r) => !closed(r))
    const askFeel = !!just && justRows.every(closed) && justRows.some((r) => r.done) && !s.feel[just.id]
    const ask = askFit && just
      ? { q: t`How was that weight?`, opts: [t`Too light`, t`Right`, t`Too heavy`], act: 'fit' as const, args: ['light', 'right', 'heavy'].map((f) => [just.id, f]) }
      : askFeel && just
        ? { q: t`How did ${just.display_name} feel?`, opts: [t`Too easy`, t`About right`, t`Too hard`], act: 'feel' as const, args: ['easy', 'right', 'hard'].map((f) => [just.id, f]) }
        : undefined
    const lastRow = just && s.after ? justRows[s.after.set] : undefined
    return {
      ...base, ...how, scr: 'rest', name: p.display_name, ex: p.exercise_id, end: s.rest.until, tot: s.rest.total,
      last: lastRow?.done ? what(lastRow) : undefined,
      fix: lastRow?.done && just && s.after && !isTimed(just) ? { pid: just.id, set: s.after.set, reps: num(lastRow.reps) ?? 0 } : undefined,
      nextLabel: just && just.id !== p.id ? t`Next exercise` : t`Next set`,
      newEx: !!just && just.id !== p.id,
      next: just && just.id !== p.id ? p.display_name : t`Set ${cur.set + 1} of ${rows.length}`,
      nextWhat: light ? t`${formatNumber(light.kg)} kg × ${light.reps}` : what(row),
      ask,
    }
  }
  const whyOf = s.askWhy && !s.skipWhy[s.askWhy] ? c.list.find((x) => x.id === s.askWhy) : undefined
  const why = whyOf
    ? { q: t`Why skip ${whyOf.display_name}?`, opts: SKIP_REASONS.map(skipReasonLabel), act: 'skipReason' as const, args: SKIP_REASONS.map((w: SkipReason) => [whyOf.id, w]) }
    : undefined
  if (light) return { ...base, scr: 'lighter', name: p.display_name, ex: p.exercise_id, big: t`${formatNumber(light.kg)} kg × ${light.reps}` }
  return {
    ...base, ...how, scr: timed && s.work ? 'work' : 'set', name: p.display_name, ex: p.exercise_id,
    line: t`Set ${cur.set + 1} of ${rows.length}`,
    big: timed ? fmtWork(num(row.reps) ?? 0) : kg != null && row.kg !== '' ? `${formatNumber(kg)} kg` : t`${repsText(row)} reps`,
    small: !timed && row.kg !== '' ? t`${repsText(row)} reps` : undefined,
    kg: !timed && kg != null ? kg : undefined, step: !timed && kg != null ? weightStepOf(p, kg) : undefined,
    end: s.work?.until, go: s.work?.start, tot: timed ? num(row.reps) ?? undefined : undefined,
    ask: why,
  }
}

/** What LAP runs on a screen (garmin/app WorkoutDelegate.onBack does the same), once any
 *  question over it is answered. */
function lapAction(w: WatchView): LiveAction | null {
  switch (w.scr) {
    case 'warm': return 'nextWarm'
    case 'lighter': return 'doneLighter'
    case 'rest': return 'leaveRest'
    case 'easy': return 'finish'
    case 'work': return 'done'
    case 'set': return w.tot != null && w.kg == null ? 'startTimed' : 'done'
    default: return null
  }
}

/** The watch's screen, with the one LAP leads to (actions are pure, so the phone can run
 *  LAP's ahead of time on a copy). */
export function watchViewAhead(s: LiveState, c: Omit<LiveCtx, 'now'>, v: number, weightStepOf: (p: Prescription, kg: number) => number,
  tips: Record<string, ExerciseHowTo | null>, now: number): WatchView {
  const view = watchView(s, c, v, weightStepOf, tips)
  const a = lapAction(view)
  if (!a) return view
  const after = (apply as (s: LiveState, c: LiveCtx, k: LiveAction) => LiveState)(s, { ...c, now }, a)
  return after === s ? view : { ...view, then: { ...watchView(after, c, v + 1, weightStepOf, tips), at: now, a } }
}

/** The joints a figure message lists for each frame, in this order (x, y each). */
const JOINTS: Joint[] = ['hip', 'neck', 'head', 'hipN', 'kneeN', 'ankleN', 'toeN', 'hipF', 'kneeF', 'ankleF', 'toeF',
  'shoulderN', 'elbowN', 'handN', 'shoulderF', 'elbowF', 'handF']
const MAX_FRAMES = 16

/** An exercise's stick figure for the watch: the phone's own movement, played through once and
 *  written down as joint positions at a few frames a second (the watch only draws lines). */
export function figureMessage(ex: string, m: Movement) {
  const total = loopLength(m)
  const n = total > 0 ? Math.min(MAX_FRAMES, Math.max(2, Math.round(total * 6))) : 1
  const view = m.view ?? 'side'
  const frames = Array.from({ length: n }, (_, i) => {
    const body = solve(poseAt(m, (i / n) * total), view).body
    return JOINTS.flatMap((j) => [Math.round(body[j][0]), Math.round(body[j][1])])
  })
  const work: Part[] = m.work
  return { ex, box: m.box ?? [0, 0, 260, 200], ms: total > 0 ? Math.round((total * 1000) / n) : 0, side: view === 'side', work, frames }
}

/** What makes a screen worth sending by itself: not the how-to lines (they come a moment
 *  later and go along with the next message), nor `then`, which follows from the rest. */
const gist = (view: WatchView) => JSON.stringify({ ...view, cue: undefined, feel: undefined, then: undefined })

/** Keeps a watch in step with the live workout while the screen is open: sends each new
 *  state (one message at a time, the latest wins) and runs the presses that come back. */
export function useWatchLink(view: WatchView, title: string, run: <K extends LiveAction>(k: K, ...a: ArgsOf<K>) => void, figures: Record<string, Movement> | null) {
  const figs = useRef(figures)
  figs.current = figures
  const latest = useRef(view)
  latest.current = view
  const runRef = useRef(run)
  runRef.current = run
  const push = useRef<(() => void) | null>(null)

  useEffect(() => {
    const WatchLink = watchLink()
    if (!WatchLink) return
    let live = true
    let busy = false
    /** Presses are being run: one answer goes once all of them are. */
    let running = false
    /** A press or a hello wants an answer, even with nothing new to show. */
    let owed = false
    let shown = ''
    let got: string | undefined
    let labelled = false
    const seen = new Set<string>()
    const sentFigs = new Set<string>()
    const send = () => {
      if (!live || busy || running || (!owed && gist(latest.current) === shown)) return
      const view = latest.current
      const now = gist(view)
      const withLabels = !labelled
      const newFigs = [...new Set([view.ex, view.then?.ex])].filter((ex): ex is string => !!ex && !sentFigs.has(ex) && !!figs.current?.[ex])
      const message = JSON.stringify({ ...view, got, l: withLabels ? labels() : undefined,
        figs: newFigs.length ? newFigs.map((ex) => figureMessage(ex, figs.current![ex])) : undefined })
      busy = true
      owed = false
      WatchLink.send({ message }).then(() => {
        busy = false
        shown = now
        if (withLabels) labelled = true
        newFigs.forEach((ex) => sentFigs.add(ex))
        send()
      }, () => {
        // Lost: the latest state goes again in a moment (sooner if the watch asks again).
        busy = false
        shown = ''
        setTimeout(send, 2000)
      })
    }
    push.current = send
    let handle: PluginListenerHandle | null = null
    void WatchLink.addListener('message', ({ message }) => {
      let m: FromWatch
      try { m = JSON.parse(message) } catch { return }
      if (m.k === 'hello') { sentFigs.clear(); labelled = false }
      else if (m.k !== 'a' || !Array.isArray(m.p)) return
      else {
        running = true
        for (const x of m.p) {
          if (!x.id || seen.has(x.id)) continue
          seen.add(x.id)
          got = x.id
          // Pressed on a screen the phone has left: dropped, the answer says where the phone is.
          if (!FROM_WATCH.has(x.a) || (MOVES.has(x.a) && x.v !== latest.current.v)) continue
          // Drawn at once, so the next press and the answer see it.
          flushSync(() => (runRef.current as (k: LiveAction, ...a: unknown[]) => void)(x.a, ...(x.args ?? [])))
        }
        running = false
      }
      owed = true
      send()
    }).then((h) => { if (live) handle = h; else void h.remove() })
    void WatchLink.start({ title }).catch(() => {})
    return () => {
      live = false
      push.current = null
      void handle?.remove()
      void WatchLink.stop().catch(() => {})
    }
  }, []) // eslint-disable-line react-hooks/exhaustive-deps

  useEffect(() => { push.current?.() }, [view])
}
