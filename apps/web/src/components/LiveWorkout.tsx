import { useEffect, useMemo, useRef, useState, type ReactNode } from 'react'
import { flushSync } from 'react-dom'
import { plural, t } from '@lingui/core/macro'
import { formatNumber, typedNumber } from '../i18n'
import { useStore } from '../store'
import type { ActualEntry, LiveNow, Plan, Prescription, Session } from '../types'
import { countUse, doneInsteadOptions, getHowTo, moreAfter, sessionBests } from '../api'
import { localIso } from '../lib/healthUpload'
import { phoneStore } from '../health'
import { saveLiveWorkout } from '../healthSave'
import { savedRun } from '../lib/routine'
import { SKIP_REASONS, skipReasonLabel, useAfterSkips } from '../lib/skips'
import type { ExerciseHowTo } from '../types'
import { afterWorkout, allSessions, isOpen, isRoutine, isoDay, focusLabel, isTimed, lastLoadFor, liftCue, repsLabel, eachSide, switchesSides } from '../lib/plan'
import { errMsg, patchSession, saveLog } from '../lib/sessionOps'
import { useBack } from '../lib/back'
import { guessLabel, setWords, useWeightBox, weightStep } from '../lib/weights'
import { oddEntry } from '../lib/oddEntry'
import { Figure, FigureThumb } from '../figure/Figure'
import { CHEER } from '../figure/cheer'
import type { Movement } from '../figure/skeleton'
import { HowToSheet } from './HowToSheet'
import { stepTime, warmUpSetNo } from './WarmUp'
import { Sheet } from './ui/Sheet'
import { Icon } from './ui/Icon'
import { afterWorkoutSaved } from './Feedback'
import { DoneInsteadSheet } from './DoneInsteadSheet'
import { TakenSheet } from './TakenSheet'
import { MoreSheet } from './MoreSheet'
import { asDone, useAfterInstead, useAfterTaste, type Instead } from '../lib/doneInstead'
import { LikeAsk } from './LikeAsk'
import { climbMoment, planProgress } from '../lib/climb'
import { Peak } from './Peak'
import { ClimbMomentCard, momentWords } from './ClimbMoment'
import { useWakeLock } from '../lib/wakeLock'
import { go as goCue, otherSide, setDone, soundOn, stop as stopCue, tick, unlockSound, workoutSaved } from '../lib/cue'
import { useAsks } from '../lib/asks'
import { WorkoutRows } from './WorkoutRows'
import { hasWatchLink, playPresses, screensAhead, useWatchLink, watchFollows, watchOver, watchView } from '../lib/watchLink'
import { workoutPhone, type LockRest } from '../lib/workoutPhone'
import { useFeature } from '../lib/features'
import { LEFT, apply, clockNow, closed, ctxFor, elapsedMs, feltAs, firstSets, lighterNow as lighterSetNow, loggedSets, nextOpen, num, onFirstSide, pairToFetch, partnerOf, position, repsText, sideWords, startOf, withLater, withNew, type Feel, type Felt, type ArgsOf, type LiveAction, type LiveCtx, type LiveState, type SetRow, type Step } from '../lib/liveWorkout'

/** The workout as kept on this device: all of its state but the summary (reopened, it goes on
 *  from the last set), and what this screen keeps around it. */
interface Saved extends Partial<Omit<LiveState, 'endedAt' | 'startedAt' | 'sets'>>, Pick<LiveState, 'startedAt' | 'sets'> {
  sessionId: string
  /** The easy cardio offered after the workout that they said they did. */
  afterDone?: Record<string, boolean>
  /** Another exercise done in place of a planned one (tap on its name). */
  instead?: Record<string, Instead>
  /** Liked doing it, or not (thumbs under how it felt). */
  liked?: Record<string, boolean>
  /** Exercises moved to the end ("Taken?" > Do it later) or added along the way, in that order. */
  later?: string[]
  /** Swap choices per exercise, fetched as the workout started (for a gym with no signal). */
  swaps?: Record<string, Instead[]>
  /** Exercises added once the workout was done ("Add an exercise"), in the order added. */
  added?: Prescription[]
  /** Exercises that ended the workout before one was added: the summary still asks how they felt. */
  endedOn?: string[]
  /** The last press from a watch that counted. */
  watchGot?: number
}

/** A timed set this long or longer is counted in minutes (a few minutes on the bike). */
const LONG_SECONDS = 120

// Also read by src/liveUpdate.ts: the app never switches to a new release mid-workout.
const KEY = 'alpeak.liveWorkout'

/** The Next card's "tap to see how", for a person's first workouts only: gone once they've
 *  tapped it, or after three workouts (Thib, 2026-12-08: show it so they learn). */
const HINT_KEY = 'alpeak.nextHint'
const HINT_WORKOUTS = 3
/** The chat button pulses gently for the first two workouts, until used (nothing laid over
 *  the workout: a bubble there covered the progress bar and the questions in the rest). */
const CHAT_HINT_KEY = 'alpeak.chatHint'
const CHAT_HINT_WORKOUTS = 2
type Hint = { tapped: boolean; workouts: number }
function readChatHint(): Hint {
  try { return { tapped: false, workouts: 0, ...JSON.parse(localStorage.getItem(CHAT_HINT_KEY) ?? '{}') } } catch { return { tapped: false, workouts: 0 } }
}
function writeChatHint(h: Hint) {
  try { localStorage.setItem(CHAT_HINT_KEY, JSON.stringify(h)) } catch { /* private mode */ }
}
function readHint(): Hint {
  try { return { tapped: false, workouts: 0, ...JSON.parse(localStorage.getItem(HINT_KEY) ?? '{}') } } catch { return { tapped: false, workouts: 0 } }
}
function writeHint(h: Hint) {
  try { localStorage.setItem(HINT_KEY, JSON.stringify(h)) } catch { /* private mode */ }
}

/** The workout in progress on this device, if it is this session's. */
export function savedWorkout(sessionId?: string): Saved | null {
  try {
    const s = JSON.parse(localStorage.getItem(KEY) ?? 'null') as Saved | null
    return s && (!sessionId || s.sessionId === sessionId) ? s : null
  } catch { return null }
}
/** Today's workout in progress, as the coach is told of it: what is done, and what was added. */
export function liveNow(): LiveNow | null {
  const s = savedWorkout()
  if (!s || isoDay(new Date(s.startedAt)) !== isoDay()) return null
  return {
    session_id: s.sessionId,
    exercises: Object.entries(s.sets).map(([id, rows]) => {
      const extra = s.added?.find((x) => x.id === id)
      return {
        prescription_id: id, sets: rows.length,
        done: rows.filter((r) => r.done).length, skipped: rows.filter((r) => r.skipped && !r.done).length,
        exercise_id: extra?.exercise_id ?? s.instead?.[id]?.exercise_id,
        ...(extra && { added: true, rep_low: extra.rep_low, rep_high: extra.rep_high, work_seconds: extra.work_seconds,
          rest_seconds: extra.rest_seconds, per_side: extra.per_side }),
      }
    }),
  }
}
/** Started and left part-way. */
export const begun = (s: Session) => (isRoutine(s) ? s.date === isoDay() && !!savedRun() : !!savedWorkout(s.id))
/** The workout card's button: a workout tucked away is still going, one left behind is picked up. */
export function startWords(s: Session, live: { session: Session; shown: boolean } | null): string {
  if (live && !live.shown && live.session.id === s.id) return t`Back to workout`
  return begun(s) ? t({ context: 'workout card button', message: 'Resume workout' }) : t({ context: 'workout card button', message: 'Start workout' })
}
function store(s: Saved | null) {
  try { if (s) localStorage.setItem(KEY, JSON.stringify(s)); else localStorage.removeItem(KEY) } catch { /* private mode */ }
}

/** Lets go of the one begun at `startedAt`, thrown away on a watch. */
export function forgetWorkout(sessionId: string, startedAt: number) {
  if (savedWorkout(sessionId)?.startedAt === startedAt) store(null)
}

const fmtClock = (ms: number) => {
  const s = Math.max(0, Math.ceil(ms / 1000))
  return `${Math.floor(s / 60)}:${String(s % 60).padStart(2, '0')}`
}

/** The weight the next workout still to do sets for `exerciseId`, from the plan as it is after
 *  a save (null: no workout ahead has it, or it has no weight set). */
export function nextWeight(plan: Plan, done: Session, exerciseId: string): number | null {
  const ahead = allSessions(plan).filter((o) => o.id !== done.id && o.date >= done.date && isOpen(o))
    .sort((a, b) => a.date.localeCompare(b.date))
  for (const o of ahead) {
    const p = o.prescriptions.find((q) => q.exercise_id === exerciseId)
    if (p) return p.start_kg ?? null
  }
  return null
}

/** The reps of the set just done, to put right in the rest. An empty box, while they type,
 *  leaves the set as it was. */
function FixReps({ reps, onFix }: { reps: string; onFix: (v: string) => void }) {
  const [typing, setTyping] = useState<string | null>(null)
  const by = (d: number) => { setTyping(null); onFix(String(Math.max(1, (num(reps) ?? 0) + d))) }
  return (
    <div className="live-fix" data-testid="live-fix">
      <label htmlFor="live-fix-reps">{t`Reps done`}</label>
      <button onClick={() => by(-1)} aria-label={t`Fewer reps`}>−</button>
      <input id="live-fix-reps" inputMode="numeric" value={typing ?? reps} onFocus={(e) => e.target.select()} onBlur={() => setTyping(null)}
        onChange={(e) => { const v = e.target.value.replace(/\D/g, ''); setTyping(v); if (Number(v) > 0) onFix(v) }} />
      <button onClick={() => by(1)} aria-label={t`More reps`}>+</button>
    </div>
  )
}

/** The workout, live, in the gym, one set at a time: the set to do now with its weight and
 *  reps filled in and one Done; then the whole screen is the rest, with what comes next.
 *  How it felt is one tap after an exercise's last set, and the summary saves it as the
 *  workout's log. Kept on this device while it runs, so leaving loses nothing. */
export function LiveWorkout({ session: planned, onClose, hidden = false, banner = false, onShow }: {
  session: Session; onClose: () => void
  /** Tucked away: it goes on, as a `banner` at the top of the app and on a watch that follows
   *  it. `onShow` brings it back. */
  hidden?: boolean; banner?: boolean; onShow?: () => void
}) {
  const { plan, offline, replacePlan, reloadPlan, refreshPending, toast, coachOverWorkout, setCoachOverWorkout } = useStore()
  const afterSkips = useAfterSkips()
  const afterInstead = useAfterInstead()
  const afterTaste = useAfterTaste()
  const [later, setLater] = useState<string[]>(() => savedWorkout(planned.id)?.later ?? [])
  const [swaps, setSwaps] = useState<Record<string, Instead[]>>(() => savedWorkout(planned.id)?.swaps ?? {})
  /** The exercise whose "Taken?" is open. */
  const [taken, setTaken] = useState<string | null>(null)
  const [instead, setInstead] = useState<Record<string, Instead>>(() => savedWorkout(planned.id)?.instead ?? {})
  const [liked, setLiked] = useState<Record<string, boolean>>(() => savedWorkout(planned.id)?.liked ?? {})
  /** The exercise whose name was tapped: "which exercise did you do?" is open for it. */
  const [picking, setPicking] = useState<string | null>(null)
  /** Done on top of the plan: added once the workout was done, done like the others. */
  const [added, setAdded] = useState<Prescription[]>(() => savedWorkout(planned.id)?.added ?? [])
  /** "Add an exercise" is open: 'new' to add one, or the added exercise it changes. */
  const [moreFor, setMoreFor] = useState<string | null>(null)
  /** The exercises that ended the workout before more was added: their "how did it feel"
   *  was on the summary, never in a rest, so the summary keeps asking it. */
  const [endedOn, setEndedOn] = useState<string[]>(() => savedWorkout(planned.id)?.endedOn ?? [])
  /** What "Add an exercise" offers, fetched as the workout starts (a gym with no signal). */
  const [morePicks, setMorePicks] = useState<Prescription[] | null>(null)
  // The workout as done: an exercise picked in place of a planned one shows (and is
  // logged) as that one, with its own weights.
  const session = useMemo(() => Object.keys(instead).length
    ? { ...planned, prescriptions: planned.prescriptions.map((p) => asDone(p, instead[p.id])) }
    : planned, [planned, instead])
  // Easy steady cardio after the lifting (a brisk walk) is not a set to step through: the
  // summary offers it once the workout is done.
  const { main: inOrder, after: afterList } = useMemo(() => afterWorkout(session), [session])
  const list = useMemo(() => withLater([...inOrder, ...added], later), [inOrder, added, later])
  const byId = useMemo(() => new Map(list.map((p) => [p.id, p])), [list])
  const resumed = useMemo(() => savedWorkout(session.id), [session.id])
  useEffect(() => { if (!resumed) countUse('live_workout_started') }, []) // eslint-disable-line react-hooks/exhaustive-deps
  const [hint, setHint] = useState(() => {
    const h = readHint()
    return !h.tapped && h.workouts < HINT_WORKOUTS
  })
  const [chatHint, setChatHint] = useState(() => {
    const h = readChatHint()
    return !h.tapped && h.workouts < CHAT_HINT_WORKOUTS
  })
  useEffect(() => {
    if (resumed) return
    const h = readHint()
    writeHint({ ...h, workouts: h.workouts + 1 })
    const c = readChatHint()
    writeChatHint({ ...c, workouts: c.workouts + 1 })
  }, []) // eslint-disable-line react-hooks/exhaustive-deps
  // The pulse runs for a few seconds.
  useEffect(() => {
    if (!chatHint) return
    const id = window.setTimeout(() => setChatHint(false), 8000)
    return () => window.clearTimeout(id)
  }, [chatHint])
  // Leaving the workout closes a coach opened over it.
  useEffect(() => () => setCoachOverWorkout(false), [setCoachOverWorkout])
  // The coach changed today's workout (from the chat over it): new exercises get their
  // sets, one not started takes the new numbers, one in progress keeps what's done and
  // gets the new count. New ones go after everything already started.
  useEffect(() => {
    const now = withNew(live, list, later)
    if (now.later !== later) setLater(now.later)
    setLive((st) => {
      const cur = st.sets
      let changed = false
      const out: Record<string, SetRow[]> = { ...cur }
      for (const x of list) {
        const have = cur[x.id]
        const fresh = firstSets(x, plan ? lastLoadFor(plan, x.display_name, session.date) : null)
        if (!have) { out[x.id] = fresh; changed = true; continue }
        const started = have.some(closed)
        const newWeight = have[0]?.kg !== fresh[0]?.kg && !have.some((r) => r.typed === x.exercise_id)
        if (!started && (have.length !== fresh.length || have[0]?.reps !== fresh[0]?.reps || newWeight)) { out[x.id] = fresh; changed = true; continue }
        if (started && have.length !== Math.max(1, x.sets)) {
          const n = Math.max(1, x.sets, have.filter(closed).length)
          const last = have[have.length - 1]
          out[x.id] = n > have.length ? [...have, ...Array.from({ length: n - have.length }, () => ({ ...last, done: false, skipped: false }))] : have.slice(0, n)
          changed = true
        }
      }
      return changed ? { ...st, sets: out, step: now.step } : st
    })
  }, [list]) // eslint-disable-line react-hooks/exhaustive-deps
  const warmSteps = session.warm_up?.steps ?? []
  /** The workout as it goes: one state, moved on only by the named actions in lib/liveWorkout
   *  (the buttons here, and any remote such as a watch). */
  const [live, setLive] = useState<LiveState>(() => {
    const start = startOf(plan, session, list, resumed?.startedAt ?? Date.now())
    if (!resumed) return start
    const kept = Object.fromEntries(Object.keys(start).filter((k) => k in resumed).map((k) => [k, resumed[k as keyof Saved]]))
    return { ...start, ...kept, step: resumed.step?.pid ? resumed.step : nextOpen(list, resumed.sets) ?? start.step }
  })
  const { startedAt, endedAt, pausedAt, pausedMs, sets, rest, after, work, easy, warm, warmUntil, lighter, askWhy, feel, weight, unrated, was: asItWas, skipWhy } = live
  const [afterDone, setAfterDone] = useState<Record<string, boolean>>(() => resumed?.afterDone ?? {})
  const asks = useAsks()
  const ctx = useRef<Omit<LiveCtx, 'now'>>(null!)
  const pairEquipment = useFeature('pair_equipment')
  ctx.current = ctxFor(plan, session, list, asks, pairEquipment)
  const { isGuess } = ctx.current
  const { cur } = position(live, { ...ctx.current, now: 0 })
  /** One named action on the workout, at the time of the tap. */
  const run = <K extends LiveAction>(k: K, ...a: ArgsOf<K>) => {
    if (k === 'done') setDone()
    setLive((st) => apply(st, { ...ctx.current, now: Date.now() }, k, ...a))
  }
  /** The set just done, while its rest screen shows (for the questions about it). */
  /** Each exercise's how-to, fetched as its rest starts: the coach's one line in the rest. */
  const [tips, setTips] = useState<Record<string, ExerciseHowTo | null>>({})
  /** The set of each exercise the coach said "more than last time" about (once each). */
  const cheered = useRef<Map<string, number>>(new Map())
  const [time, setNow] = useState(Date.now())
  /** The time on every clock here: it stands still in a pause. */
  const now = clockNow(live, time)
  const paused = pausedAt != null
  const canPause = useFeature('pause_workout')
  /** When the workout ended (the summary is on screen): its clock stops there. */
  const summary = endedAt != null
  // Back tucks the workout away (it resumes where it was); from the summary, back to it.
  useBack({ back: () => (summary ? run('resume') : onClose()) }, !hidden)
  /** The summary's new bests (prescription ids); null until known, or when it can't ask. */
  const [bests, setBests] = useState<string[] | null>(null)
  /** Lifts never done before (prescription ids): the summary's "starting line". */
  const [firsts, setFirsts] = useState<string[]>([])
  /** The summary's line on the days people usually give up (server's, true numbers). */
  const [milestone, setMilestone] = useState<string | null>(null)
  // Read from the plan as it was before this save (it reloads with this session done).
  const before = useRef<Plan | null>(null)
  if (plan && !summary) before.current = plan
  const moment = before.current ? climbMoment(before.current, session.id) : null
  const newLook = useFeature('new_look')
  const rateSets = useFeature('rate_sets')
  const weightBox = useWeightBox()
  const [busy, setBusy] = useState(false)
  const [howTo, setHowTo] = useState<Prescription | null>(null)
  /** The whole workout, open over the live screen: what's done, where they are, what's left. */
  const [overview, setOverview] = useState(false)
  /** Done was tapped on a number that looks mistyped: which one, asked before it's logged. */
  const [odd, setOdd] = useState<string | null>(null)
  /** Done was tapped with only a range to go by ("6–12"): the set that asks how many. */
  const [askReps, setAskReps] = useState<string | null>(null)
  /** Numbers the athlete said were right ("pid kg reps"): never asked about again. */
  const [sure, setSure] = useState<string[]>([])
  const [figures, setFigures] = useState<Record<string, Movement> | null>(null)
  /** A watch follows the workout, and can run it alone: its presses come back here. */
  const watch = useMemo(() => watchView(live, ctx.current, planned.id, weightStep), [live, list, asks, pairEquipment]) // eslint-disable-line react-hooks/exhaustive-deps
  const watchGot = useRef(resumed?.watchGot)
  const liveNow = useRef(live)
  liveNow.current = live
  useWatchLink({
    view: watch, asks, open: !hidden, title: focusLabel(session.focus), figures, tips, got: resumed?.watchGot,
    ahead: () => screensAhead(liveNow.current, ctx.current, weightStep),
    discard,
    play: (presses, got, began) => {
      watchGot.current = got
      if (presses.some((x) => x.a === 'done')) setDone()
      // Drawn at once: the answer to the watch goes out without waiting for a timer.
      flushSync(() => setLive((st) => {
        // Started on the watch alone: with no set done here, its start is the workout's.
        const mine = began == null || began === st.startedAt || Object.values(st.sets).some((rows) => rows.some(closed))
        return playPresses(mine ? st : startOf(plan, session, list, began), ctx.current, presses, Date.now())
      }))
    },
  })
  // The watch shows the how-to of any exercise with the phone away: they are fetched as the workout starts.
  useEffect(() => {
    if (offline || !hasWatchLink()) return
    let live = true
    for (const ex of new Set([...warmSteps.map((x) => x.exercise_id), ...list.map((x) => x.exercise_id)])) {
      getHowTo(ex).catch(() => null).then((h) => { if (live) setTips((x) => (ex in x ? x : { ...x, [ex]: h })) })
    }
    return () => { live = false }
  }, [offline, list]) // eslint-disable-line react-hooks/exhaustive-deps
  /** A timed set's countdown, while it runs. */
  /** The ticks and tones already played (`<moment>:<seconds left>`), so each plays once. */
  const cued = useRef<Set<string>>(new Set())
  /** What the rest asks about the set just done: how its weight was, how the exercise felt.
   *  Unanswered, the rest waits for the answer before moving on. */
  const justDone = rest && after ? byId.get(after.pid) : undefined
  const askFit = asks && !!justDone && after?.set === 0 && isGuess(justDone) && !weight[justDone.id] && (sets[justDone.id] ?? []).some((r) => !closed(r))
  const askFeel = asks && !!justDone && (sets[justDone.id] ?? []).every(closed) && (sets[justDone.id] ?? []).some((r) => r.done)
  const asking = askFit || (askFeel && !!justDone && !feel[justDone.id])
  const inWarmUp = typeof warm === 'number' && !!warmSteps[warm]

  // The screen stays on from the first set to the end: it is never touched mid-set.
  useWakeLock(!summary && !hidden && !paused)
  /** Tucked away with a watch on the workout: the watch keeps the time, and makes the sounds. */
  const onWatchAlone = hidden && watchFollows()
  // Finished on the watch: the summary is where it's saved.
  const [endedOnWatch, setEndedOnWatch] = useState(false)
  useEffect(() => { if (onWatchAlone && summary) { setEndedOnWatch(true); onShow?.() } }, [onWatchAlone, summary]) // eslint-disable-line react-hooks/exhaustive-deps
  // Sound only plays after a tap: the first tap anywhere on the workout allows it.
  useEffect(() => {
    document.addEventListener('pointerdown', unlockSound)
    return () => document.removeEventListener('pointerdown', unlockSound)
  }, [])

  useEffect(() => {
    let live = true
    import('../figure/variants').then((m) => live && setFigures(m.FIGURES)).catch(() => {})
    return () => { live = false }
  }, [])
  useEffect(() => {
    const { endedAt: _summary, ...kept } = live
    store({ sessionId: session.id, ...kept, afterDone, instead, liked, later, swaps, added, endedOn, watchGot: watchGot.current })
  }, [session.id, live, afterDone, instead, liked, later, swaps, added, endedOn])
  // "Taken?" must work in a gym with no signal: each exercise's swap choices are fetched
  // while the workout starts, and kept with it.
  useEffect(() => {
    if (offline || !plan) return
    let live = true
    for (const x of planned.prescriptions) {
      if (swaps[x.id]) continue
      doneInsteadOptions(plan.id, planned.id, x.id).then((o) => live && o.length && setSwaps((cur) => ({ ...cur, [x.id]: o })))
    }
    moreAfter(plan.id, planned.id).then((o) => live && o.length && setMorePicks(o))
    return () => { live = false }
  }, [offline, plan?.id, planned.id]) // eslint-disable-line react-hooks/exhaustive-deps
  useEffect(() => {
    if (summary || paused) return
    setNow(Date.now())
    const id = window.setInterval(() => setNow(Date.now()), 250)
    return () => window.clearInterval(id)
  }, [summary, paused])
  // The next exercise's how-to, for the coach's line while resting (once per exercise).
  const nextExercise = rest && cur ? byId.get(cur.pid)?.exercise_id ?? null : null
  useEffect(() => {
    if (!nextExercise || offline || nextExercise in tips) return
    let live = true
    getHowTo(nextExercise).then((h) => live && setTips((x) => ({ ...x, [nextExercise]: h })))
      .catch(() => live && setTips((x) => ({ ...x, [nextExercise]: null })))
    return () => { live = false }
  }, [nextExercise, offline, tips])

  // The rest counts down on the phone's lock screen too, with the set that comes next. With
  // a watch on the workout, the watch alone says "Go": it would buzz again for the phone's.
  const onLock = useFeature('lock_screen_rest')
  const nextUp = cur ? byId.get(cur.pid) : undefined
  const nextSet = nextUp ? sets[nextUp.id]?.[cur.set] : undefined
  const nextLighter = lighterSetNow(live, { ...ctx.current, now })
  const lockRest = onLock && workoutPhone && rest && rest.total > 1 && !summary && !paused && nextUp && nextSet
    ? JSON.stringify({
      until: rest.until, total: rest.total, rest: t`Rest`, go: t`Go`, channel: t`Rest timer`, alert: !watchFollows(), sound: soundOn(), name: nextUp.display_name,
      detail: nextLighter
        ? `${t`Warm-up set`} · ${t`${formatNumber(nextLighter.kg)} kg × ${nextLighter.reps}`}`
        : `${t`Set ${cur.set + 1} of ${(sets[nextUp.id] ?? []).length}`} · ${setWords(nextSet, nextUp)}`,
    }) : null
  const lockShown = useRef(false)
  const phoneSaysGo = useRef(false)
  const lockCounted = useRef(false)
  useEffect(() => {
    if (lockRest) {
      // Once a workout, for how often the feature is used.
      if (!lockCounted.current) { lockCounted.current = true; countUse('feature:lock_screen_rest') }
      workoutPhone?.showRest(JSON.parse(lockRest) as LockRest)
        .then((r) => { phoneSaysGo.current = !!r?.alerts }, () => { phoneSaysGo.current = false /* older app */ })
    } else if (lockShown.current) void workoutPhone?.endRest().catch(() => {})
    lockShown.current = !!lockRest
  }, [lockRest])
  useEffect(() => () => { if (lockShown.current) void workoutPhone?.endRest().catch(() => {}) }, [])

  // The last three seconds of a rest, a get-ready or a timed set tick; zero plays "go", or
  // "stop" at the end of a timed set. A moment long past (the app was in the background)
  // stays quiet.
  useEffect(() => {
    if (summary || onWatchAlone || paused) return
    const moments: [number, () => void][] = inWarmUp && warmUntil ? [[warmUntil, goCue]] : rest ? [[rest.until, () => { if (!(phoneSaysGo.current && document.hidden)) goCue() }]]
      : work ? [...(work.lead ? [[work.start, goCue] as [number, () => void]] : []), [work.until, nextUp && onFirstSide(live, nextUp) ? otherSide : stopCue]] : []
    for (const [at, zero] of moments) {
      const left = Math.ceil((at - now) / 1000)
      const key = `${at}:${Math.max(0, left)}`
      if (cued.current.has(key)) continue
      if (left >= 1 && left <= 3) { cued.current.add(key); tick() }
      else if (left <= 0 && now - at < 2000) { cued.current.add(key); zero() }
    }
  }, [rest, work, now, summary, onWatchAlone, paused, inWarmUp, warmUntil])
  // Time's up: the rest moves on to the next set by itself (once its question is answered),
  // and a timed set counts as done, with the rest after it starting.
  useEffect(() => {
    // Reading the next exercise's how-to holds the rest too: closing it moves on if time is up.
    if (summary || onWatchAlone || howTo || overview || coachOverWorkout) return
    // On the screen's clock, so the zero shows (and sounds) before the next screen.
    setLive((st) => apply(st, { ...ctx.current, now }, 'tick', asking))
  }, [rest, work, now, summary, onWatchAlone, howTo, overview, coachOverWorkout, inWarmUp, warmUntil, easy]) // eslint-disable-line react-hooks/exhaustive-deps
  // The workout ended: any buzz stops with it.
  useEffect(() => {
    if (summary) try { navigator.vibrate?.(0) } catch { /* not supported */ }
  }, [summary])

  // The summary asks which of today's sets are new bests, as they will be saved.
  useEffect(() => {
    setBests(null)
    setFirsts([])
    setMilestone(null)
    if (!summary || !plan || offline) return
    let live = true
    sessionBests(plan.id, session.id, entriesOf()).then((b) => {
      if (!live) return
      setBests(b.bests)
      setFirsts(b.firsts ?? [])
      setMilestone(b.milestone ?? null)
    }).catch(() => {})
    return () => { live = false }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [summary])

  if (!plan) return null
  if (hidden) return banner && nextUp ? <LiveBanner {...glance()} onOpen={() => { countUse('feature:workout_banner'); onShow?.() }} /> : null
  /** The workout in one line, for its banner: what they're at now, and what is counting down. */
  function glance(): Glance {
    const on = onNow()
    return paused && !summary ? { ...on, name: t`Paused`, detail: on.detail ?? on.name } : on
  }
  function onNow(): Glance {
    const setNo = nextLighter ? t`Warm-up set` : t`Set ${cur.set + 1} of ${(sets[nextUp!.id] ?? []).length}`
    if (summary) return { name: t`Workout done`, detail: t`Tap to save it`, left: null }
    if (typeof warm === 'number' && inWarmUp) return { name: warmSteps[warm].name, detail: t`Warm-up`, left: (warmUntil ?? now) - now }
    if (easy) return { name: t`Easy to finish`, detail: nextUp!.display_name, left: easy.until - now }
    if (rest && rest.total > 1 && rest.until > now) return { name: t`Rest, then`, detail: nextUp!.display_name, set: setNo, left: rest.until - now }
    const ready = !!work && now < work.start
    return {
      name: nextUp!.display_name,
      set: ready ? t`Get ready` : setNo,
      left: work ? (ready ? work.start : work.until) - now : null,
    }
  }
  /** A sheet over the live screen (how-to, the whole workout): the workout stays under it. */
  let overlay: ReactNode = howTo ? <HowToSheet exerciseId={howTo.exercise_id} name={howTo.display_name} onClose={() => setHowTo(null)} /> : null
  const pickingWas = picking ? planned.prescriptions.find((q) => q.id === picking) : undefined
  if (pickingWas && plan) {
    overlay = <DoneInsteadSheet planId={plan.id} session={planned} presc={pickingWas}
      shown={byId.get(pickingWas.id)?.exercise_id ?? pickingWas.exercise_id}
      onPick={(x) => pickInstead(pickingWas.id, x)} onClose={() => setPicking(null)} />
  }
  const takenWas = taken ? planned.prescriptions.find((q) => q.id === taken) : undefined
  if (takenWas && plan) {
    const partner = partnerOf(list, takenWas.id)
    const canLater = list.some((q) => q.id !== takenWas.id && q.id !== partner?.id && (sets[q.id] ?? []).some((r) => !closed(r)))
    overlay = <TakenSheet planId={plan.id} session={planned} presc={takenWas} cached={swaps[takenWas.id]}
      shown={byId.get(takenWas.id)?.exercise_id ?? takenWas.exercise_id} canLater={canLater}
      onLater={() => doLater(takenWas.id)} onPick={(x) => pickInstead(takenWas.id, x)} onClose={() => setTaken(null)} />
  }
  if (moreFor && plan) {
    overlay = <MoreSheet planId={plan.id} sessionId={planned.id} picks={morePicks}
      taken={new Set(list.map((x) => x.exercise_id))}
      onPick={(x) => addMore(x, moreFor === 'new' ? null : moreFor)} onClose={() => setMoreFor(null)} />
  }

  const doneSets = list.reduce((n, x) => n + (sets[x.id] ?? []).filter((r) => r.done).length, 0)
  const allSets = list.reduce((n, x) => n + (sets[x.id] ?? []).length, 0)
  const elapsed = fmtClock(elapsedMs(live, now))
  const p = byId.get(cur.pid)!
  const rows = sets[p.id] ?? []
  const row = rows[cur.set]
  // Today's workout just changed under it (the coach): its sets catch up next render.
  if (!row) return null
  const timed = isTimed(p)
  /** Added once the workout was done: tapping its name picks another one in its place. */
  const isAdded = added.some((x) => x.id === p.id)
  /** A long timed set (a few minutes on the bike) is counted in minutes, not seconds. */
  const inMinutes = timed && (p.work_seconds ?? 0) >= LONG_SECONDS
  const box = weightBox(p, row.kg)
  const showKg = box.shown
  /** The weight to start with is for the first set (the ones after may have moved), and
   *  "Bodyweight" is for a set with no weight added. */
  const cue = !timed && ((cur.set > 0 && p.effort) || (p.can_add_weight && showKg)) ? p.effort : liftCue(p)
  const exIndex = list.indexOf(p)
  /** The small figure on a card of what comes next. */
  const nextFig = (x: Prescription) => figures?.[x.exercise_id]
    && <span className="live-next-fig" aria-hidden="true">{newLook ? <FigureThumb id={x.exercise_id} movement={figures[x.exercise_id]} /> : <Figure movement={figures[x.exercise_id]} bare />}</span>
  const partner = partnerOf(list, p.id)
  /** The lighter set to do now, before this lift's first working set (never logged). */
  const lighterSets = session.lighter_sets?.[p.id] ?? []
  const lighterDone = lighter[p.id] ?? 0
  const lighterNow = cur.set === 0 && !closed(row) && lighterDone >= 0 && lighterDone < lighterSets.length
    ? lighterSets[lighterDone] : null
  /** Before two exercises done back to back: what each takes. */
  const [ready, then] = pairToFetch(live, { ...ctx.current, now }) ?? []
  /** The other exercise of the pair and what it takes, under the one that comes next. */
  const thenPartner = then && (
    <div className="live-next" data-testid="live-next-partner">
      <span className="live-next-text">
        <span className="live-next-label">{t`Then straight into`}</span>
        <b>{then.p.display_name}</b>
        <span className="num">{t`Set ${1} of ${sets[then.p.id].length}`} · {setWords(sets[then.p.id][0], then.p)}</span>
        {then.takes.length > 0 && <span className="num">{then.takes.join(' · ')}</span>}
      </span>
      {nextFig(then.p)}
    </div>
  )

  const edit = (f: 'kg' | 'reps', v: string) => { if (f === 'kg') box.open(); run('edit', f, v) }
  const bump = (f: 'kg' | 'reps', by: number) => { if (f === 'kg') box.open(); run('bump', f, by) }
  /** The minutes box of a long timed set: shown in minutes, kept in seconds. */
  const minutesShown = (secs: string) => { const n = num(secs); return n == null ? '' : formatNumber(Math.round(n / 6) / 10) }
  const editMinutes = (v: string) => { const n = num(v.replace(/[^\d.,]/g, '')); edit('reps', n == null ? '' : String(Math.round(n * 60))) }

  /** "Taken?" > Do it later: the exercise (with its back-to-back partner) moves to the end
   *  of the workout and comes back by itself; the next exercise still to do is on screen. */
  function doLater(pid: string) {
    const next = [...later.filter((x) => x !== pid), pid]
    setLater(next)
    setLive((st) => ({ ...st, step: nextOpen(withLater([...inOrder, ...added], next), st.sets) ?? st.step }))
  }

  /** The exercise done in the slot, when another one was picked in place of the plan's. */
  function doneInstead(x: Prescription): { exercise_id?: string } {
    const was = planned.prescriptions.find((q) => q.id === x.id)
    return was && was.exercise_id !== x.exercise_id ? { exercise_id: x.exercise_id } : {}
  }

  /** Another exercise done in place of a planned one: its sets not done yet take its own
   *  weight (the last one logged for it, else a guess or nothing), not the planned one's. */
  function pickInstead(pid: string, x: Instead) {
    const was = planned.prescriptions.find((q) => q.id === pid)
    if (!was) return
    const as = asDone(was, x)
    const back = as.exercise_id === was.exercise_id
    setInstead((cur) => {
      const out = { ...cur }
      if (back) delete out[pid]; else out[pid] = x
      return out
    })
    const fresh = firstSets({ ...as, actuals: back ? as.actuals : [] }, plan ? lastLoadFor(plan, as.display_name, session.date) : null)
    setLive((st) => ({ ...st, sets: { ...st.sets, [pid]: (st.sets[pid] ?? fresh).map((r, i) => closed(r) ? r : { ...r, kg: fresh[Math.min(i, fresh.length - 1)].kg }) } }))
  }

  /** "Add an exercise": the workout carries on with it (or with it in place of `was`, an
   *  added one changed before it was done), its first set on screen. */
  function addMore(x: Prescription, was: string | null) {
    const nextAdded = was ? added.map((y) => (y.id === was ? x : y)) : [...added, x]
    const ended = lastDone()
    if (!was && ended && !endedOn.includes(ended.id)) setEndedOn([...endedOn, ended.id])
    const nextSets = { ...sets, [x.id]: firstSets(x, plan ? lastLoadFor(plan, x.display_name, session.date) : null) }
    if (was) delete nextSets[was]
    setAdded(nextAdded)
    setLater(was ? later.map((id) => (id === was ? x.id : id)) : [...later, x.id])
    setLive((st) => ({ ...st, sets: nextSets, rest: null, after: null, work: null, step: { pid: x.id, set: 0 } }))
    run('resume')
  }

  /** The last exercise with a set done: the one the summary asks about. */
  function lastDone(): Prescription | undefined {
    return [...list].reverse().find((x) => (sets[x.id] ?? []).some((r) => r.done))
  }

  /** What is saved: per exercise, the sets done (loggedSets). */
  function entriesOf(): ActualEntry[] {
    const addedIds = new Set(added.map((x) => x.id))
    return list.flatMap((x): ActualEntry[] => {
      const doneRows = (sets[x.id] ?? []).filter((r) => r.done)
      // An added exercise not done after all is simply not saved.
      if (addedIds.has(x.id) && !doneRows.length) return []
      const skipped = (sets[x.id] ?? []).filter((r) => r.skipped && !r.done).length
      const why = skipped ? skipWhy[x.id] ?? null : null
      const skips = { ...(skipped ? { skipped_sets: skipped, skip_reason: why } : {}), ...doneInstead(x),
        ...(addedIds.has(x.id) ? { added: true, exercise_id: x.exercise_id } : {}),
        ...(liked[x.id] != null ? { liked: liked[x.id] } : {}) }
      if (!doneRows.length) return skipped ? [{ prescription_id: x.id, sets: 0, ...skips }] : []
      const f = feltAs(sets[x.id], feel[x.id])
      return [{
        prescription_id: x.id,
        ...loggedSets(doneRows, isTimed(x)),
        // Skipped for being too hard counts as hard, unless they said how it felt.
        rpe: f ? 10 - LEFT[f] : why === 'too_hard' ? 10 - LEFT.hard : null,
        ...skips,
      }]
    }).concat(afterList.filter((x) => afterDone[x.id]).map((x) => ({
      // The easy cardio after the workout, as offered: never a skip when left undone.
      prescription_id: x.id, sets: Math.max(1, x.sets), reps: null,
      duration_seconds: x.work_seconds ?? null, weight_kg: null, rpe: null,
    })))
  }

  /** The first lift done today with a weight: the one the summary toast talks about. */
  function leadLift(): Prescription | null {
    return list.find((x) => !isTimed(x) && (sets[x.id] ?? []).some((r) => r.done && (num(r.kg) ?? 0) > 0)) ?? null
  }

  async function save() {
    if (!plan) return
    setBusy(true)
    const entries = entriesOf()
    try {
      const warmUp = warmSteps.length ? (warm === 'done' ? 'done' : 'skipped') : undefined
      const r = await saveLog(plan.id, session, entries, offline, warmUp, localIso(new Date(startedAt)))
      replacePlan(patchSession(plan, session.id, { status: 'done' }))
      workoutSaved()
      store(null)
      watchOver(planned.id, startedAt)
      // The toast says what today changed: the next workout's
      // weight for the first lift done today (set by the server from these sets).
      const lead = r !== 'queued' ? leadLift() : null
      const fresh = lead ? await reloadPlan() : null
      const next = lead && fresh ? nextWeight(fresh, session, lead.exercise_id) : null
      // Saved to the phone's health app too, when they turned that on (part of a membership).
      const inHealth = r !== 'queued' && await saveLiveWorkout(startedAt + pausedMs, endedAt ?? Date.now())
      const logged = r === 'queued' ? t`Saved offline, will sync`
        : next != null && lead ? t`Workout logged. Next ${lead.display_name}: ${formatNumber(next)} kg.` : t`Workout logged`
      toast(inHealth ? `${logged} ${phoneStore() === 'health_connect' ? t`Saved to Health Connect too.` : t`Saved to Apple Health too.`}` : logged)
      onClose()
      if (r !== 'queued') afterWorkoutSaved(entries.map((e) => e.rpe))
      void refreshPending()
      await afterSkips(plan, session, list.filter((x) => (sets[x.id] ?? []).some((r) => r.skipped && !r.done))
        .map((x) => ({ presc: x, why: skipWhy[x.id] ?? null })))
      if (r !== 'queued') await afterInstead(plan, planned, entries.some((e) => e.exercise_id))
      if (r !== 'queued') await afterTaste(plan, planned, entries.some((e) => e.liked === false))
      void reloadPlan()
    } catch (e) {
      toast(errMsg(e), 'error')
    } finally {
      setBusy(false)
    }
  }

  function discard() {
    store(null)
    watchOver(planned.id, startedAt)
    onClose()
  }

  const withOverlay = (screen: ReactNode) => <>{screen}{overlay && <div className="live-overlay">{overlay}</div>}</>

  if (overview) {
    overlay = (
      <Sheet title={focusLabel(session.focus)} onClose={() => setOverview(false)} footer={<WorkoutRows />}>
        <ol className="live-overview" data-testid="live-overview">
          {list.map((x) => {
            const rs = sets[x.id] ?? []
            const nDone = rs.filter((r) => r.done).length
            const nSkipped = rs.filter((r) => r.skipped && !r.done).length
            const now_ = x.id === p.id
            const state = rs.every(closed) ? (nDone ? 'done' : 'skipped') : now_ ? 'now' : nDone || nSkipped ? 'part' : 'todo'
            const first = rs[0]
            const plan_ = isTimed(x) ? `${t`${rs.length} × ${first?.reps ?? '—'} s`}${eachSide(x)}${first?.kg ? ` · ${guessLabel(num(first.kg) ?? 0)}` : ''}`
              : first?.kg ? `${t`${rs.length} × ${repsText(first)}`}${eachSide(x)} · ${guessLabel(num(first.kg) ?? 0)}` : `${t`${rs.length} × ${first ? repsText(first) : '—'}`}${eachSide(x)}`
            const total = rs.length
            return (
              <li key={x.id} className={state}>
                <button onClick={() => { setOverview(false); if (!now_) run('goTo', x.id) }} aria-current={now_ ? 'step' : undefined}>
                  <span className="live-overview-mark" aria-hidden="true">
                    {state === 'done' ? <Icon name="check" size={14} /> : null}
                  </span>
                  <span className="live-overview-text">
                    <b>{x.display_name}</b>
                    <small>
                      {state === 'done' ? t`${nDone} of ${total} sets done`
                        : state === 'skipped' ? t`Skipped`
                          : nDone || nSkipped ? t`${nDone} of ${total} sets done` : plan_}
                    </small>
                  </span>
                  {now_ && <span className="live-overview-now">{t`Now`}</span>}
                </button>
              </li>
            )
          })}
        </ol>
      </Sheet>
    )
  }

  /** The coach, over the workout: "too heavy", "my knee", "no bench free", said on the spot. */
  const openChat = () => {
    setCoachOverWorkout(true)
    if (!readChatHint().tapped) { setChatHint(false); writeChatHint({ ...readChatHint(), tapped: true }) }
  }
  const chat = (
    <span className="live-chat-wrap">
      <button className={`live-round${chatHint ? ' nudge' : ''}`} aria-label={t`Talk to your coach`} onClick={openChat} data-testid="live-chat"><Icon name="coach" /></button>
    </span>
  )

  /** Leaves the screen and keeps the workout (Resume brings it back): a chevron down, like
   *  any player tucked away, so it never reads as "end" next to Finish. */
  const leave = <button className="live-round" aria-label={t`Close`} onClick={onClose}><Icon name="down" /></button>

  const pauseIt = canPause && <button className="live-round" aria-label={t`Pause workout`} onClick={() => run('pause')} data-testid="live-pause"><Icon name="pause" /></button>

  /** The title opens the whole workout. */
  const title = (
    <button className="live-title" onClick={() => setOverview(true)} aria-label={t`Whole workout`} data-testid="live-overview-open">
      <span className="live-title-name">{focusLabel(session.focus)}</span>
      <span className="live-sub"><span className="live-clock">{elapsed}</span><Icon name="chevron" size={14} /></span>
    </button>
  )

  const dots = (
    <div className="live-dots" role="group" aria-label={t`Exercises`}>
      {list.map((x, i) => (
        <button key={x.id} aria-label={x.display_name} aria-current={i === exIndex ? 'step' : undefined}
          className={`${i === exIndex ? 'on' : ''}${(sets[x.id] ?? []).every(closed) ? ' done' : ''}`}
          onClick={() => run('goTo', x.id)} />
      ))}
    </div>
  )

  const feelAsk = (x: Prescription) => (
    <section className="live-ask" aria-label={t`How did ${x.display_name} feel?`} data-testid="live-feel">
      <h2>{t`How did ${x.display_name} feel?`}</h2>
      <div className="live-ask-row" role="radiogroup">
        {(['easy', 'right', 'hard'] as Feel[]).map((f) => (
          <button key={f} role="radio" aria-checked={feel[x.id] === f} className={feel[x.id] === f ? 'on' : ''}
            onClick={() => run('feel', x.id, f)}>
            {{ easy: t`Too easy`, right: t`About right`, hard: t`Too hard` }[f]}
          </button>
        ))}
      </div>
      <LikeAsk name={x.display_name} value={liked[x.id]} testId="live-like"
        onChange={(v) => setLiked((cur) => { const out = { ...cur }; if (v == null) delete out[x.id]; else out[x.id] = v; return out })} />
    </section>
  )

  if (paused && !summary) {
    const ws = inWarmUp && typeof warm === 'number' ? warmSteps[warm] : null
    /** What was counting down, with as long left as it has. */
    const [until, total] = ws ? [warmUntil, ws.seconds] : easy ? [easy.until, easy.total] : rest && rest.total > 1 ? [rest.until, rest.total]
      : work ? [work.until, (work.until - work.start) / 1000] : [null, 0]
    const left = until == null ? null : Math.max(0, Math.min(total * 1000, until - now))
    const R = 92
    const C = 2 * Math.PI * R
    return withOverlay(
      <div className="live-screen warm" role="dialog" aria-modal="true" aria-label={t`Workout paused`} data-testid="live-paused">
        <div className="live-top">
          {leave}
          {title}
          {chat}
        </div>
        <div className="live-body live-paused">
          <h1 className="live-paused-title">{t`Workout paused`}</h1>
          {left != null && (
            <div className="live-timer" role="timer">
              <svg viewBox="0 0 200 200" aria-hidden="true">
                <circle cx="100" cy="100" r={R} className="track" />
                <circle cx="100" cy="100" r={R} className="bar" style={{ strokeDasharray: C, strokeDashoffset: C * (1 - left / (total * 1000)) }} />
              </svg>
              <div className="live-timer-text">
                {rest && !ws && <span className="live-timer-label">{t`Rest`}</span>}
                <b>{fmtClock(left)}</b>
              </div>
            </div>
          )}
          {rest && !ws && <span className="live-next-label">{after && after.pid !== p.id ? t`Next exercise` : t`Next set`}</span>}
          <h2 className="live-paused-on">{ws ? ws.name : p.display_name}</h2>
          {!ws && !easy && (
            <p className="live-cue num">
              {lighterNow ? warmUpSetNo(lighterDone + 1, lighterSets.length) : t`Set ${cur.set + 1} of ${rows.length}`}
              {' · '}{lighterNow ? `${t`${formatNumber(lighterNow.kg)} kg × ${lighterNow.reps}`}${eachSide(p)}` : setWords(row, p)}
            </p>
          )}
        </div>
        <div className="live-foot">
          <button className="live-cta" onClick={() => run('resume')}>{t`Resume`}</button>
          <button className="flow-link small center" onClick={() => run('finish')}>{t`Finish`}</button>
        </div>
      </div>
    )
  }

  if (inWarmUp && typeof warm === 'number' && !summary) {
    const ws = warmSteps[warm]
    const upcoming = warmSteps[warm + 1]
    const left = (warmUntil ?? now) - now
    const frac = Math.max(0, Math.min(1, left / (ws.seconds * 1000)))
    const R = 92
    const C = 2 * Math.PI * R
    const fig = figures?.[ws.exercise_id]
    const asHowTo = { exercise_id: ws.exercise_id, display_name: ws.name } as Prescription
    return (
      <div className={`live-screen warm${newLook ? ' look' : ''}`} role="dialog" aria-modal="true" aria-label={t`Warm-up`} data-testid="live-warm-up">
        <div className="live-top">
          {leave}
          <span className="live-title"><span className="live-title-name">{t`Warm-up`}</span><span className="live-sub"><span className="live-clock">{elapsed}</span></span></span>
          {pauseIt || <span className="live-round placeholder" />}
        </div>
        <div className="live-body" key={`warm-${warm}`}>
          {fig && <button className="live-fig small" onClick={() => setHowTo(asHowTo)} aria-label={t`How to do ${ws.name}`}><Figure id={ws.exercise_id} movement={fig} bare /></button>}
          <h1 className="live-name">{ws.name}</h1>
          <p className="live-cue">
            {ws.kind === 'cardio' ? t`Easy pace` : stepTime(ws)} · <button className="live-link" onClick={() => setHowTo(asHowTo)}>{t`How to`}</button>
          </p>
          <div className="live-timer small" role="timer" aria-live="polite">
            <svg viewBox="0 0 200 200" aria-hidden="true">
              <circle cx="100" cy="100" r={R} className="track" />
              <circle cx="100" cy="100" r={R} className="bar" style={{ strokeDasharray: C, strokeDashoffset: C * (1 - frac) }} />
            </svg>
            <div className="live-timer-text"><b>{fmtClock(left)}</b></div>
          </div>
          <div className="live-next warm-next" data-testid="live-next">
            <span className="live-next-text">
              <span className="live-next-label">{t`Next`}</span>
              <b>{upcoming ? upcoming.name : list[0]?.display_name}</b>
              {!upcoming && !!ready?.takes.length && <span className="num">{ready.takes.join(' · ')}</span>}
            </span>
          </div>
          {!upcoming && thenPartner}
        </div>
        <div className="live-foot">
          <button className="live-cta" onClick={() => run('nextWarm')}>{upcoming ? t`Next` : t`Start workout`}</button>
          <button className="live-skip" onClick={() => run('nextWarm', true)}>{t`Skip warm-up`}</button>
        </div>
      </div>
    )
  }

  if (summary) {
    const better = list.filter((x) => {
      const prev = lastLoadFor(plan, x.display_name, session.date)
      const top = Math.max(0, ...(sets[x.id] ?? []).filter((r) => r.done).map((r) => num(r.kg) ?? 0))
      return prev != null && top > prev
    })
    // Each first-time lift's best set today (heaviest, then most reps): next time's target.
    const starting = list.filter((x) => firsts.includes(x.id)).flatMap((x) => {
      const done = (sets[x.id] ?? []).filter((r) => r.done)
      const top = [...done].sort((a, b) => (num(b.kg) ?? 0) - (num(a.kg) ?? 0) || (num(b.reps) ?? 0) - (num(a.reps) ?? 0))[0]
      if (!top) return []
      const kg = num(top.kg), reps = num(top.reps) ?? 0
      return [{ x, line: kg ? t`${formatNumber(kg)} kg × ${reps}` : t`${reps} reps` }]
    })
    const allFirst = starting.length > 0 && starting.length === list.filter((x) => (sets[x.id] ?? []).some((r) => r.done) && !isTimed(x)).length
    const easy = list.filter((x) => feltAs(sets[x.id] ?? [], feel[x.id]) === 'easy').map((x) => x.display_name)
    const hard = list.filter((x) => feltAs(sets[x.id] ?? [], feel[x.id]) === 'hard').map((x) => x.display_name)
    const last = lastDone()
    // How it felt: the exercise that ended the workout, and any that ended it before more
    // was added (asked here, never in a rest).
    const toAsk = !asks ? [] : list.filter((x) => (x.id === last?.id || endedOn.includes(x.id)) && !feel[x.id])
    const onWatch = endedOnWatch && <p className="muted" data-testid="live-unsaved">{t`You finished on your watch. Save it here to add it to your week.`}</p>
    const stats = (
      <div className="live-stats">
        <div><b>{elapsed}</b><small>{t`time`}</small></div>
        <div><b>{doneSets}/{allSets}</b><small>{t`sets`}</small></div>
        {/* A zero here reads as a failure (always, on a first workout): only a real count shows. */}
        {bests
          ? bests.length > 0 && <div><b>{bests.length}</b><small>{plural(bests.length, { one: 'new best', other: 'new bests' })}</small></div>
          : better.length > 0 && <div><b>{better.length}</b><small>{t`heavier than last time`}</small></div>}
      </div>
    )
    // On the mountain: the dot at where this workout takes them, and the moment (if it's one)
    // as the title.
    const climb = newLook && before.current ? planProgress(before.current) : null
    const counts = !!climb?.open.includes(session.id) && doneSets > 0
    const workout = climb ? climb.done + (counts ? 1 : 0) : 0
    const planned = climb?.total ?? 0
    // Sets they never got to (a skipped one was a choice). It counts all the same.
    const early = list.some((x) => (sets[x.id] ?? []).some((r) => !closed(r)))
    const title = climb && early ? t`Stopped early` : t`Workout done`
    const words = moment && counts ? momentWords(moment) : null
    // Under the numbers: what was beaten, how it felt, what to remember.
    const rest = (
      <>
        {!!bests?.length && (
          <p className="live-bests" data-testid="live-bests">
            <Icon name="bolt" size={16} />
            <span>{list.filter((x) => bests.includes(x.id)).map((x) => x.display_name).join(', ')}</span>
          </p>
        )}
        {!climb && moment && <ClimbMomentCard m={moment} />}
        {/* Before the lists: answers under the fold read as a question with none. */}
        {toAsk.map((x) => <div key={x.id}>{feelAsk(x)}</div>)}
        {starting.length > 0 && (
          <section className="live-start" aria-label={t`Your starting line`} data-testid="live-start">
            <h2>{t`Your starting line`}</h2>
            <ul>
              {starting.map(({ x, line }) => (
                <li key={x.id}><span>{x.display_name}</span><b className="num">{line}</b></li>
              ))}
            </ul>
          </section>
        )}
        {milestone && !moment && (
          <p className="live-milestone" data-testid="live-milestone">
            <Icon name="mountain" size={16} />
            <span>{milestone}</span>
          </p>
        )}
        {afterList.length > 0 && (
          <section className="live-after" aria-label={t`To finish`} data-testid="live-after">
            <h2>{t`To finish`}</h2>
            {afterList.map((x) => (
              <div key={x.id} className="live-after-row">
                <span className="live-after-text">
                  <b>{x.display_name}</b>
                  <small>{liftCue(x)}</small>
                </span>
                <button
                  className={`live-after-done${afterDone[x.id] ? ' on' : ''}`}
                  aria-pressed={!!afterDone[x.id]}
                  onClick={() => setAfterDone((d) => ({ ...d, [x.id]: !d[x.id] }))}
                >
                  {afterDone[x.id] && <Icon name="check" size={14} />}{t`Done`}
                </button>
              </div>
            ))}
          </section>
        )}
        <p className="live-coach">
          <span className="live-coach-ic" aria-hidden="true"><Icon name="coach" size={15} /></span>
          {/* Nothing done: no praise, and the grey Save says why. */}
          <span>{doneSets ? coachNote(easy, hard, allFirst) : t`No sets done yet, so there's nothing to save.`}</span>
        </p>
      </>
    )
    return withOverlay(
      <div className={`live-screen${climb ? ' on-peak' : ''}`} role="dialog" aria-modal="true" aria-label={title} data-testid="live-summary">
        <div className="live-top">
          <button className="live-round" aria-label={t`Back`} onClick={() => run('resume')}><Icon name="back" /></button>
          {!climb && <span className="live-title"><span className="live-title-name">{focusLabel(session.focus)}</span></span>}
          <span className="live-round placeholder" />
        </div>
        <div className="live-body">
          {climb ? (
            <>
              <Peak draw climbed={climb.total ? workout / climb.total : 0}
                label={counts && !words ? t`Workout ${workout} of ${planned}` : null}
                head={<p className="eyebrow">{focusLabel(session.focus)}</p>}>
                {words
                  ? <div data-testid="climb-moment"><h1 className="peak-title">{words.title}</h1><p className="peak-line">{words.line}</p></div>
                  : <h1 className="peak-title">{title}</h1>}
                {onWatch}
                {stats}
              </Peak>
              <div className="peak-sheet">{rest}</div>
            </>
          ) : (
            <>
              <div className="live-cheer" aria-hidden="true"><Figure movement={CHEER} bare /></div>
              <h1 className="flow-title live-done-title">{title}</h1>
              {onWatch}
              {stats}
              {rest}
            </>
          )}
        </div>
        <div className="live-foot">
          {/* Always in reach, however long the summary: feeling good, keep going. */}
          <button className="live-more" onClick={() => setMoreFor('new')} disabled={busy} data-testid="live-more">
            <Icon name="plus" size={16} />{t`Add an exercise`}
          </button>
          <button className="live-cta" disabled={busy || doneSets === 0} onClick={() => void save()}>
            {busy ? t`Saving…` : t`Save workout`}
          </button>
          <button className="flow-link small center" disabled={busy} onClick={discard}>{t`Discard this workout`}</button>
        </div>
      </div>
    )
  }

  /** What saying a set was too easy or too hard changed, in words. */
  function ratedLine(x: Prescription, set: number): string | null {
    const k = sets[x.id].findIndex((r) => !closed(r))
    const now_ = sets[x.id][k]
    const was = unrated?.[k]
    if (!sets[x.id][set]?.felt || !now_ || !was) return null
    const byKg = Math.round(((num(now_.kg) ?? 0) - (num(was.kg) ?? 0)) * 10) / 10
    const by = byKg || (num(now_.reps) ?? 0) - (num(was.reps) ?? 0)
    const n = formatNumber(Math.abs(by))
    const amount = byKg ? t`${n} kg` : isTimed(x) ? t`${n} s` : t`${n} reps`
    const added = rest?.added
    if (by > 0) return t`${amount} more from your next set`
    if (by < 0) return added ? t`${amount} less, ${added} s more rest` : t`${amount} less from your next set`
    return added ? t`${added} s more rest` : null
  }

  /** One line from the coach while resting, only when there is something true to say: the
   *  set just done beat last time (once per exercise), else, before an exercise's first set,
   *  its key cue, and before its second, where it should be felt. */
  function coachLine(justDone: Prescription | undefined, last: Step | null): string | null {
    if (rest?.added && !(justDone && last && !rest.short && sets[justDone.id]?.[last.set]?.felt)) {
      const added = rest.added
      return rest.short && justDone?.rep_low ? t`The plan was at least ${justDone.rep_low} reps, so ${added} s more rest.`
        : t`A heavy weight, so ${added} s more rest.`
    }
    if (justDone && last) {
      const kg = num(sets[justDone.id]?.[last.set]?.kg ?? '')
      const before = plan ? lastLoadFor(plan, justDone.display_name, session.date) : null
      if (kg != null && before != null && kg > before && !cheered.current.has(justDone.id)) cheered.current.set(justDone.id, last.set)
      if (kg != null && before != null && kg > before && cheered.current.get(justDone.id) === last.set) {
        const more = formatNumber(Math.round((kg - before) * 10) / 10)
        return t`${more} kg more than last time.`
      }
    }
    const tip = tips[p.exercise_id]
    if (!tip) return null
    if (cur.set === 0) return tip.cue ?? null
    if (cur.set === 1 && tip.feel) return t`Feel it in ${tip.feel}.`
    return null
  }

  if (easy) {
    const left = easy.until - now
    const frac = Math.max(0, Math.min(1, left / (easy.total * 1000)))
    const R = 92
    const C = 2 * Math.PI * R
    return withOverlay(
      <div className="live-screen rest" role="dialog" aria-modal="true" aria-label={t`Easy to finish`} data-testid="live-easy">
        <div className="live-top">
          {leave}
          {pauseIt}
          {title}
          {chat}
          <span />
        </div>
        <div className="live-body live-rest-body">
          <div className="live-timer" role="timer" aria-live="polite">
            <svg viewBox="0 0 200 200" aria-hidden="true">
              <circle cx="100" cy="100" r={R} className="track" />
              <circle cx="100" cy="100" r={R} className="bar" style={{ strokeDasharray: C, strokeDashoffset: C * (1 - frac) }} />
            </svg>
            <div className="live-timer-text">
              <span className="live-timer-label">{t`Easy to finish`}</span>
              <b>{fmtClock(left)}</b>
            </div>
          </div>
          <p className="live-cue">{t`${p.display_name}, at an easy pace`}</p>
        </div>
        <div className="live-foot">
          <button className="live-cta light" onClick={() => run('finish')}>{t`Finish`}</button>
        </div>
      </div>
    )
  }

  if (rest) {
    const left = rest.until - now
    const frac = Math.max(0, Math.min(1, left / (rest.total * 1000)))
    // Any other set: they can say it was too easy or too hard, and the rest never waits for it.
    const canRate = rateSets && asks && !!justDone && !!after && !askFit && !askFeel && !!sets[justDone.id]?.[after.set]?.done
      && !(after.set === 0 && weight[justDone.id])
    const nRow = rows[cur.set]
    const nextWords = lighterNow
      ? `${t`${formatNumber(lighterNow.kg)} kg × ${lighterNow.reps}`}${eachSide(p)}`
      : setWords(nRow, p)
    const lighterN = lighterDone + 1
    const R = 92
    const C = 2 * Math.PI * R
    const line = coachLine(justDone, after)
    // The set just ticked off, said back under the clock: it took.
    const savedRow = justDone && after ? sets[justDone.id]?.[after.set] : undefined
    const saved = justDone && savedRow?.done ? setWords(savedRow, justDone) : null
    const fixable = !!justDone && !!savedRow?.done && !isTimed(justDone)
    return withOverlay(
      <div className={`live-screen rest${left <= 0 ? ' go' : ''}`} role="dialog" aria-modal="true" aria-label={t`Rest`} data-testid="live-rest">
        <div className="live-top">
          {leave}
          {pauseIt}
          {title}
          {chat}
          <button className="live-pill" onClick={() => run('finish')}>{t`Finish`}</button>
        </div>
        <div className={`live-body live-rest-body${fixable ? ' fixing' : ''}${ready ? ' pair' : ''}`}>
          {fixable && savedRow && <FixReps key={`${after?.pid}:${after?.set}`} reps={savedRow.reps} onFix={(v) => run('fixReps', v)} />}
          {askFit && justDone && (
            <section className="live-ask" aria-label={t`How was that weight?`} data-testid="live-fit">
              <h2>{t`How was that weight?`}</h2>
              <div className="live-ask-row">
                <button onClick={() => run('fit', justDone.id, 'light')}>{t`Too light`}</button>
                <button onClick={() => run('fit', justDone.id, 'right')}>{t`Right`}</button>
                <button onClick={() => run('fit', justDone.id, 'heavy')}>{t`Too heavy`}</button>
              </div>
            </section>
          )}
          {askFeel && justDone && feelAsk(justDone)}
          {canRate && justDone && after && (
            <section className="live-ask" aria-label={t`How was that set?`} data-testid="live-rate">
              {/* What the answer changed takes the question's place, so nothing moves under the thumb. */}
              <h2 aria-live="polite">{ratedLine(justDone, after.set) ?? t`How was that set?`}</h2>
              <div className="live-ask-row">
                {(['easy', 'hard'] as Felt[]).map((f) => {
                  const on = sets[justDone.id][after.set].felt === f
                  return (
                    <button key={f} aria-pressed={on} className={on ? 'on' : ''} onClick={() => run('rate', justDone.id, after.set, f)}>
                      {f === 'easy' ? t`Too easy` : t`Too hard`}
                    </button>
                  )
                })}
              </div>
            </section>
          )}
          {rest.total > 1 && (
            <div className="live-timer" role="timer" aria-live="polite">
              <svg viewBox="0 0 200 200" aria-hidden="true">
                <circle cx="100" cy="100" r={R} className="track" />
                <circle cx="100" cy="100" r={R} className="bar" style={{ strokeDasharray: C, strokeDashoffset: C * (1 - frac) }} />
              </svg>
              <div className="live-timer-text">
                <span className="live-timer-label">{left > 0 ? t`Rest` : t`Go`}</span>
                <b>{fmtClock(left)}</b>
                {saved && <span className="live-timer-saved" data-testid="live-saved"><Icon name="check" size={13} /> {saved}</span>}
              </div>
            </div>
          )}
          {rest.total > 1 && (
            <div className="live-adjust">
              <button onClick={() => run('moveRest', -15)} aria-label={t`15 seconds less`}>−15 s</button>
              <button onClick={() => run('moveRest', 15)} aria-label={t`15 seconds more`}>+15 s</button>
            </div>
          )}
          {line && !ready && (
            <p className="live-rest-coach" data-testid="live-coach">
              <span className="live-rest-coach-ic" aria-hidden="true"><Icon name="coach" size={14} /></span>
              <span>{line}</span>
            </p>
          )}
          <button className="live-next" data-testid="live-next"
            onClick={() => { setHowTo(p); if (hint) { setHint(false); writeHint({ ...readHint(), tapped: true }) } }}
            aria-label={t`Next: how to do ${p.display_name}`}>
            <span className="live-next-text">
              {/* Another exercise next (a back-to-back pair alternates): said, so the new
                  numbers aren't taken for this exercise's next set. */}
              <span className="live-next-label">{justDone && justDone.id !== p.id ? t`Next exercise` : t`Next set`}</span>
              <b>{p.display_name}</b>
              <span className="num">{lighterNow ? warmUpSetNo(lighterN, lighterSets.length) : t`Set ${cur.set + 1} of ${rows.length}`} · {nextWords}</span>
              {!!ready?.takes.length && <span className="num">{ready.takes.join(' · ')}</span>}
              {hint && !ready && <span className="live-next-hint" data-testid="live-next-hint">{t`Tap to see how`}</span>}
            </span>
            {nextFig(p) ?? <Icon name="chevron" size={18} />}
          </button>
          {thenPartner}
        </div>
        <div className="live-foot">
          <button className="live-cta light" onClick={() => run('leaveRest')}>{t`Start next set`}</button>
        </div>
      </div>
    )
  }

  const movement = figures?.[p.exercise_id]
  if (lighterNow) {
    const n = lighterDone + 1
    return (
      <div className={`live-screen${newLook ? ' look' : ''}`} role="dialog" aria-modal="true" aria-label={focusLabel(session.focus)} data-testid="live-lighter">
        <div className="live-top">
          {leave}
          {pauseIt}
          {title}
          <button className="live-pill" onClick={() => run('finish')}>{t`Finish`}</button>
        </div>
        {dots}
        <div className="live-body" key={`${p.id}-lighter-${n}`}>
          {movement && <button className="live-fig" onClick={() => setHowTo(p)} aria-label={t`How to do ${p.display_name}`}><Figure id={p.exercise_id} movement={movement} bare /></button>}
          <h1 className="live-name">{p.display_name}</h1>
          <p className="live-setno">{warmUpSetNo(n, lighterSets.length)}</p>
          <p className="live-lighter num" data-testid="live-lighter-load">{`${t`${formatNumber(lighterNow.kg)} kg × ${lighterNow.reps}`}${eachSide(p)}`}</p>
        </div>
        <div className="live-foot">
          <button className="live-cta" onClick={() => run('doneLighter')}>{t({ context: 'live set button', message: 'Done' })}</button>
          <button className="live-skip" onClick={() => run('skipLighter')}>{lighterSets.length === 1 ? t`Skip warm-up set` : t`Skip warm-up sets`}</button>
        </div>
      </div>
    )
  }
  const openHere = rows.filter((r) => !closed(r)).length
  const whyOf = askWhy && !skipWhy[askWhy] ? byId.get(askWhy) : undefined
  const running = timed && !!work
  const setNo = cur.set + 1
  /** What this set was expected to be: the set before it today, else what the workout
   *  started from (last time, the coach's weight; a first guess isn't something they did). */
  const expected = () => {
    const before = rows.slice(0, cur.set).filter((r) => r.done).pop()
    if (before) return { kg: num(before.kg), reps: num(before.reps) }
    const f = firstSets(p, plan ? lastLoadFor(plan, p.display_name, session.date) : null)[0]
    return { kg: isGuess(p) ? null : num(f.kg), reps: num(f.reps) }
  }
  const sureKey = `${p.id} ${row.kg} ${row.reps}`
  const oddHere = timed || sure.includes(sureKey) ? null : oddEntry({ kg: showKg ? num(row.kg) : null, reps: num(row.reps) }, expected())
  /** The ask belongs to this set and this number: moving on or fixing the number drops it. */
  const setId = `${p.id}:${cur.set}`
  const oddId = `${setId}:${oddHere}`
  /** Done, unless how many reps isn't known yet (only the range asked for), or a number looks
   *  mistyped: then it asks first (the athlete's answer wins). */
  function tapDone() {
    if (row!.range) { setAskReps(setId); return }
    if (oddHere) { setOdd(oddId); return }
    setOdd(null)
    run('done')
  }
  const kgStepper = showKg && (
    <div className="live-stepper">
      <label htmlFor="live-kg">{p.load_per && !p.one_implement ? t`kg each` : t`kg`}</label>
      <div>
        <button onClick={() => bump('kg', -weightStep(p, num(row.kg) ?? 0))} aria-label={t`Less weight`}>−</button>
        <input id="live-kg" inputMode="decimal" value={typedNumber(row.kg)} placeholder="—" onChange={(e) => edit('kg', e.target.value)} />
        <button onClick={() => bump('kg', weightStep(p, num(row.kg) ?? 0))} aria-label={t`More weight`}>+</button>
      </div>
    </div>
  )
  const howToLink = <button className={`live-link${newLook ? ' live-howto' : ''}`} onClick={() => setHowTo(p)}>{t`How to`}</button>
  const fewest = Math.max(1, (p.rep_low ?? 1) - 2)
  const howMany = p.per_side ? t`How many reps each side?` : t`How many reps?`
  const repsAsk = row.range && askReps === setId && (
    <section className="live-why" aria-label={howMany} data-testid="live-how-many">
      <h2>{howMany}</h2>
      <div className="live-why-row reps">
        {Array.from({ length: (p.rep_high ?? fewest) + 3 - fewest }, (_, i) => fewest + i).map((n) => (
          <button key={n} onClick={() => { edit('reps', String(n)); run('done') }}>{n}</button>
        ))}
        <button className="other" onClick={() => { setAskReps(null); document.getElementById('live-reps')?.focus() }}>{t({ context: 'how many reps, a number not listed', message: 'Other' })}</button>
      </div>
    </section>
  )
  const askOdd = oddHere && odd === oddId ? oddHere : null
  const was = expected()
  const weightNow = formatNumber(num(row.kg) ?? 0)
  const repsNow = row.reps
  const oddAsk = askOdd && (
    <section className="live-why" aria-label={t`Check the number`} data-testid="live-odd">
      <h2>{askOdd === 'kg'
        ? t`${formatNumber(num(row.kg) ?? 0)} kg instead of ${formatNumber(was.kg ?? 0)} kg, is that right?`
        : t`${row.reps} reps instead of ${was.reps ?? 0}, is that right?`}</h2>
      <div className="live-why-row">
        <button onClick={() => { setSure((xs) => [...xs, sureKey]); setOdd(null); run('done') }}>{askOdd === 'kg' ? t`Yes, log ${weightNow} kg` : t`Yes, log ${repsNow} reps`}</button>
        <button onClick={() => { setOdd(null); document.getElementById(askOdd === 'kg' ? 'live-kg' : 'live-reps')?.focus() }}>{askOdd === 'kg' ? t`Change the weight` : t`Change the reps`}</button>
      </div>
    </section>
  )
  return withOverlay(
    <div className={`live-screen${newLook ? ' look' : ''}`} role="dialog" aria-modal="true" aria-label={focusLabel(session.focus)} data-testid="live-workout">
      <div className="live-top">
        {leave}
        {pauseIt}
        {title}
        {chat}
        <button className="live-pill" onClick={() => run('finish')}>{t`Finish`}</button>
      </div>
      {dots}
      <div className={`live-body${timed && work && (showKg || box.canAdd) ? ' weighing' : ''}`} key={`${p.id}-${cur.set}`}>
        {movement && <button className={`live-fig${work?.first != null ? ' other-side' : ''}`} onClick={() => setHowTo(p)} aria-label={t`How to do ${p.display_name}`}><Figure id={p.exercise_id} movement={movement} bare /></button>}
        <h1 className="live-name">
          <button className="live-name-pick" onClick={() => (isAdded ? setMoreFor(p.id) : setPicking(p.id))} aria-label={t`${p.display_name}, change exercise`} data-testid="live-exercise-name">
            {p.display_name}<span className="live-name-icon" aria-hidden="true"><Icon name="down" size={20} /></span>
          </button>
        </h1>
        {p.planned_display_name && <p className="live-instead">{t`Instead of ${p.planned_display_name}`}</p>}
        {!row.done && <p className="live-cue">{cue}{!newLook && <>{cue ? ' · ' : ''}{howToLink}</>}
          {!running && p.needs_station && <> · <button className="live-link" data-testid="live-taken" onClick={() => (isAdded ? setMoreFor(p.id) : setTaken(p.id))}>{t`Equipment taken?`}</button></>}</p>}
        <p className="live-setno">
          {/* Back on a set already done: it is put right, not done again. */}
          {row.done ? t`Change set ${setNo}` : t`Set ${cur.set + 1} of ${rows.length}`}
          {partner && !row.done ? ` · ${t`back to back with ${partner.display_name}`}` : ''}
          {openHere > 1 && !running && !row.done && <> · <button className="live-link" onClick={() => run('skip', true)}>{t`Skip exercise`}</button></>}
          {newLook && howToLink}
        </p>
        {timed && work ? (() => {
          const lead = now < work.start
          const left = lead ? work.start - now : work.until - now
          const frac = lead ? 1 : Math.max(0, Math.min(1, left / (work.until - work.start)))
          const R = 92
          const C = 2 * Math.PI * R
          return (
            <div className="live-timer work" role="timer" data-testid="live-work">
              <svg viewBox="0 0 200 200" aria-hidden="true">
                <circle cx="100" cy="100" r={R} className="track" />
                <circle cx="100" cy="100" r={R} className="bar" style={{ strokeDasharray: C, strokeDashoffset: C * (1 - frac) }} />
              </svg>
              <div className="live-timer-text">
                {lead && <span className="live-timer-label">{t`Get ready`}</span>}
                <b>{lead ? Math.ceil(left / 1000) : fmtClock(left)}</b>
                {switchesSides(p) && <span className="live-timer-label" data-testid="live-side">{sideWords(live, p, lead)}</span>}
              </div>
            </div>
          )
        })() : (
        <div className={`live-steppers${showKg ? '' : ' one'}`}>
          {kgStepper}
          {inMinutes ? (
            <div className="live-stepper">
              <label htmlFor="live-reps">{t`minutes`}</label>
              <div>
                <button onClick={() => bump('reps', -60)} aria-label={t`Fewer minutes`}>−</button>
                <input id="live-reps" inputMode="decimal" value={minutesShown(row.reps)} placeholder="—" onChange={(e) => editMinutes(e.target.value)} />
                <button onClick={() => bump('reps', 60)} aria-label={t`More minutes`}>+</button>
              </div>
            </div>
          ) : (
            <div className="live-stepper">
              <label htmlFor="live-reps">{repsLabel(p)}</label>
              <div>
                <button onClick={() => bump('reps', timed ? -5 : -1)} aria-label={timed ? t`Fewer seconds` : t`Fewer reps`}>−</button>
                <input id="live-reps" inputMode="numeric" value={row.range ? '' : row.reps} placeholder={row.range ?? '—'} className={row.range ? 'range' : undefined} onChange={(e) => edit('reps', e.target.value)} />
                <button onClick={() => bump('reps', timed ? 5 : 1)} aria-label={timed ? t`More seconds` : t`More reps`}>+</button>
              </div>
            </div>
          )}
        </div>
        )}
        {/* A timed set often starts by itself, so its weight can also be set while it runs. */}
        {timed && work && kgStepper && <div className="live-steppers one running">{kgStepper}</div>}
        {box.canAdd && <button className="live-link center" onClick={box.open}>{t`Add weight`}</button>}
        {rows.length > 1 && (
          <ol className="live-done-sets" data-testid="live-done-sets" aria-label={t`Sets`}>
            {rows.map((r, k) => {
              if (k === cur.set) return null
              const n = k + 1
              // A set behind them can be put right: tap it.
              const back = (words: ReactNode) => <button onClick={() => run('goToSet', p.id, k)}>{words}<Icon name="pencil" size={13} /></button>
              if (closed(r) && !r.done) return <li key={k} className="skipped">{back(t`Set ${n} skipped`)}</li>
              // A set after this one takes its weight (as Done carries it), so it says so already.
              const what = setWords(k > cur.set && !closed(r) && !row.done ? { ...r, kg: row.kg } : r, p)
              return r.done
                ? <li key={k} className="done">{back(<><Icon name="check" size={13} /> {t`Set ${n}: ${what}`}</>)}</li>
                : <li key={k} className="todo">{t`Set ${n}: ${what}`}</li>
            })}
          </ol>
        )}
      </div>
      <div className="live-foot">
        {repsAsk}
        {oddAsk}
        {whyOf && (
          <section className="live-why" aria-label={t`Why skip ${whyOf.display_name}?`} data-testid="live-why">
            <h2>{t`Why skip ${whyOf.display_name}?`}</h2>
            <div className="live-why-row">
              {SKIP_REASONS.map((w) => (
                <button key={w} onClick={() => run('skipReason', whyOf.id, w)}>
                  {skipReasonLabel(w)}
                </button>
              ))}
            </div>
          </section>
        )}
        {!repsAsk && <div className="live-foot-row">
          {!running && !closed(row) && <button className="live-skip" onClick={() => run('skip')}>{t`Skip set`}</button>}
          {row.done && asItWas && <button className="live-skip" onClick={() => run('cancelFix')}>{t`Cancel`}</button>}
          {timed && !work && !row.done
            ? <button className="live-cta" onClick={() => run('startTimed')} disabled={!(num(row.reps) ?? 0)}>{t`Start`}</button>
            : <button className="live-cta" onClick={tapDone}>{row.done ? t`Save` : running && now < work.start ? t`Start now` : onFirstSide(live, p) ? t`Skip to the other side` : t({ context: 'live set button', message: 'Done' })}</button>}
        </div>}
      </div>
    </div>
  )
}

/** The coach's one line at the end: what it heard, in plain words. How it felt is saved
 *  with the log as reps left in the tank, which the next workouts' weights are set from. */
function coachNote(easy: string[], hard: string[], firstTime = false): string {
  if (easy.length && hard.length) {
    const e = easy.join(', ')
    const h = hard.join(', ')
    return t`Noted: ${e} felt easy, ${h} felt hard. Your next workouts take that into account.`
  }
  if (easy.length) {
    const e = easy.join(', ')
    return t`Noted: ${e} felt easy. Your next workouts take that into account.`
  }
  if (hard.length) {
    const h = hard.join(', ')
    return t`Noted: ${h} felt hard. Your next workouts take that into account.`
  }
  if (firstTime) return t`Good start. Next time, we build on these numbers.`
  return t`Good work. Your next workouts build on today.`
}

/** `left`: milliseconds of the countdown running, if any. */
interface Glance { name: string; detail?: string; set?: string; left: number | null }

/** The workout tucked away, at the top of every tab: what is on now and its countdown. A tap
 *  goes back to it. */
function LiveBanner({ name, detail, set, left, onOpen }: Glance & { onOpen: () => void }) {
  return (
    <button className="live-banner" onClick={onOpen} data-testid="live-banner">
      <span className="sr-only">{t`Back to workout`}</span>
      <span className="live-banner-text"><b>{name}</b><small>{detail && <span>{detail}</span>}{set && <span className="set">{detail && ' · '}{set}</span>}</small></span>
      {left != null && <span className="live-banner-left num" role="timer">{fmtClock(left)}</span>}
      <Icon name="down" size={20} />
    </button>
  )
}
