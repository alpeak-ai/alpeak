import { useEffect, useRef } from 'react'
import { t } from '@lingui/core/macro'
import { Capacitor, registerPlugin, type PluginListenerHandle } from '@capacitor/core'
import { formatNumber } from '../i18n'
import type { ExerciseHowTo, Prescription, SkipReason } from '../types'
import { fmtWork, isTimed } from './plan'
import { SKIP_REASONS, skipReasonLabel } from './skips'
import { loopLength, poseAt, solve, type Joint, type Movement, type Part } from '../figure/skeleton'
import { apply, closed, lighterNow, num, position, type ArgsOf, type LiveAction, type LiveCtx, type LiveState } from './liveWorkout'

/** A watch that shows the live workout and sends its button presses back, so the workout can
 *  be followed and moved on from the wrist with the phone in a bag. Brand-neutral: the store
 *  app adds a native plugin named WatchLink (a Garmin watch app today); without it (the web
 *  app, a self-hosted build) nothing here runs.
 *
 *  The phone stays the source of truth. It sends what the watch shows as ready-made words in
 *  the person's language (the same words as the phone's screen), and the watch sends back
 *  the name of an action from lib/liveWorkout with its arguments. The link is slow (about one
 *  message a second, ~2 s there and back), so the phone keeps one message in flight and only
 *  the latest state goes next. */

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
  /** Goes up with every change: a press made on an older screen is dropped. */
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
type WatchPress = { k: 'a'; id: string; v: number; a: LiveAction; args?: unknown[] }

/** Presses that move the workout on: dropped if the watch saw an older screen, so a press
 *  that crossed a change on the phone can't skip a set nobody meant to skip. The others set a
 *  value (a weight, an answer) and are safe to apply whenever they arrive. */
const MOVES = new Set<LiveAction>(['done', 'skip', 'leaveRest', 'nextWarm', 'doneLighter', 'skipLighter', 'finish', 'resume', 'startTimed'])
const FROM_WATCH = new Set<LiveAction>([...MOVES, 'edit', 'editSet', 'fit', 'feel', 'skipReason', 'moveRest'])

/** The words the watch shows on its own screens (its menu, the finish question), once per
 *  connection. */
function labels() {
  return {
    k: 'l',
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
  const what = (r: { kg: string; reps: string }) => timed ? fmtWork(num(r.reps) ?? 0)
    : r.kg ? t`${formatNumber(num(r.kg) ?? 0)} kg × ${r.reps}` : t`${r.reps} reps`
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
      next: t`${p.display_name} · set ${cur.set + 1} of ${rows.length}`,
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
    big: timed ? fmtWork(num(row.reps) ?? 0) : kg != null && row.kg !== '' ? `${formatNumber(kg)} kg` : t`${row.reps} reps`,
    small: !timed && row.kg !== '' ? t`${row.reps} reps` : undefined,
    kg: !timed && kg != null ? kg : undefined, step: !timed && kg != null ? weightStepOf(p, kg) : undefined,
    end: s.work?.until, go: s.work?.start, tot: timed ? num(row.reps) ?? undefined : undefined,
    ask: why,
  }
}

/** What LAP runs on a screen (garmin/app WorkoutDelegate.onBack does the same); none while a
 *  question is up (LAP answers it). */
function lapAction(w: WatchView): LiveAction | null {
  if (w.ask) return null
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
  return { k: 'f', ex, box: m.box ?? [0, 0, 260, 200], ms: total > 0 ? Math.round((total * 1000) / n) : 0, side: view === 'side', work, frames }
}

/** Keeps a watch in step with the live workout while the screen is open: sends each new
 *  state (one message at a time, the latest wins) and runs the presses that come back. */
export function useWatchLink(view: WatchView, title: string, run: <K extends LiveAction>(k: K, ...a: ArgsOf<K>) => void, figures: Record<string, Movement> | null) {
  const figs = useRef(figures)
  figs.current = figures
  const latest = useRef(view)
  latest.current = view
  const runRef = useRef(run)
  runRef.current = run
  const link = useRef<{ busy: boolean; dirty: boolean; seen: Set<string>; sentFigs: Set<string>; push: () => void } | null>(null)

  useEffect(() => {
    const WatchLink = watchLink()
    if (!WatchLink) return
    let live = true
    const st = { busy: false, dirty: false, seen: new Set<string>(), sentFigs: new Set<string>(), push: () => {} }
    const send = (m: unknown) => WatchLink.send({ message: JSON.stringify(m) }).then(() => true, () => false)
    st.push = () => {
      if (st.busy) { st.dirty = true; return }
      st.busy = true
      // The exercise on screen (or next, in a rest) gets its figure first, once per connection.
      const ex = latest.current.ex
      const fig = ex && !st.sentFigs.has(ex) ? figs.current?.[ex] : undefined
      if (ex && fig) st.sentFigs.add(ex)
      st.dirty = !!fig
      void send(fig && ex ? figureMessage(ex, fig) : latest.current).then((ok) => {
        if (!ok && ex && fig) st.sentFigs.delete(ex)
        // A lost message is sent again (the latest state) after a moment, or the watch
        // would stay on a screen the phone has left.
        setTimeout(() => {
          st.busy = false
          if (live && (st.dirty || !ok)) st.push()
        }, ok ? 0 : 2000)
      })
    }
    link.current = st
    let handle: PluginListenerHandle | null = null
    void WatchLink.addListener('message', ({ message }) => {
      let m: Partial<Omit<WatchPress, 'k'>> & { k?: string }
      try { m = JSON.parse(message) } catch { return }
      if (m.k === 'hello') { st.sentFigs.clear(); void send(labels()); st.push(); return }
      if (m.k !== 'a' || !m.id || !m.a || st.seen.has(m.id) || !FROM_WATCH.has(m.a)) return
      st.seen.add(m.id)
      // Pressed on a screen the phone has left: the watch gets where the phone is now.
      if (MOVES.has(m.a) && m.v !== latest.current.v) { st.push(); return }
      ;(runRef.current as (k: LiveAction, ...a: unknown[]) => void)(m.a, ...(m.args ?? []))
    }).then((h) => { if (live) handle = h; else void h.remove() })
    void WatchLink.start({ title }).catch(() => {})
    return () => {
      live = false
      link.current = null
      void handle?.remove()
      void WatchLink.stop().catch(() => {})
    }
  }, []) // eslint-disable-line react-hooks/exhaustive-deps

  useEffect(() => { link.current?.push() }, [view, figures])
}
