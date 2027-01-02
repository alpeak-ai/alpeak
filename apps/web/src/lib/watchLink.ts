import { useEffect, useRef } from 'react'
import { t } from '@lingui/core/macro'
import { Capacitor, registerPlugin, type PluginListenerHandle } from '@capacitor/core'
import { formatNumber } from '../i18n'
import type { ExerciseHowTo, Prescription, SkipReason } from '../types'
import { featureOn } from './features'
import { fmtWork, isTimed, eachSide } from './plan'
import { SKIP_REASONS, skipReasonLabel } from './skips'
import { loopLength, poseAt, solve, type Joint, type Movement, type Part } from '../figure/skeleton'
import { fitStep, setWords, weightOptional } from './weights'
import { apply, closed, HARD_SET_REST, lighterNow, num, pairToFetch, position, repsText, sideWords, type LiveAction, type LiveCtx, type LiveState } from './liveWorkout'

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
 *  (the screen, and some of what the watch still lacks: its words, the screens to come, stick
 *  figures; it asks for `more` until it has it all). The watch sends a press again until an
 *  answer names it (`got`). Nothing on the way from a press to its answer waits for a timer:
 *  a locked phone's timers stop.
 *
 *  With the whole workout on it, the watch runs alone when the phone is closed or away. Each
 *  press says which set it was for and when, so the phone plays them all when it is back.
 *
 *  The coming workouts are on the watch before they start (`useWatchIdle`), so it can also
 *  start one alone: the phone picks it up from the watch's presses, whenever they come. */

interface WatchLinkPlugin {
  /** The workout starts: open the watch app (`open`), and keep the link alive while the phone is locked. */
  start(o: { title: string; open: boolean }): Promise<void>
  /** Hears a watch app that opens, with no workout in progress. */
  listen?(): Promise<void>
  send(o: { message: string }): Promise<void>
  /** The workout is over (saved or thrown away) or the screen closed. */
  stop(): Promise<void>
  addListener(e: 'message', f: (m: { message: string }) => void): Promise<PluginListenerHandle>
}
const WatchLink = registerPlugin<WatchLinkPlugin>('WatchLink')
/** The link to use: a stand-in set on the page (`window.alpeakWatchLink`, for tests: the
 *  browser tests and the watch simulator use one), or the app's native plugin, or none. None
 *  either while the feature is off for this person. */
export const WATCH_FEATURE = 'garmin_watch'
function watchLink(): WatchLinkPlugin | null {
  if (!featureOn(WATCH_FEATURE)) return null
  const standIn = (globalThis as { alpeakWatchLink?: WatchLinkPlugin }).alpeakWatchLink
  return standIn ?? (Capacitor.isPluginAvailable('WatchLink') ? WatchLink : null)
}

/** What the watch shows now. Times are ms since epoch (both clocks follow the phone's). */
export interface WatchView {
  k: 's'
  /** The workout (its planned session), and what the screen is about: a warm-up step, or a
   *  set of an exercise. A press says it back, so it only counts for what it was made on. */
  w: string
  on: string
  scr: 'warm' | 'set' | 'work' | 'lighter' | 'rest' | 'easy' | 'done'
  /** The workout clock's start, and the countdown on screen (end, full length in seconds). */
  t0: number
  end?: number
  tot?: number
  /** A timed set's get-ready ends here. */
  go?: number
  /** A timed set on one side, then the other: "each side" before it starts, then which one it is on. */
  side?: string
  /** Paused since then: its clocks stand still there. */
  paused?: number
  /** Milliseconds of the workout that don't count in its time (paused). */
  off?: number
  name: string
  /** For its stick figure and how-to lines (howToMessage). */
  ex?: string
  line?: string
  big?: string
  small?: string
  /** The weight on screen as a number, and one step up or down (the phone's own steps). */
  kg?: number
  /** Instead of `kg`, the weight of a timed set, or 0 where one can be added (watch apps from
   *  before it take `kg` as a set of reps). */
  opt?: number
  step?: number
  reps?: string
  /** Rest: what was just done (and which set it was, with its reps, for Up/Down to fix them),
   *  and what comes next. */
  last?: string
  fix?: { pid: string; set: number; reps: number }
  nextLabel?: string
  /** The rest leads to another exercise (the watch shows its figure). */
  newEx?: boolean
  next?: string
  nextWhat?: string
  /** Before two exercises done back to back: each one's heading, name and what it takes, to fetch now. */
  pair?: string[][]
  /** A question over the screen, its choices, the action each one runs, the weight each gives
   *  the next sets, and the seconds each adds to the rest. */
  ask?: { q: string; opts: string[]; act: LiveAction; args: unknown[][]; kg?: number[]; rest?: number[] }
  /** Share of the sets behind them, 0 to 1. */
  prog: number
}

/** One press from the watch: an action by name, what it was made on and when (seconds since
 *  epoch). Their numbers only go up. `discard` throws the workout away. */
type WatchPress = { id: number; on: string; t: number; a: LiveAction | 'discard'; args?: unknown[] }
/** From the watch: its app opened; it's ready for more of what it lacks (`want`: that part of
 *  the coming workouts); or the presses not answered yet, oldest first (none yet: it just
 *  started), on the workout `w` begun at `t0`. The answer names their number in `re`. A hello
 *  says the watch app's version, `v`. */
type FromWatch = { k: 'hello' | 'more'; id: number; want?: string; v?: string } | WatchPresses
type WatchPresses = { k: 'a'; id: number; w: string; t0: number; p: WatchPress[] }

const FROM_WATCH = new Set<LiveAction>(['done', 'skip', 'leaveRest', 'nextWarm', 'doneLighter', 'skipLighter', 'startTimed',
  'finish', 'edit', 'editSet', 'fit', 'feel', 'skipReason', 'pause', 'resume'])
/** Presses that name what they change themselves, or end or pause the workout: they mean the same
 *  whenever they arrive. The others only count on the screen they were made on. */
const ANYWHERE = new Set<LiveAction>(['finish', 'editSet', 'fit', 'feel', 'skipReason', 'pause', 'resume'])

/** The words the watch shows on its own screens (its menu, the finish question), once per
 *  connection. */
function labels() {
  return {
    rest: t`Rest`, menu: [t`Resume`, t`How to`, t`Skip set`, t`Skip exercise`, t`Finish`], keep: t`Keep going`,
    ready: t`Get ready`, warm: t`Warm-up`, done: t`Workout done`, dot: formatNumber(0.5).slice(1, 2),
  }
}

/** The set (or warm-up step) a screen is about; the other side of a timed set is a screen of
 *  its own. */
function subject(s: LiveState, c: Omit<LiveCtx, 'now'>): string {
  if (s.endedAt != null) return 'end'
  if (typeof s.warm === 'number' && c.warmSteps[s.warm]) return `warm:${s.warm}`
  const { cur, p } = position(s, { ...c, now: 0 })
  if (!cur || !p) return 'end'
  if (s.work?.first != null) return `${cur.pid}:${cur.set}:side2`
  return `${cur.pid}:${cur.set}${!s.rest && lighterNow(s, { ...c, now: 0 }) ? `:${s.lighter[p.id] ?? 0}` : ''}`
}

/** Plays presses from the watch on the workout, each at the time it was made. One made on a
 *  screen the phone has left is dropped, so it can't skip a set nobody meant to skip. */
export function playPresses(s: LiveState, c: Omit<LiveCtx, 'now'>, presses: WatchPress[], now: number): LiveState {
  for (const x of presses) {
    if (x.a === 'discard' || !FROM_WATCH.has(x.a)) continue
    // Going on is from a pause: a workout that ended on the phone stays ended.
    if (x.a === 'resume' && s.pausedAt == null) continue
    if (x.on === PAUSED && !ANYWHERE.has(x.a)) { s = apply(s, { ...c, now: Math.min(x.t * 1000, now) }, 'resume'); continue }
    const here = subject(s, c)
    // Done names its set: the rest or the lighter sets before it may still be on here (but
    // the first side's isn't for the other one).
    if (!ANYWHERE.has(x.a) && x.on !== here && !(x.a === 'done' && !s.work && here.startsWith(`${x.on}:`))) continue
    if (x.a === 'leaveRest' && !s.rest) continue
    if (x.a === 'startTimed' && (s.work || s.rest)) continue
    // A weight that is optional, counted down to 0 on the watch: none.
    const p = x.a === 'edit' ? position(s, { ...c, now: 0 }).p : undefined
    const args = p && weightOptional(p) && x.args?.[0] === 'kg' && Number(x.args[1]) === 0 ? ['kg', ''] : x.args ?? []
    s = (apply as (s: LiveState, c: LiveCtx, k: LiveAction, ...a: unknown[]) => LiveState)(s, { ...c, now: Math.min(x.t * 1000, now) }, x.a, ...args)
  }
  return s
}

type StepOf = (p: Prescription, kg: number) => number

export function watchView(s: LiveState, c: Omit<LiveCtx, 'now'>, w: string, weightStepOf: StepOf): WatchView {
  const { cur, p, row } = position(s, { ...c, now: 0 })
  const all = c.list.reduce((n, x) => n + (s.sets[x.id] ?? []).length, 0)
  const doneN = c.list.reduce((n, x) => n + (s.sets[x.id] ?? []).filter(closed).length, 0)
  const base = { k: 's' as const, w, on: subject(s, c), t0: s.startedAt, paused: s.pausedAt ?? undefined, off: s.pausedMs || undefined, prog: all ? Math.round((doneN / all) * 1000) / 1000 : 0 }
  if (s.endedAt != null) return { ...base, scr: 'done', name: '' }
  const pair = pairToFetch(s, { ...c, now: 0 })?.map((x, i) => [i === 0 ? t`Next exercise` : t`Then straight into`, x.p.display_name, ...x.takes])
  if (typeof s.warm === 'number' && c.warmSteps[s.warm]) {
    const ws = c.warmSteps[s.warm]
    const up = c.warmSteps[s.warm + 1]
    return { ...base, scr: 'warm', name: ws.name, ex: ws.exercise_id, end: s.warmUntil ?? undefined, tot: ws.seconds,
      nextLabel: t`Next`, next: up ? up.name : c.list[0]?.display_name, pair: up ? undefined : pair }
  }
  if (!cur || !p || !row) return { ...base, scr: 'done', name: '' }
  const rows = s.sets[p.id] ?? []
  const kg = num(row.kg)
  const timed = isTimed(p)
  if (s.easy) return { ...base, scr: 'easy', name: t`Easy to finish`, end: s.easy.until, tot: s.easy.total, small: t`${p.display_name}, at an easy pace` }
  const light = lighterNow(s, { ...c, now: 0 })
  if (s.rest) {
    const just = s.after ? c.list.find((x) => x.id === s.after?.pid) : undefined
    const justRows = just ? s.sets[just.id] ?? [] : []
    const askFit = c.asks && !!just && s.after?.set === 0 && c.isGuess(just) && !s.weight[just.id] && justRows.some((r) => !closed(r))
    // The weight its next set has (the set up next may be another exercise's, back to back).
    const justKg = num(justRows.find((r) => !closed(r))?.kg ?? '')
    const askFeel = c.asks && !!just && justRows.every(closed) && justRows.some((r) => r.done) && !s.feel[just.id]
    const ask = askFit && just
      ? { q: t`How was that weight?`, opts: [t`Too light`, t`Right`, t`Too heavy`], act: 'fit' as const, args: ['light', 'right', 'heavy'].map((f) => [just.id, f]),
          kg: justKg != null ? [1, 0, -1].map((by) => Math.max(0, justKg + by * fitStep(just, num(justRows[0].kg) ?? 0))) : undefined,
          rest: [0, 0, s.rest.added ? 0 : HARD_SET_REST] }
      : askFeel && just
        ? { q: t`How did ${just.display_name} feel?`, opts: [t`Too easy`, t`About right`, t`Too hard`], act: 'feel' as const, args: ['easy', 'right', 'hard'].map((f) => [just.id, f]) }
        : undefined
    const lastRow = just && s.after ? justRows[s.after.set] : undefined
    return {
      ...base, scr: 'rest', name: p.display_name, ex: p.exercise_id, end: s.rest.until, tot: s.rest.total,
      last: lastRow?.done && just ? setWords(lastRow, just) : undefined,
      fix: lastRow?.done && just && s.after && !isTimed(just) ? { pid: just.id, set: s.after.set, reps: num(lastRow.reps) ?? 0 } : undefined,
      nextLabel: just && just.id !== p.id ? t`Next exercise` : t`Next set`,
      newEx: !!just && just.id !== p.id,
      next: just && just.id !== p.id ? p.display_name : t`Set ${cur.set + 1} of ${rows.length}`,
      reps: light || timed ? undefined : row.reps,
      side: eachSide(p).trim() || undefined,
      nextWhat: light ? `${t`${formatNumber(light.kg)} kg × ${light.reps}`}${eachSide(p)}` : setWords(row, p),
      pair, ask,
    }
  }
  const whyOf = s.askWhy && !s.skipWhy[s.askWhy] ? c.list.find((x) => x.id === s.askWhy) : undefined
  const why = whyOf
    ? { q: t`Why skip ${whyOf.display_name}?`, opts: SKIP_REASONS.map(skipReasonLabel), act: 'skipReason' as const, args: SKIP_REASONS.map((w: SkipReason) => [whyOf.id, w]) }
    : undefined
  const side = eachSide(p).trim() || undefined
  if (light) return { ...base, scr: 'lighter', name: p.display_name, ex: p.exercise_id, side, big: t`${formatNumber(light.kg)} kg × ${light.reps}` }
  const opt = timed ? kg ?? (weightOptional(p) ? 0 : undefined) : row.kg === '' && weightOptional(p) ? 0 : undefined
  return {
    ...base, scr: timed && s.work ? 'work' : 'set', name: p.display_name, ex: p.exercise_id,
    line: t`Set ${cur.set + 1} of ${rows.length}`,
    // While it runs, a timed set's `big` is only read in the watch's list of exercises.
    big: timed ? `${fmtWork(num(row.reps) ?? 0)}${side && s.work ? ` ${side}` : ''}` : kg != null && row.kg !== '' ? `${formatNumber(kg)} kg` : t`${repsText(row)} reps`,
    small: timed ? (kg ? `${formatNumber(kg)} kg` : undefined) : row.kg !== '' ? t`${repsText(row)} reps` : undefined,
    side: s.work ? sideWords(s, p, false) : side,
    kg: !timed && kg != null ? kg : undefined, opt, step: kg != null || opt != null ? weightStepOf(p, kg ?? 0) : undefined, reps: timed ? undefined : row.reps,
    end: s.work?.until, go: s.work?.start, tot: timed ? num(row.reps) ?? undefined : undefined,
    ask: why,
  }
}

/** A paused screen as it is sent. A watch app from before the pause counts down whatever it is
 *  given, so it gets a still screen that says so, any button on it going on; a newer one puts
 *  the real one back (`un`) and stops its own clocks at `paused`. */
const PAUSED = 'paused'
function sentAs(v: WatchView): object {
  if (v.paused == null) return v
  const { scr, on, name, line, big, small, side, ask } = v
  const left = v.end != null ? Math.max(0, v.end - Math.max(v.paused, v.go ?? 0)) : null
  return { ...v, scr: 'lighter', on: PAUSED, name: t`Paused`, line: undefined, big: left != null ? fmtWork(Math.ceil(left / 1000)) : big ?? '', small: name, side: undefined, ask: undefined,
    un: { scr, on, name, line, big, small, side, ask } }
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

/** A screen to come. Its times count from the moment it comes up. */
export type NextScreen = Omit<WatchView, 'k' | 'w' | 't0'>
const idOf = (v: { scr: string; on: string }) => `${v.scr} ${v.on}`

/** Every screen from here to the end of the workout, as LAP leads from one to the next
 *  (actions are pure, so the phone can run them ahead of time on a copy). */
export function screensAhead(s: LiveState, c: Omit<LiveCtx, 'now'>, weightStepOf: StepOf): NextScreen[] {
  const out: NextScreen[] = []
  // The screens to come are the same, paused or not.
  s = { ...s, pausedAt: null, pausedMs: 0 }
  let now = 0
  for (let i = 0; i < 300; i++) {
    const a = lapAction(watchView(s, c, '', weightStepOf))
    if (!a) break
    // A timed set is done once its time is up.
    if (s.work) now = s.work.until
    const next = (apply as (s: LiveState, c: LiveCtx, k: LiveAction) => LiveState)(s, { ...c, now }, a)
    if (next === s) break
    s = next
    const { k: _k, w: _w, t0: _t0, ...v } = watchView(s, c, '', weightStepOf)
    out.push({ ...v, end: v.end != null ? v.end - now : undefined, go: v.go != null ? v.go - now : undefined })
  }
  return out
}

/** Screens the watch lacks: they replace what it has after the screen `after`; what comes
 *  behind them stays if `tail`. */
type PathMessage = { after: string; tail: boolean; items: Record<string, unknown>[] }
const PATH_ITEMS = 12

/** Screens as written in a message: each as what changed since the last one of its kind
 *  (`x`: what it lacks). */
function written(screens: NextScreen[]) {
  const last: Record<string, Record<string, unknown>> = {}
  return screens.map((v) => {
    const all = JSON.parse(JSON.stringify(v)) as Record<string, unknown>
    const was = last[v.scr] ?? {}
    last[v.scr] = all
    const gone = Object.keys(was).filter((k) => !(k in all))
    return { ...Object.fromEntries(Object.entries(all).filter(([k, x]) => k === 'scr' || JSON.stringify(x) !== JSON.stringify(was[k]))), ...(gone.length ? { x: gone } : {}) }
  })
}

/** The next piece of `want` that differs from what the watch has, and what it has then. */
export function pathPiece(current: string, want: NextScreen[], has: NextScreen[]): { message: PathMessage; has: NextScreen[] } | null {
  const same = (i: number) => !!want[i] && !!has[i] && JSON.stringify(want[i]) === JSON.stringify(has[i])
  let i = 0
  while (i < want.length && same(i)) i++
  if (i === want.length && has.length === want.length) return null
  const tail = has.length === want.length
  let end = Math.min(want.length, i + PATH_ITEMS)
  if (tail) while (end > i + 1 && same(end - 1)) end--
  const items = written(want.slice(i, end))
  return { message: { after: i ? idOf(want[i - 1]) : current, tail, items }, has: [...want.slice(0, end), ...(tail ? has.slice(end) : [])] }
}

/** The joints a figure message lists for each frame, in this order (x, y each). */
const JOINTS: Joint[] = ['hip', 'neck', 'head', 'hipN', 'kneeN', 'ankleN', 'toeN', 'hipF', 'kneeF', 'ankleF', 'toeF',
  'shoulderN', 'elbowN', 'handN', 'shoulderF', 'elbowF', 'handF']
const MAX_FRAMES = 16

/** An exercise's stick figure for the watch: the phone's own movement, played through once and
 *  written down as joint positions at a few frames a second (the watch only draws lines),
 *  with the coach's one cue and where to feel it. */
function howToMessage(ex: string, m: Movement, tip: ExerciseHowTo | null) {
  const total = loopLength(m)
  const n = total > 0 ? Math.min(MAX_FRAMES, Math.max(2, Math.round(total * 6))) : 1
  const view = m.view ?? 'side'
  const frames = Array.from({ length: n }, (_, i) => {
    const body = solve(poseAt(m, (i / n) * total), view).body
    return JOINTS.flatMap((j) => [Math.round(body[j][0]), Math.round(body[j][1])])
  })
  const work: Part[] = m.work
  return { ex, box: m.box ?? [0, 0, 260, 200], ms: total > 0 ? Math.round((total * 1000) / n) : 0, side: view === 'side', work, frames,
    cue: tip?.cue ?? undefined, feel: tip?.feel ? t`Feel it in ${tip.feel}.` : undefined }
}

/** The live workout, as the link needs it. */
export interface WatchWorkout {
  view: WatchView
  title: string
  asks: boolean
  /** On the phone's screen (else a watch goes on with it alone). */
  open: boolean
  /** The screens to come. */
  ahead: () => NextScreen[]
  /** Runs presses from the watch, on a workout it `began` then, and remembers the last one
   *  (`got`) with the workout. */
  play: (presses: WatchPress[], got: number | undefined, began: number) => void
  /** Throws the workout away, which closes its screen. */
  discard: () => void
  /** The last press run before this screen opened, if any. */
  got?: number
  figures: Record<string, Movement> | null
  tips: Record<string, ExerciseHowTo | null>
}

/** Keeps a watch in step with the live workout while the screen is open: sends each new
 *  state (one message at a time, the latest wins) and runs the presses that come back. */
export function useWatchLink(workout: WatchWorkout) {
  const latest = useRef(workout)
  latest.current = workout
  const push = useRef<(() => void) | null>(null)

  useEffect(() => {
    const WatchLink = watchLink()
    if (!WatchLink) return
    let live = true
    const { open } = latest.current
    let busy = false
    /** Presses are being run: one answer goes once they are. */
    let running = false
    /** The watch waits for an answer, even with nothing new to show. */
    let owed = false
    let re: number | undefined
    let shown = ''
    /** The countdown on the watch's screen, and where it leads: the watch gets there by itself
     *  and says so, so that its message and the phone's don't cross. */
    let due: { end: number; to: string } | null = null
    let got = latest.current.got
    let labelled = false
    /** The screens to come that the watch has, from the one it shows. */
    let has: NextScreen[] = []
    let from = ''
    const sentFigs = new Set<string>()
    const send = () => {
      const { view, asks, ahead, figures, tips } = latest.current
      const now = JSON.stringify([view, asks])
      if (!live || busy || running || (!owed && now === shown) || elsewhere()) return
      const id = idOf(view)
      if (!owed && due && id === due.to && Date.now() >= due.end) return
      if (id !== from) {
        const at = has.findIndex((x) => idOf(x) === id)
        has = at >= 0 ? has.slice(at + 1) : []
        from = id
      }
      const want = ahead()
      const piece = pathPiece(id, want, has)
      const withLabels = !labelled
      // Then the figures, one a message, in the order the exercises come.
      const figs = [...new Set([view.ex, ...want.map((x) => x.ex)])].filter((ex): ex is string => !!ex && !sentFigs.has(ex) && !!figures?.[ex] && tips[ex] !== undefined)
      const fig = piece ? undefined : figs[0]
      const more = figs.length > (fig ? 1 : 0) || (!!piece && !!pathPiece(id, want, piece.has))
      const message = JSON.stringify({ ...sentAs(view), at: Math.floor(Date.now() / 1000), got, re, over: overOf(view.w), l: withLabels ? labels() : undefined, path: piece?.message,
        fig: fig && howToMessage(fig, figures![fig], tips[fig]), more })
      busy = true
      owed = false
      WatchLink.send({ message }).then(() => {
        busy = false
        shown = now
        due = view.end != null && view.paused == null && want[0] ? { end: view.end, to: idOf(want[0]) } : null
        if (withLabels) labelled = true
        if (piece) has = piece.has
        if (fig) sentFigs.add(fig)
        send()
      }, () => {
        // Lost: the latest state goes again in a moment (sooner if the watch asks again).
        busy = false
        shown = ''
        setTimeout(send, 2000)
      })
    }
    push.current = send
    /** Presses run on this workout; for another one, they wait until this one is over. True
     *  once it was thrown away there: it is over, and the watch hears so (`useWatchIdle`). */
    const take = (m: WatchPresses) => {
      if (m.w !== latest.current.view.w) { if (!isOver(m)) keep(m); return false }
      if (thrownAway(m)) {
        // Another go at it than the one on here: this one goes on.
        if (m.t0 !== latest.current.view.t0) { if (!isOver(m)) watchOver(m.w, m.t0); return false }
        live = false
        latest.current.discard()
        return true
      }
      const fresh = m.p.filter((x) => x.id > (got ?? 0))
      got = Math.max(got ?? 0, lastId(m)) || undefined
      if (!isOver(m)) latest.current.play(fresh, got, m.t0)
      return false
    }
    /** The watch has gone on to a workout begun after this one (still to be saved here). */
    const elsewhere = () => readKept().some((k) => k.w !== latest.current.view.w && k.t0 > latest.current.view.t0)
    // The watch asks "Open?" only when its app isn't open: an open one answers in a moment (it
    // is given longer when it has just spoken: a message each way may be lost).
    const start = (open: boolean) => { void WatchLink.start({ title: latest.current.title, open }).catch(() => {}) }
    const ask = open ? setTimeout(() => start(true), !readWatch() ? 0 : Date.now() - heardAt > OPEN_MS ? 4000 : 12_000) : 0
    const unhear = hear(WatchLink, (m) => {
      clearTimeout(ask)
      re = m.id
      if (m.k === 'hello') { sentFigs.clear(); labelled = false; has = [] }
      else if (m.k === 'a') { running = true; const gone = take(m); running = false; if (gone) return }
      if ((m.k === 'a' && m.w !== latest.current.view.w) || elsewhere()) {
        void WatchLink.send({ message: JSON.stringify({ k: 'kept', re }) }).catch(() => {})
        return
      }
      owed = true
      send()
    })
    // Back on the phone's screen: the watch hears at once, not when it next asks.
    const seen = () => { if (!document.hidden) { owed = true; send() } }
    document.addEventListener('visibilitychange', seen)
    start(false)
    const kept = readKept().find((k) => k.w === latest.current.view.w)
    if (kept) {
      // Nothing goes out before they are in (React can't draw them at once from here).
      running = true
      re = kept.id
      queueMicrotask(() => { if (live) { drop(kept); const gone = take(kept); running = false; if (!gone) { owed = true; send() } } })
    }
    return () => {
      live = false
      push.current = null
      clearTimeout(ask)
      document.removeEventListener('visibilitychange', seen)
      unhear()
      void WatchLink.stop().catch(() => {})
    }
  }, [])

  useEffect(() => { push.current?.() }, [workout.view, workout.asks])
}

/** The last workout that ended here (saved or thrown away): a watch still on it, or with
 *  presses from it, lets go. */
type Over = { w: string; t0: number }
const OVER_KEY = 'alpeak.watch.over'
const read = <T,>(key: string): T | null => { try { return JSON.parse(localStorage.getItem(key) ?? 'null') as T | null } catch { return null } }
export function watchOver(w: string, t0: number) {
  try { localStorage.setItem(OVER_KEY, JSON.stringify({ w, t0 })) } catch { /* private mode */ }
}
const overOf = (w: string) => { const o = read<Over>(OVER_KEY); return o?.w === w ? o.t0 : undefined }
const thrownAway = (m: WatchPresses) => m.p.some((x) => x.a === 'discard')
const isOver = (m: WatchPresses) => m.t0 <= (overOf(m.w) ?? -1)

/** Presses for workouts that aren't open here yet: they wait on this device for them. */
const KEPT_KEY = 'alpeak.watch.kept'
const readKept = () => read<WatchPresses[]>(KEPT_KEY) ?? []
const sameGo = (a: WatchPresses, b: WatchPresses) => a.w === b.w && a.t0 === b.t0
const lastId = (m: WatchPresses) => m.p[m.p.length - 1]?.id ?? 0
function drop(m: WatchPresses, instead: WatchPresses[] = []) {
  try { localStorage.setItem(KEPT_KEY, JSON.stringify([...readKept().filter((k) => !sameGo(k, m)), ...instead])) } catch { /* private mode */ }
}
function keep(m: WatchPresses) {
  const was = readKept().find((k) => sameGo(k, m))
  drop(m, [{ ...m, p: was ? [...was.p, ...m.p.filter((x) => x.id > lastId(was))] : m.p }])
}

/** The coming workouts as a watch holds them: each one's screens from its start, in parts it
 *  asks for by name (`p`; a part that changes gets another name), and the how-tos (`figs`). */
export interface WatchPlan {
  /** Not there when there is none to give. */
  plan?: { w: string; d: string; day: string; name: string; p: string[] }[]
  figs?: Record<string, string>
  parts: Record<string, unknown>
}
/** A short name for a part, from what is in it. */
function nameOf(x: unknown): string {
  let h = 5381
  for (const c of JSON.stringify(x)) h = (Math.imul(h, 33) ^ c.charCodeAt(0)) >>> 0
  return h.toString(36)
}
export function watchPlan(workouts: { w: string; d: string; day: string; name: string; start: LiveState; ctx: Omit<LiveCtx, 'now'> }[], weightStepOf: StepOf,
  figures: Record<string, Movement> | null, tips: Record<string, ExerciseHowTo | null>): WatchPlan {
  const parts: Record<string, unknown> = {}
  const part = (x: unknown) => { const n = nameOf(x); parts[n] = x; return n }
  const figs: Record<string, string> = {}
  const plan = workouts.map(({ start, ctx, ...about }) => {
    const { k: _k, w: _w, t0: _t0, ...first } = watchView(start, ctx, '', weightStepOf)
    const screens = [first, ...screensAhead(start, ctx, weightStepOf)]
    for (const { ex } of screens) if (ex && !figs[ex] && figures?.[ex] && tips[ex] !== undefined) figs[ex] = part(howToMessage(ex, figures[ex], tips[ex]))
    const p: string[] = []
    for (let i = 0; i < screens.length; i += PATH_ITEMS) p.push(part(written(screens.slice(i, i + PATH_ITEMS))))
    return { ...about, p }
  })
  return { plan, figs, parts }
}

/** The parts sent to a watch whose app was closed; one that says nothing for this long is. */
const GIVEN_KEY = 'alpeak.watch.given'
const SILENT_MS = 8000

/** With no workout in progress here: a watch is told so, and given the coming workouts, so it
 *  can start one with or without the phone. Presses on a workout that isn't open here open it
 *  (`begin`: false when it can't be done any more, null when that isn't known yet). `pickUp`:
 *  one was left halfway here, and goes on. `forget`: it was thrown away on the watch. `ready`: the plan has been fetched; `coming`
 *  is null while it is put together. */
export function useWatchIdle(idle: boolean, o: { ready: boolean; coming: WatchPlan | null; begin: (w: string, now: boolean) => boolean | null; pickUp: () => boolean; forget: (w: string, t0: number) => void; onWatch: () => void }) {
  const latest = useRef(o)
  latest.current = o
  const tell = useRef<(() => void) | null>(null)
  useEffect(() => {
    const WatchLink = idle ? watchLink() : null
    if (!WatchLink) return
    let turn = 0
    let soon: ReturnType<typeof setTimeout> | undefined
    /** The latest thing said goes until it is sent (the link takes a moment to come up). */
    const say = (m: object, then?: () => void, tries = 5) => {
      const mine = ++turn
      const go = (left: number) => {
        WatchLink.send({ message: JSON.stringify(m) }).then(() => { if (mine === turn) then?.() },
          () => { if (left > 1) setTimeout(() => { if (mine === turn) go(left - 1) }, 2000) })
      }
      go(tries)
    }
    /** An open watch app asks for what it lacks. One that is closed is given it unasked: all it
     *  wasn't given before, one part at a time, until it speaks. */
    const give = () => {
      const mine = turn
      const { plan, figs, parts } = latest.current.coming ?? {}
      const names = [...new Set([...(plan ?? []).flatMap((x) => x.p), ...Object.values(figs ?? {})])]
      const next = () => {
        const given = (read<string[]>(GIVEN_KEY) ?? []).filter((n) => names.includes(n))
        const name = names.find((n) => !given.includes(n))
        if (mine !== turn || !name) return
        WatchLink.send({ message: JSON.stringify({ k: 'part', name, part: parts![name] }) }).then(() => {
          try { localStorage.setItem(GIVEN_KEY, JSON.stringify([...given, name])) } catch { return /* private mode */ }
          next()
        }, () => {})
      }
      soon = setTimeout(next, SILENT_MS)
    }
    const news = (re?: number, over = read<Over>(OVER_KEY) ?? undefined) => {
      const { plan, figs } = latest.current.coming ?? {}
      // Taken by a watch, open or not: it is one to have workouts ready for.
      say({ k: 'idle', re, over, l: labels(), plan, figs }, re == null ? () => { latest.current.onWatch(); give() } : undefined)
    }
    const forget = (m: WatchPresses) => {
      if (!isOver(m)) { latest.current.forget(m.w, m.t0); watchOver(m.w, m.t0) }
      drop(m)
    }
    tell.current = () => {
      for (const kept of readKept()) {
        if (thrownAway(kept)) { forget(kept); continue }
        const can = isOver(kept) ? false : latest.current.begin(kept.w, false)
        if (can) return
        if (can === false) drop(kept)
      }
      if (latest.current.pickUp()) return
      // Once for all that changes in a moment: messages that cross can freeze a watch.
      clearTimeout(soon)
      soon = setTimeout(() => { if (latest.current.coming) news() }, 300)
    }
    const unhear = hear(WatchLink, (m) => {
      latest.current.onWatch()
      clearTimeout(soon)
      turn++
      if (m.k === 'a') {
        if (thrownAway(m)) { forget(m); news(m.id, { w: m.w, t0: m.t0 }); return }
        const can = isOver(m) ? false : latest.current.begin(m.w, !m.p.length && Date.now() - m.t0 < 15_000)
        if (can) keep(m)
        else news(m.id, can === false ? { w: m.w, t0: m.t0 } : undefined)
        return
      }
      if (latest.current.pickUp()) return
      const part = m.want ? latest.current.coming?.parts[m.want] : undefined
      if (part) say({ k: 'part', re: m.id, name: m.want, part })
      else news(m.id)
    })
    const seen = () => { if (!document.hidden) tell.current?.() }
    document.addEventListener('visibilitychange', seen)
    void WatchLink.listen?.().catch(() => {})
    return () => { turn++; clearTimeout(soon); tell.current = null; document.removeEventListener('visibilitychange', seen); unhear() }
  }, [idle])
  // As the app opens, a workout ends or the plan changes, the watch hears without asking.
  const now = JSON.stringify([o.coming?.plan, o.coming?.figs])
  useEffect(() => { tell.current?.() }, [idle, o.ready, now])
}

/** Hears the watch's messages; returns how to stop. */
function hear(link: WatchLinkPlugin, f: (m: FromWatch) => void) {
  let handle: PluginListenerHandle | null = null
  let live = true
  void link.addListener('message', ({ message }) => {
    let m: FromWatch
    try { m = JSON.parse(message) } catch { return }
    heardAt = Date.now()
    const v = m.k === 'hello' && m.v || readWatch() || '1'
    try { localStorage.setItem(WATCH_KEY, v) } catch { /* private mode */ }
    if (live) f(m)
  }).then((h) => { if (live) handle = h; else void h.remove() })
  return () => { live = false; void handle?.remove() }
}
/** When a watch last spoke, since the app opened. */
let heardAt = 0
/** An open watch app speaks at least this often. */
const OPEN_MS = 35_000
/** The version of the watch app that spoke on this phone, null if none ever did ("1": one from
 *  before it said its version). */
const WATCH_KEY = 'alpeak.watch'
export const readWatch = () => { try { return localStorage.getItem(WATCH_KEY) } catch { return null } }

/** Is there a link to a watch (the store app's)? And a watch that follows the workout on it? */
export const hasWatchLink = () => watchLink() != null
export const watchFollows = () => hasWatchLink() && heardAt > 0
