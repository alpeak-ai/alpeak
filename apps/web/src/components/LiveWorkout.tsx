import { useEffect, useMemo, useRef, useState, type ReactNode } from 'react'
import { plural, t } from '@lingui/core/macro'
import { formatNumber, parseDecimal } from '../i18n'
import { useStore } from '../store'
import type { ActualEntry, Plan, Prescription, Session, SkipReason } from '../types'
import { countUse, doneInsteadOptions, getHowTo, moreAfter, sessionBests } from '../api'
import { localIso } from '../lib/healthUpload'
import { SKIP_REASONS, skipReasonLabel, useAfterSkips } from '../lib/skips'
import type { ExerciseHowTo } from '../types'
import { afterWorkout, allSessions, isOpen, fmtWork, focusLabel, isTimed, lastActual, lastLoadFor, liftCue } from '../lib/plan'
import { errMsg, patchSession, saveLog } from '../lib/sessionOps'
import { fitStep, weightStep } from '../lib/weights'
import { Figure } from '../figure/Figure'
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
import { climbMoment } from '../lib/climb'
import { ClimbMomentCard } from './ClimbMoment'
import { useWakeLock } from '../lib/wakeLock'
import { go as goCue, stop as stopCue, tick, unlockSound } from '../lib/cue'
import { SoundsRow } from './SoundsRow'

/** One set: what to lift (kg) and how many reps (seconds for timed work). */
type SetRow = { kg: string; reps: string; done: boolean; skipped?: boolean }
/** A set is behind them: done, or skipped. */
const closed = (r?: SetRow) => !!r && (r.done || !!r.skipped)
/** How an exercise felt, asked after its last set: the reps left in the tank it stands for
 *  (stored as effort, 10 − left), which the next workouts' weights are set from. */
type Feel = 'easy' | 'right' | 'hard'
const LEFT: Record<Feel, number> = { easy: 4, right: 2, hard: 0 }
/** How a first-guess weight felt on the first set: the sets after it move a step. */
type Fit = 'light' | 'right' | 'heavy'
/** One step of the workout: a set of one exercise, in the order they are done (an
 *  exercise's sets in a row; two done back to back alternate, round by round). */
type Step = { pid: string; set: number }

interface Saved {
  sessionId: string
  startedAt: number
  sets: Record<string, SetRow[]>
  feel: Record<string, Feel>
  weight?: Record<string, Fit>
  /** Why an exercise's sets were skipped, when they said. */
  skipWhy?: Record<string, SkipReason>
  /** The step on screen, and the rest running after it (ms since epoch), if any. */
  step?: number
  restUntil?: number | null
  restTotal?: number
  /** A timed set running on screen: counting from `start` (after a short get-ready) to `until`. */
  work?: Work | null
  /** The warm-up step on screen, or how it ended; its timer's end (ms since epoch). */
  warm?: number | 'done' | 'skipped'
  warmUntil?: number | null
  /** Lighter sets done per exercise (-1: skipped). Never logged. */
  lighter?: Record<string, number>
  /** The easy cardio offered after the workout that they said they did. */
  afterDone?: Record<string, boolean>
  /** Another exercise done in place of a planned one (tap on its name). */
  instead?: Record<string, Instead>
  /** Liked doing it, or not (thumbs under how it felt). */
  liked?: Record<string, boolean>
  /** Exercises moved to the end ("Taken?" > Do it later), in the order they were moved. */
  later?: string[]
  /** Swap choices per exercise, fetched as the workout started (for a gym with no signal). */
  swaps?: Record<string, Instead[]>
  /** Exercises added once the workout was done ("Add an exercise"), in the order added. */
  added?: Prescription[]
  /** Exercises that ended the workout before one was added: the summary still asks how they felt. */
  endedOn?: string[]
}

type Work = { start: number; until: number; lead: boolean }

/** Seconds to get in place before a timed set started by a tap (or straight after another
 *  exercise); a rest's last three ticks already count down when it ends by itself. */
const LEAD_MS = 3000
/** A timed set this long or longer is counted in minutes (a few minutes on the bike). */
const LONG_SECONDS = 120

// Also read by src/liveUpdate.ts: the app never switches to a new release mid-workout.
const KEY = 'alpeak.liveWorkout'

/** The Next card's "tap to see how", for a person's first workouts only: gone once they've
 *  tapped it, or after three workouts (Thib, 2026-12-08: show it so they learn). */
const HINT_KEY = 'alpeak.nextHint'
const HINT_WORKOUTS = 3
/** The chat button's "Tell your coach how it's going", for the first two workouts, until used. */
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
function store(s: Saved | null) {
  try { if (s) localStorage.setItem(KEY, JSON.stringify(s)); else localStorage.removeItem(KEY) } catch { /* private mode */ }
}

/** A typed number, or null when the box is empty or not a number. */
const num = (v: string) => {
  const n = parseDecimal(v)
  return Number.isNaN(n) ? null : n
}

const fmtClock = (ms: number) => {
  const s = Math.max(0, Math.ceil(ms / 1000))
  return `${Math.floor(s / 60)}:${String(s % 60).padStart(2, '0')}`
}

/** The sets in the order they are done: each exercise's sets in a row, and exercises done
 *  back to back alternate set by set (A1, B1, A2, B2…). */
/** The workout's exercises with those moved to the end ("Do it later") last, in the order
 *  they were moved. Two done back to back move together. */
export function withLater(list: Prescription[], later: string[]): Prescription[] {
  if (!later.length) return list
  const groups: Prescription[][] = []
  for (let i = 0; i < list.length; i++) {
    const p = list[i]
    if (p.superset_group && list[i + 1]?.superset_group === p.superset_group) { groups.push([p, list[i + 1]]); i++ } else groups.push([p])
  }
  const rank = (g: Prescription[]) => Math.max(...g.map((x) => later.indexOf(x.id)))
  return [...groups.filter((g) => rank(g) < 0), ...groups.filter((g) => rank(g) >= 0).sort((a, b) => rank(a) - rank(b))].flat()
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

function stepsOf(list: Prescription[], sets: Record<string, SetRow[]>): Step[] {
  const out: Step[] = []
  for (let i = 0; i < list.length; i++) {
    const p = list[i]
    const pair = p.superset_group && list[i + 1]?.superset_group === p.superset_group ? [p, list[i + 1]] : null
    if (pair) {
      const rounds = Math.max(...pair.map((x) => sets[x.id]?.length ?? x.sets))
      for (let r = 0; r < rounds; r++) for (const x of pair) if (r < (sets[x.id]?.length ?? x.sets)) out.push({ pid: x.id, set: r })
      i++
    } else {
      for (let r = 0; r < (sets[p.id]?.length ?? p.sets); r++) out.push({ pid: p.id, set: r })
    }
  }
  return out
}

/** The workout, live, in the gym, one set at a time: the set to do now with its weight and
 *  reps filled in and one Done; then the whole screen is the rest, with what comes next.
 *  How it felt is one tap after an exercise's last set, and the summary saves it as the
 *  workout's log. Kept on this device while it runs, so leaving loses nothing. */
export function LiveWorkout({ session: planned, onClose }: { session: Session; onClose: () => void }) {
  const { plan, offline, replacePlan, reloadPlan, refreshPending, toast, coachOverWorkout, setCoachOverWorkout } = useStore()
  const afterSkips = useAfterSkips()
  const afterInstead = useAfterInstead()
  const afterTaste = useAfterTaste()
  const [later, setLater] = useState<string[]>(() => savedWorkout(planned.id)?.later ?? [])
  const [swaps, setSwaps] = useState<Record<string, Instead[]>>(() => savedWorkout(planned.id)?.swaps ?? {})
  /** The exercise whose "Taken?" is open. */
  const [taken, setTaken] = useState<string | null>(null)
  /** Short hard efforts ended the workout: a few easy minutes before the summary, so it
   *  ends on a good note (people remember a workout by how it ended). */
  const [easy, setEasy] = useState<{ until: number; total: number } | null>(null)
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
  // The bubble shows for a few seconds, never sitting over the workout.
  useEffect(() => {
    if (!chatHint) return
    const id = window.setTimeout(() => setChatHint(false), 8000)
    return () => window.clearTimeout(id)
  }, [chatHint])
  // Leaving the workout closes a coach opened over it.
  useEffect(() => () => setCoachOverWorkout(false), [setCoachOverWorkout])
  // The coach changed today's workout (from the chat over it): new exercises get their
  // sets, one not started takes the new numbers, one in progress keeps what's done and
  // gets the new count.
  useEffect(() => {
    setSets((cur) => {
      let changed = false
      const out: Record<string, SetRow[]> = { ...cur }
      for (const x of list) {
        const have = cur[x.id]
        const fresh = firstSets(x, plan ? lastLoadFor(plan, x.display_name, session.date) : null)
        if (!have) { out[x.id] = fresh; changed = true; continue }
        const started = have.some(closed)
        if (!started && (have.length !== fresh.length || have[0]?.reps !== fresh[0]?.reps)) { out[x.id] = fresh; changed = true; continue }
        if (started && have.length !== Math.max(1, x.sets)) {
          const n = Math.max(1, x.sets, have.filter(closed).length)
          const last = have[have.length - 1]
          out[x.id] = n > have.length ? [...have, ...Array.from({ length: n - have.length }, () => ({ ...last, done: false, skipped: false }))] : have.slice(0, n)
          changed = true
        }
      }
      return changed ? out : cur
    })
  }, [list]) // eslint-disable-line react-hooks/exhaustive-deps
  const [startedAt, setStartedAt] = useState(() => resumed?.startedAt ?? Date.now())
  const [sets, setSets] = useState<Record<string, SetRow[]>>(() => resumed?.sets ?? Object.fromEntries(list.map((p) => [p.id, firstSets(p, plan ? lastLoadFor(plan, p.display_name, session.date) : null)])))
  const [feel, setFeel] = useState<Record<string, Feel>>(() => resumed?.feel ?? {})
  const [weight, setWeight] = useState<Record<string, Fit>>(() => resumed?.weight ?? {})
  const [skipWhy, setSkipWhy] = useState<Record<string, SkipReason>>(() => resumed?.skipWhy ?? {})
  const [afterDone, setAfterDone] = useState<Record<string, boolean>>(() => resumed?.afterDone ?? {})
  /** The exercise just skipped: the next screen asks why (one tap, never in the way). */
  const [askWhy, setAskWhy] = useState<string | null>(null)
  const steps = useMemo(() => stepsOf(list, sets), [list, sets])
  const [step, setStep] = useState(() => {
    if (resumed?.step != null) return resumed.step
    const open = steps.findIndex((s) => !closed(sets[s.pid]?.[s.set]))
    return open < 0 ? 0 : open
  })
  const [rest, setRest] = useState<{ until: number; total: number } | null>(() =>
    resumed?.restUntil ? { until: resumed.restUntil, total: resumed.restTotal ?? 60 } : null)
  /** The set just done, while its rest screen shows (for the questions about it). */
  const [after, setAfter] = useState<Step | null>(null)
  /** Each exercise's how-to, fetched as its rest starts: the coach's one line in the rest. */
  const [tips, setTips] = useState<Record<string, ExerciseHowTo | null>>({})
  /** The set of each exercise the coach said "more than last time" about (once each). */
  const cheered = useRef<Map<string, number>>(new Map())
  const [now, setNow] = useState(Date.now())
  /** When the workout ended (the summary is on screen): its clock stops there. */
  const [endedAt, setEndedAt] = useState<number | null>(null)
  const summary = endedAt != null
  /** The summary's new bests (prescription ids); null until known, or when it can't ask. */
  const [bests, setBests] = useState<string[] | null>(null)
  /** Lifts never done before (prescription ids): the summary's "starting line". */
  const [firsts, setFirsts] = useState<string[]>([])
  /** The summary's line on the days people usually give up (server's, true numbers). */
  const [milestone, setMilestone] = useState<string | null>(null)
  // Read from the plan as it was before this save (it reloads with this session done).
  const before = useRef<Plan | null>(null)
  if (!before.current && plan && !summary) before.current = plan
  const moment = before.current ? climbMoment(before.current, session.id) : null
  const [busy, setBusy] = useState(false)
  const [howTo, setHowTo] = useState<Prescription | null>(null)
  /** The whole workout, open over the live screen: what's done, where they are, what's left. */
  const [overview, setOverview] = useState(false)
  const [figures, setFigures] = useState<Record<string, Movement> | null>(null)
  /** A timed set's countdown, while it runs. */
  const [work, setWork] = useState<Work | null>(() => resumed?.work ?? null)
  /** The ticks and tones already played (`<moment>:<seconds left>`), so each plays once. */
  const cued = useRef<Set<string>>(new Set())
  /** What the timers do when they run out, set on each render (they need this render's sets). */
  const onTime = useRef<{ restOver: () => void; workOver: () => void; warmOver: () => void }>({ restOver: () => {}, workOver: () => {}, warmOver: () => {} })
  /** The rest is still asking something unanswered: it waits for the answer before moving on. */
  const asking = useRef(false)
  const warmSteps = session.warm_up?.steps ?? []
  /** The warm-up step on screen, or how the warm-up ended ('done' too when there is none). */
  const [warm, setWarm] = useState<number | 'done' | 'skipped'>(() => resumed?.warm ?? (warmSteps.length ? 0 : 'done'))
  const [warmUntil, setWarmUntil] = useState<number | null>(() =>
    resumed ? resumed.warmUntil ?? null : warmSteps.length ? Date.now() + warmSteps[0].seconds * 1000 : null)
  /** Lighter sets done before each lift's first working set (-1: skipped); never logged. */
  const [lighter, setLighter] = useState<Record<string, number>>(() => resumed?.lighter ?? {})
  const inWarmUp = typeof warm === 'number' && !!warmSteps[warm]

  // The screen stays on from the first set to the end: it is never touched mid-set.
  useWakeLock(!summary)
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
    store({ sessionId: session.id, startedAt, sets, feel, weight, skipWhy, step, restUntil: rest?.until ?? null, restTotal: rest?.total, work, warm, warmUntil, lighter, afterDone, instead, liked, later, swaps, added, endedOn })
  }, [session.id, startedAt, sets, feel, weight, skipWhy, step, rest, work, warm, warmUntil, lighter, afterDone, instead, liked, later, swaps, added, endedOn])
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
    if (summary) return
    setNow(Date.now())
    const id = window.setInterval(() => setNow(Date.now()), 250)
    return () => window.clearInterval(id)
  }, [summary])
  // The next exercise's how-to, for the coach's line while resting (once per exercise).
  const upNext = steps[Math.min(step, steps.length - 1)]
  const nextExercise = rest && upNext ? byId.get(upNext.pid)?.exercise_id ?? null : null
  useEffect(() => {
    if (!nextExercise || offline || nextExercise in tips) return
    let live = true
    getHowTo(nextExercise).then((h) => live && setTips((x) => ({ ...x, [nextExercise]: h })))
      .catch(() => live && setTips((x) => ({ ...x, [nextExercise]: null })))
    return () => { live = false }
  }, [nextExercise, offline, tips])

  // The last three seconds of a rest, a get-ready or a timed set tick; zero plays "go", or
  // "stop" at the end of a timed set. A moment long past (the app was in the background)
  // stays quiet.
  useEffect(() => {
    if (summary) return
    const moments: [number, () => void][] = inWarmUp && warmUntil ? [[warmUntil, goCue]] : rest ? [[rest.until, goCue]]
      : work ? [...(work.lead ? [[work.start, goCue] as [number, () => void]] : []), [work.until, stopCue]] : []
    for (const [at, zero] of moments) {
      const left = Math.ceil((at - now) / 1000)
      const key = `${at}:${Math.max(0, left)}`
      if (cued.current.has(key)) continue
      if (left >= 1 && left <= 3) { cued.current.add(key); tick() }
      else if (left <= 0 && now - at < 2000) { cued.current.add(key); zero() }
    }
  }, [rest, work, now, summary, inWarmUp, warmUntil])
  // Time's up: the rest moves on to the next set by itself (once its question is answered),
  // and a timed set counts as done, with the rest after it starting.
  useEffect(() => {
    if (summary) return
    // Reading the next exercise's how-to holds the rest too: closing it moves on if time is up.
    if (howTo || overview || coachOverWorkout) return
    // A warm-up step's time up: the next one starts by itself.
    if (inWarmUp) { if (warmUntil && now >= warmUntil) onTime.current.warmOver(); return }
    if (easy) { if (now >= easy.until) { setEasy(null); finish() } return }
    if (rest && now >= rest.until && !asking.current) onTime.current.restOver()
    else if (!rest && work && now >= work.until) onTime.current.workOver()
  }, [rest, work, now, summary, howTo, overview, coachOverWorkout, inWarmUp, warmUntil, easy]) // eslint-disable-line react-hooks/exhaustive-deps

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
    const partner = list.find((q) => q.id !== takenWas.id && !!takenWas.superset_group && q.superset_group === takenWas.superset_group)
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
  const elapsed = fmtClock((endedAt ?? now) - startedAt)
  const cur = steps[Math.min(step, steps.length - 1)]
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
  const showKg = !timed && (row.kg !== '' || p.needs_weight === true)
  const exIndex = list.indexOf(p)
  /** The exercise done back to back with this one, set by set (they alternate). */
  const partner = p.superset_group ? list.find((x) => x.id !== p.id && x.superset_group === p.superset_group) : undefined
  /** The lighter set to do now, before this lift's first working set (never logged). */
  const lighterSets = session.lighter_sets?.[p.id] ?? []
  const lighterDone = lighter[p.id] ?? 0
  const lighterNow = cur.set === 0 && !closed(row) && lighterDone >= 0 && lighterDone < lighterSets.length
    ? lighterSets[lighterDone] : null
  onTime.current = {
    restOver: () => leaveRest(true),
    workOver: () => { if (work) done(work.until) },
    warmOver: () => nextWarm(),
  }

  /** Nothing known about this lift: the weight filled in is the coach's first guess. */
  const isGuess = (x: Prescription) => !isTimed(x) && x.guess_kg != null && x.start_kg == null && !lastActual(x)
    && lastLoadFor(plan, x.display_name, session.date) == null

  const edit = (f: 'kg' | 'reps', v: string) =>
    setSets((s) => ({ ...s, [p.id]: s[p.id].map((r, k) => (k === cur.set ? { ...r, [f]: v.replace(/[^\d.,]/g, '') } : r)) }))
  const bump = (f: 'kg' | 'reps', by: number) => {
    const n = Math.max(0, Math.round(((num(row[f]) ?? 0) + by) * 10) / 10)
    edit(f, n ? String(n) : '')
  }
  /** The minutes box of a long timed set: shown in minutes, kept in seconds. */
  const minutesShown = (secs: string) => { const n = num(secs); return n == null ? '' : formatNumber(Math.round(n / 6) / 10) }
  const editMinutes = (v: string) => { const n = num(v.replace(/[^\d.,]/g, '')); edit('reps', n == null ? '' : String(Math.round(n * 60))) }

  /** The first step from `from` whose set isn't done yet, or -1. */
  const nextOpen = (s: Record<string, SetRow[]>, from: number) => {
    const all = stepsOf(list, s)
    for (let i = from; i < all.length; i++) if (!closed(s[all[i].pid]?.[all[i].set])) return i
    for (let i = 0; i < from; i++) if (!closed(s[all[i].pid]?.[all[i].set])) return i
    return -1
  }

  /** A timed set's countdown, from now: right away, or after a short get-ready. */
  function startWork(s: Step, all: Record<string, SetRow[]>, lead: boolean) {
    const x = byId.get(s.pid)
    const secs = num(all[s.pid]?.[s.set]?.reps ?? '') ?? 0
    if (!x || !isTimed(x) || secs <= 0) return
    const start = Date.now() + (lead ? LEAD_MS : 0)
    setWork({ start, until: start + secs * 1000, lead })
  }

  /** Off the rest to the set it showed as next; a timed one starts counting. `byItself`:
   *  the rest ran out (its last ticks were the get-ready), not tapped away. */
  function leaveRest(byItself: boolean) {
    setRest(null)
    setAfter(null)
    const s = steps[step]
    if (s) startWork(s, sets, !byItself)
  }

  /** The workout ends here: the clock stops, and so do the rest and any timed set, their
   *  sounds and buzzes; the screen may dim again. */
  function finish() {
    setRest(null)
    setWork(null)
    try { navigator.vibrate?.(0) } catch { /* not supported */ }
    setEndedAt(Date.now())
  }

  /** Back from the summary: the workout carries on, and the time on the summary doesn't count. */
  function resume() {
    if (endedAt != null) setStartedAt((s) => s + Date.now() - endedAt)
    setEndedAt(null)
  }

  /** This set is done (`at`: when it ended, if not now; `seconds`: how long a timed set
   *  stopped early really lasted). */
  function done(at?: number, seconds?: number) {
    setWork(null)
    setAskWhy(null)
    // This set is done; its numbers carry to the sets of this exercise still to do.
    const thisRow = seconds != null ? { ...row, reps: String(seconds) } : row
    const next = { ...sets, [p.id]: rows.map((r, k) => (k === cur.set ? { ...thisRow, done: true, skipped: false } : k > cur.set && !closed(r) ? { ...r, kg: row.kg, reps: row.reps } : r)) }
    setSets(next)
    const to = nextOpen(next, step + 1)
    const lastOfExercise = next[p.id].every(closed)
    if (to < 0) {
      // Every set done: the last exercise's question is on the summary.
      setAfter(null)
      // The last thing was short hard efforts: a few easy minutes first, not the summary
      // straight after the hardest moment.
      const easySecs = p.rest_seconds ?? 0
      if (isTimed(p) && p.sets > 1 && easySecs > 0) {
        setWork(null)
        setEasy({ until: Date.now() + easySecs * 1000, total: easySecs })
        return
      }
      finish()
      return
    }
    const nextStep = stepsOf(list, next)[to]
    const partnerNext = !!p.superset_group && byId.get(nextStep.pid)?.superset_group === p.superset_group && nextStep.pid !== p.id
    const secs = partnerNext ? (p.rest_after_seconds ?? 0) : (p.rest_seconds ?? 0)
    setStep(to)
    const asks = lastOfExercise || (cur.set === 0 && isGuess(p) && !weight[p.id] && next[p.id].some((r) => !closed(r)))
    if (secs > 0 || asks) {
      setAfter(cur)
      setRest({ until: (at ?? Date.now()) + secs * 1000, total: Math.max(1, secs) })
    } else {
      // No rest (the next exercise of a circuit): a timed one starts after a get-ready.
      startWork(nextStep, next, true)
    }
  }

  /** Skip this set, or (`whole`) every set of this exercise still to do: nothing was done, so
   *  no rest; the next set is on screen, which asks why once. */
  function skip(whole = false) {
    setWork(null)
    const next = { ...sets, [p.id]: rows.map((r, k) => (k === cur.set || (whole && !closed(r)) ? { ...r, skipped: true } : r)) }
    setSets(next)
    if (!skipWhy[p.id]) setAskWhy(p.id)
    const to = nextOpen(next, step + 1)
    if (to < 0) { finish(); return }
    setStep(to)
    const s = stepsOf(list, next)[to]
    // Into a circuit's timed station: it starts after a get-ready, like after Done.
    if (s.pid !== p.id) startWork(s, next, true)
  }

  function doneLighter() {
    if (!lighterNow) return
    setLighter((l) => ({ ...l, [p.id]: lighterDone + 1 }))
    const secs = lighterNow.rest_seconds ?? 0
    if (secs > 0) {
      setAfter(null)
      setRest({ until: Date.now() + secs * 1000, total: secs })
    }
  }

  /** The next warm-up step, or the workout once the last one is done (or `skip`ped). */
  function nextWarm(skip = false) {
    if (typeof warm !== 'number') return
    const to = warm + 1
    if (skip || to >= warmSteps.length) {
      setWarm(skip ? 'skipped' : 'done')
      setWarmUntil(null)
      // A timed first set starts after a get-ready, as after a rest.
      if (!lighterNow && steps[step]) startWork(steps[step], sets, true)
      return
    }
    setWarm(to)
    setWarmUntil(Date.now() + warmSteps[to].seconds * 1000)
  }

  /** An answer during the rest: a moment to see it taken before the rest moves on. */
  function answered() {
    setRest((r) => r && { ...r, until: Math.max(r.until, Date.now() + 1200) })
  }

  function fit(pid: string, f: Fit) {
    setWeight((w) => ({ ...w, [pid]: f }))
    answered()
    if (f === 'right') return
    const x = byId.get(pid)!
    const first = num(sets[pid]?.[0]?.kg ?? '') ?? 0
    const by = fitStep(x, first) * (f === 'light' ? 1 : -1)
    setSets((s) => ({
      ...s,
      [pid]: s[pid].map((r) => {
        if (r.done) return r
        const kg = Math.max(0, (num(r.kg) ?? 0) + by)
        return { ...r, kg: kg ? String(kg) : '' }
      }),
    }))
  }

  /** "Taken?" > Do it later: the exercise (with its back-to-back partner) moves to the end
   *  of the workout and comes back by itself; the next exercise still to do is on screen. */
  function doLater(pid: string) {
    const next = [...later.filter((x) => x !== pid), pid]
    const order = stepsOf(withLater(inOrder, next), sets)
    const j = order.findIndex((s) => !closed(sets[s.pid]?.[s.set]))
    setLater(next)
    setStep(j < 0 ? 0 : j)
  }

  /** Jump to an exercise: its first set still to do. */
  function goTo(pid: string) {
    const i = steps.findIndex((s) => s.pid === pid && !closed(sets[pid]?.[s.set]))
    const j = i >= 0 ? i : steps.findIndex((s) => s.pid === pid)
    setRest(null)
    setAfter(null)
    setWork(null)
    setStep(j)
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
    setSets((cur) => ({ ...cur, [pid]: (cur[pid] ?? fresh).map((r, i) => closed(r) ? r : { ...r, kg: fresh[Math.min(i, fresh.length - 1)].kg }) }))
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
    setSets(nextSets)
    setRest(null)
    setAfter(null)
    setWork(null)
    setStep(Math.max(0, stepsOf(withLater([...inOrder, ...nextAdded], later), nextSets).findIndex((s) => s.pid === x.id)))
    resume()
  }

  /** The last exercise with a set done: the one the summary asks about. */
  function lastDone(): Prescription | undefined {
    return [...list].reverse().find((x) => (sets[x.id] ?? []).some((r) => r.done))
  }

  /** What is saved: per exercise, the sets done and the heaviest one's reps and weight. */
  function entriesOf(): ActualEntry[] {
    const addedIds = new Set(added.map((x) => x.id))
    return list.flatMap((x) => {
      const doneRows = (sets[x.id] ?? []).filter((r) => r.done)
      // An added exercise not done after all is simply not saved.
      if (addedIds.has(x.id) && !doneRows.length) return []
      const skipped = (sets[x.id] ?? []).filter((r) => r.skipped && !r.done).length
      const why = skipped ? skipWhy[x.id] ?? null : null
      const skips = { ...(skipped ? { skipped_sets: skipped, skip_reason: why } : {}), ...doneInstead(x),
        ...(addedIds.has(x.id) ? { added: true, exercise_id: x.exercise_id } : {}),
        ...(liked[x.id] != null ? { liked: liked[x.id] } : {}) }
      if (!doneRows.length) return skipped ? [{ prescription_id: x.id, sets: 0, ...skips }] : []
      const top = doneRows.reduce((a, b) => ((num(b.kg) ?? 0) > (num(a.kg) ?? 0) ? b : a))
      const reps = num(top.reps)
      const f = feel[x.id]
      return [{
        prescription_id: x.id,
        sets: doneRows.length,
        ...(isTimed(x) ? { reps: null, duration_seconds: reps } : { reps }),
        weight_kg: num(top.kg),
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
      store(null)
      // The toast says what today changed: the next workout's
      // weight for the first lift done today (set by the server from these sets).
      const lead = r !== 'queued' ? leadLift() : null
      const fresh = lead ? await reloadPlan() : null
      const next = lead && fresh ? nextWeight(fresh, session, lead.exercise_id) : null
      toast(r === 'queued' ? t`Saved offline, will sync`
        : next != null && lead ? t`Workout logged. Next ${lead.display_name}: ${formatNumber(next)} kg.` : t`Workout logged`)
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
    onClose()
  }

  const withOverlay = (screen: ReactNode) => <>{screen}{overlay && <div className="live-overlay">{overlay}</div>}</>

  if (overview) {
    overlay = (
      <Sheet title={focusLabel(session.focus)} onClose={() => setOverview(false)} footer={<SoundsRow />}>
        <ol className="live-overview" data-testid="live-overview">
          {list.map((x) => {
            const rs = sets[x.id] ?? []
            const nDone = rs.filter((r) => r.done).length
            const nSkipped = rs.filter((r) => r.skipped && !r.done).length
            const now_ = x.id === p.id
            const state = rs.every(closed) ? (nDone ? 'done' : 'skipped') : now_ ? 'now' : nDone || nSkipped ? 'part' : 'todo'
            const first = rs[0]
            const plan_ = isTimed(x) ? t`${rs.length} × ${first?.reps ?? '—'} s`
              : first?.kg ? t`${rs.length} × ${first.reps} · ${formatNumber(num(first.kg) ?? 0)} kg` : t`${rs.length} × ${first?.reps ?? '—'}`
            const total = rs.length
            return (
              <li key={x.id} className={state}>
                <button onClick={() => { setOverview(false); if (!now_) goTo(x.id) }} aria-current={now_ ? 'step' : undefined}>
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
      <button className="live-round" aria-label={t`Talk to your coach`} onClick={openChat} data-testid="live-chat"><Icon name="coach" /></button>
      {chatHint && <button className="live-chat-hint" onClick={openChat} data-testid="live-chat-hint">{t`Tell your coach how it's going`}</button>}
    </span>
  )

  /** The title opens the whole workout. */
  const title = (
    <button className="live-title" onClick={() => setOverview(true)} aria-label={t`Whole workout`} data-testid="live-overview-open">
      <span className="live-name">{focusLabel(session.focus)}</span>
      <span className="live-sub"><span className="live-clock">{elapsed}</span><Icon name="chevron" size={14} /></span>
    </button>
  )

  const dots = (
    <div className="live-dots" role="group" aria-label={t`Exercises`}>
      {list.map((x, i) => (
        <button key={x.id} aria-label={x.display_name} aria-current={i === exIndex ? 'step' : undefined}
          className={`${i === exIndex ? 'on' : ''}${(sets[x.id] ?? []).every(closed) ? ' done' : ''}`}
          onClick={() => goTo(x.id)} />
      ))}
    </div>
  )

  const feelAsk = (x: Prescription) => (
    <section className="live-ask" aria-label={t`How did ${x.display_name} feel?`} data-testid="live-feel">
      <h2>{t`How did ${x.display_name} feel?`}</h2>
      <div className="live-ask-row" role="radiogroup">
        {(['easy', 'right', 'hard'] as Feel[]).map((f) => (
          <button key={f} role="radio" aria-checked={feel[x.id] === f} className={feel[x.id] === f ? 'on' : ''}
            onClick={() => { setFeel((v) => ({ ...v, [x.id]: f })); if (rest) answered() }}>
            {{ easy: t`Too easy`, right: t`About right`, hard: t`Too hard` }[f]}
          </button>
        ))}
      </div>
      <LikeAsk name={x.display_name} value={liked[x.id]} testId="live-like"
        onChange={(v) => setLiked((cur) => { const out = { ...cur }; if (v == null) delete out[x.id]; else out[x.id] = v; return out })} />
    </section>
  )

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
      <div className="live-screen warm" role="dialog" aria-modal="true" aria-label={t`Warm-up`} data-testid="live-warm-up">
        <div className="live-top">
          <button className="live-round" aria-label={t`Close`} onClick={onClose}><Icon name="close" /></button>
          <span className="live-title"><span className="live-name">{t`Warm-up`}</span><span className="live-sub"><span className="live-clock">{elapsed}</span></span></span>
          <span className="live-round placeholder" />
        </div>
        <div className="live-body" key={`warm-${warm}`}>
          {fig && <button className="live-fig small" onClick={() => setHowTo(asHowTo)} aria-label={t`How to do ${ws.name}`}><Figure movement={fig} bare /></button>}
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
            </span>
          </div>
        </div>
        <div className="live-foot">
          <button className="live-cta" onClick={() => nextWarm()}>{upcoming ? t`Next` : t`Start workout`}</button>
          <button className="flow-link small center" onClick={() => nextWarm(true)}>{t`Skip warm-up`}</button>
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
    const easy = list.filter((x) => feel[x.id] === 'easy').map((x) => x.display_name)
    const hard = list.filter((x) => feel[x.id] === 'hard').map((x) => x.display_name)
    const last = lastDone()
    // How it felt: the exercise that ended the workout, and any that ended it before more
    // was added (asked here, never in a rest).
    const asks = list.filter((x) => (x.id === last?.id || endedOn.includes(x.id)) && !feel[x.id])
    return withOverlay(
      <div className="live-screen" role="dialog" aria-modal="true" aria-label={t`Workout done`} data-testid="live-summary">
        <div className="live-top">
          <button className="live-round" aria-label={t`Back`} onClick={resume}><Icon name="back" /></button>
          <span className="live-title"><span className="live-name">{focusLabel(session.focus)}</span></span>
          <span className="live-round placeholder" />
        </div>
        <div className="live-body">
          <div className="live-cheer" aria-hidden="true"><Figure movement={CHEER} bare /></div>
          <h1 className="flow-title">{t`Workout done`}</h1>
          <div className="live-stats">
            <div><b>{elapsed}</b><small>{t`time`}</small></div>
            <div><b>{doneSets}/{allSets}</b><small>{t`sets`}</small></div>
            {/* A zero here reads as a failure (always, on a first workout): only a real count shows. */}
            {bests
              ? bests.length > 0 && <div><b>{bests.length}</b><small>{plural(bests.length, { one: 'new best', other: 'new bests' })}</small></div>
              : better.length > 0 && <div><b>{better.length}</b><small>{t`heavier than last time`}</small></div>}
          </div>
          {moment && <ClimbMomentCard m={moment} />}
          {!!bests?.length && (
            <p className="live-bests" data-testid="live-bests">
              <Icon name="bolt" size={16} />
              <span>{list.filter((x) => bests.includes(x.id)).map((x) => x.display_name).join(', ')}</span>
            </p>
          )}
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
          {asks.map((x) => <div key={x.id}>{feelAsk(x)}</div>)}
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

  /** One line from the coach while resting, only when there is something true to say: the
   *  set just done beat last time (once per exercise), else, before an exercise's first set,
   *  its key cue, and before its second, where it should be felt. */
  function coachLine(justDone: Prescription | undefined, last: Step | null): string | null {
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
          <button className="live-round" aria-label={t`Close`} onClick={onClose}><Icon name="close" /></button>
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
          <button className="live-cta light" onClick={() => { setEasy(null); finish() }}>{t`Finish`}</button>
        </div>
      </div>
    )
  }

  if (rest) {
    const left = rest.until - now
    const frac = Math.max(0, Math.min(1, left / (rest.total * 1000)))
    const justDone = after ? byId.get(after.pid) : undefined
    const askFit = !!justDone && after?.set === 0 && isGuess(justDone) && !weight[justDone.id] && (sets[justDone.id] ?? []).some((r) => !closed(r))
    const askFeel = !!justDone && (sets[justDone.id] ?? []).every(closed) && (sets[justDone.id] ?? []).some((r) => r.done)
    asking.current = askFit || (askFeel && !!justDone && !feel[justDone.id])
    const nRow = rows[cur.set]
    const nextWords = lighterNow
      ? t`${formatNumber(lighterNow.kg)} kg × ${lighterNow.reps}`
      : isTimed(p)
        ? fmtWork(num(nRow.reps) ?? 0)
        : nRow.kg ? t`${formatNumber(num(nRow.kg) ?? 0)} kg × ${nRow.reps}` : t`${nRow.reps} reps`
    const lighterN = lighterDone + 1
    const R = 92
    const C = 2 * Math.PI * R
    const line = coachLine(justDone, after)
    return withOverlay(
      <div className={`live-screen rest${left <= 0 ? ' go' : ''}`} role="dialog" aria-modal="true" aria-label={t`Rest`} data-testid="live-rest">
        <div className="live-top">
          <button className="live-round" aria-label={t`Close`} onClick={onClose}><Icon name="close" /></button>
          {title}
          {chat}
          <button className="live-pill" onClick={() => finish()}>{t`Finish`}</button>
        </div>
        <div className="live-body live-rest-body">
          {askFit && justDone && (
            <section className="live-ask" aria-label={t`How was that weight?`} data-testid="live-fit">
              <h2>{t`How was that weight?`}</h2>
              <div className="live-ask-row">
                <button onClick={() => fit(justDone.id, 'light')}>{t`Too light`}</button>
                <button onClick={() => fit(justDone.id, 'right')}>{t`Right`}</button>
                <button onClick={() => fit(justDone.id, 'heavy')}>{t`Too heavy`}</button>
              </div>
            </section>
          )}
          {askFeel && justDone && feelAsk(justDone)}
          {rest.total > 1 && (
            <div className="live-timer" role="timer" aria-live="polite">
              <svg viewBox="0 0 200 200" aria-hidden="true">
                <circle cx="100" cy="100" r={R} className="track" />
                <circle cx="100" cy="100" r={R} className="bar" style={{ strokeDasharray: C, strokeDashoffset: C * (1 - frac) }} />
              </svg>
              <div className="live-timer-text">
                <span className="live-timer-label">{left > 0 ? t`Rest` : t`Go`}</span>
                <b>{fmtClock(left)}</b>
              </div>
            </div>
          )}
          {rest.total > 1 && (
            <div className="live-adjust">
              <button onClick={() => setRest({ ...rest, until: rest.until - 15000 })} aria-label={t`15 seconds less`}>−15 s</button>
              <button onClick={() => { setRest({ ...rest, until: Math.max(Date.now(), rest.until) + 15000 }) }} aria-label={t`15 seconds more`}>+15 s</button>
            </div>
          )}
          {line && (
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
              <b>{lighterNow
                ? `${p.display_name} · ${warmUpSetNo(lighterN, lighterSets.length)}`
                : t`${p.display_name} · set ${cur.set + 1} of ${rows.length}`}</b>
              <span>{nextWords}</span>
              {hint && <span className="live-next-hint" data-testid="live-next-hint">{t`Tap to see how`}</span>}
            </span>
            {figures?.[p.exercise_id]
              ? <span className="live-next-fig" aria-hidden="true"><Figure movement={figures[p.exercise_id]} bare /></span>
              : <Icon name="chevron" size={18} />}
          </button>
        </div>
        <div className="live-foot">
          <button className="live-cta light" onClick={() => leaveRest(false)}>{t`Start next set`}</button>
        </div>
      </div>
    )
  }

  const movement = figures?.[p.exercise_id]
  if (lighterNow) {
    const n = lighterDone + 1
    return (
      <div className="live-screen" role="dialog" aria-modal="true" aria-label={focusLabel(session.focus)} data-testid="live-lighter">
        <div className="live-top">
          <button className="live-round" aria-label={t`Close`} onClick={onClose}><Icon name="close" /></button>
          {title}
          <button className="live-pill" onClick={() => finish()}>{t`Finish`}</button>
        </div>
        {dots}
        <div className="live-body" key={`${p.id}-lighter-${n}`}>
          {movement && <button className="live-fig" onClick={() => setHowTo(p)} aria-label={t`How to do ${p.display_name}`}><Figure movement={movement} bare /></button>}
          <h1 className="live-name">{p.display_name}</h1>
          <p className="live-setno">{warmUpSetNo(n, lighterSets.length)}</p>
          <p className="live-lighter num" data-testid="live-lighter-load">{t`${formatNumber(lighterNow.kg)} kg × ${lighterNow.reps}`}</p>
        </div>
        <div className="live-foot">
          <button className="live-cta" onClick={doneLighter}>{t({ context: 'live set button', message: 'Done' })}</button>
          <button className="flow-link small center" onClick={() => setLighter((l) => ({ ...l, [p.id]: -1 }))}>{lighterSets.length === 1 ? t`Skip warm-up set` : t`Skip warm-up sets`}</button>
        </div>
      </div>
    )
  }
  const doneHere = rows.filter((r, k) => closed(r) && k !== cur.set)
  const openHere = rows.filter((r) => !closed(r)).length
  const whyOf = askWhy && !skipWhy[askWhy] ? byId.get(askWhy) : undefined
  const running = timed && !!work
  return withOverlay(
    <div className="live-screen" role="dialog" aria-modal="true" aria-label={focusLabel(session.focus)} data-testid="live-workout">
      <div className="live-top">
        <button className="live-round" aria-label={t`Close`} onClick={onClose}><Icon name="close" /></button>
        {title}
        {chat}
        <button className="live-pill" onClick={() => finish()}>{t`Finish`}</button>
      </div>
      {dots}
      <div className="live-body" key={`${p.id}-${cur.set}`}>
        {movement && <button className="live-fig" onClick={() => setHowTo(p)} aria-label={t`How to do ${p.display_name}`}><Figure movement={movement} bare /></button>}
        <h1 className="live-name">
          <button className="live-name-pick" onClick={() => (isAdded ? setMoreFor(p.id) : setPicking(p.id))} aria-label={t`${p.display_name}, change exercise`} data-testid="live-exercise-name">
            {p.display_name}<span className="live-name-icon" aria-hidden="true"><Icon name="down" size={20} /></span>
          </button>
        </h1>
        {p.planned_display_name && <p className="live-instead">{t`Instead of ${p.planned_display_name}`}</p>}
        <p className="live-cue">{liftCue(p)} · <button className="live-link" onClick={() => setHowTo(p)}>{t`How to`}</button>
          {!running && p.needs_station && <> · <button className="live-link" data-testid="live-taken" onClick={() => (isAdded ? setMoreFor(p.id) : setTaken(p.id))}>{t`Equipment taken?`}</button></>}</p>
        <p className="live-setno">
          {t`Set ${cur.set + 1} of ${rows.length}`}
          {partner ? ` · ${t`back to back with ${partner.display_name}`}` : ''}
          {openHere > 1 && !running && <> · <button className="live-link" onClick={() => skip(true)}>{t`Skip exercise`}</button></>}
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
              </div>
            </div>
          )
        })() : (
        <div className={`live-steppers${showKg ? '' : ' one'}`}>
          {showKg && (
            <div className="live-stepper">
              <label htmlFor="live-kg">{p.load_per && !p.one_implement ? t`kg each` : t`kg`}</label>
              <div>
                <button onClick={() => bump('kg', -weightStep(p, num(row.kg) ?? 0))} aria-label={t`Less weight`}>−</button>
                <input id="live-kg" inputMode="decimal" value={row.kg} placeholder="—" onChange={(e) => edit('kg', e.target.value)} />
                <button onClick={() => bump('kg', weightStep(p, num(row.kg) ?? 0))} aria-label={t`More weight`}>+</button>
              </div>
            </div>
          )}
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
              <label htmlFor="live-reps">{timed ? t`seconds` : t`reps`}</label>
              <div>
                <button onClick={() => bump('reps', timed ? -5 : -1)} aria-label={timed ? t`Fewer seconds` : t`Fewer reps`}>−</button>
                <input id="live-reps" inputMode="numeric" value={row.reps} placeholder="—" onChange={(e) => edit('reps', e.target.value)} />
                <button onClick={() => bump('reps', timed ? 5 : 1)} aria-label={timed ? t`More seconds` : t`More reps`}>+</button>
              </div>
            </div>
          )}
        </div>
        )}
        {doneHere.length > 0 && (
          <p className="live-done-sets" data-testid="live-done-sets">
            {rows.map((r, k) => {
              if (!closed(r) || k === cur.set) return null
              const n = k + 1
              if (!r.done) return <span key={k} className="skipped">{t`Set ${n} skipped`}</span>
              const what = timed ? fmtWork(num(r.reps) ?? 0) : r.kg ? t`${formatNumber(num(r.kg) ?? 0)} kg × ${r.reps}` : t`${r.reps} reps`
              return <span key={k}><Icon name="check" size={13} /> {t`Set ${n}: ${what}`}</span>
            })}
          </p>
        )}
      </div>
      <div className="live-foot">
        {whyOf && (
          <section className="live-why" aria-label={t`Why skip ${whyOf.display_name}?`} data-testid="live-why">
            <h2>{t`Why skip ${whyOf.display_name}?`}</h2>
            <div className="live-why-row">
              {SKIP_REASONS.map((w) => (
                <button key={w} onClick={() => { setSkipWhy((v) => ({ ...v, [whyOf.id]: w })); setAskWhy(null) }}>
                  {skipReasonLabel(w)}
                </button>
              ))}
            </div>
          </section>
        )}
        <div className="live-foot-row">
          {!running && <button className="live-skip" onClick={() => skip()}>{t`Skip set`}</button>}
          {timed && !work
            ? <button className="live-cta" onClick={() => startWork(cur, sets, true)} disabled={!(num(row.reps) ?? 0)}>{t`Start`}</button>
            : <button className="live-cta" onClick={() => {
                // A timed set stopped early counts the seconds really done; still getting ready, it's not started.
                if (!work) done()
                else if (now < work.start) setWork(null)
                else done(undefined, Math.max(1, Math.round((Date.now() - work.start) / 1000)))
              }}>{t({ context: 'live set button', message: 'Done' })}</button>}
        </div>
      </div>
    </div>
  )
}

/** The sets to start from: the planned count, each with the weight to lift (what they
 *  lifted last time, else the coach's starting weight, else a first guess) and the top of
 *  the rep range. */
function firstSets(p: Prescription, prev: number | null): SetRow[] {
  const a = lastActual(p)
  const kg = a?.weight_kg ?? prev ?? p.start_kg ?? (isTimed(p) ? null : p.guess_kg) ?? null
  const reps = isTimed(p) ? (a?.duration_seconds ?? p.work_seconds ?? null) : (a?.reps ?? p.rep_high ?? p.rep_low ?? null)
  return Array.from({ length: Math.max(1, p.sets) }, () => ({ kg: kg != null ? String(kg) : '', reps: reps != null ? String(reps) : '', done: false }))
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
