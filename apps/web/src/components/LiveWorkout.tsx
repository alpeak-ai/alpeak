import { useEffect, useMemo, useRef, useState } from 'react'
import { t } from '@lingui/core/macro'
import { parseDecimal } from '../i18n'
import { useStore } from '../store'
import type { Prescription, Session } from '../types'
import { focusLabel, isTimed, lastActual, lastLoadFor, liftCue, scheme } from '../lib/plan'
import { errMsg, patchSession, saveLog } from '../lib/sessionOps'
import { Figure } from '../figure/Figure'
import type { Movement } from '../figure/skeleton'
import { HowToSheet } from './HowToSheet'
import { Icon } from './ui/Icon'

/** One set on screen: what to lift (kg) and how many reps (seconds for timed work). */
type SetRow = { kg: string; reps: string; done: boolean }
/** How an exercise felt, asked after its last set: the reps left in the tank it stands for
 *  (stored as effort, 10 − left), which the next workouts' weights are set from. */
type Feel = 'easy' | 'right' | 'hard'
const LEFT: Record<Feel, number> = { easy: 4, right: 2, hard: 0 }
/** How a first-guess weight felt on the first set: the sets after it move up or down a step. */
type Fit = 'light' | 'right' | 'heavy'

interface Saved {
  sessionId: string
  startedAt: number
  at: number
  sets: Record<string, SetRow[]>
  feel: Record<string, Feel>
  /** How the first guess at a weight turned out, per exercise (optional: older saves). */
  weight?: Record<string, Fit>
}

const KEY = 'alpeak.liveWorkout'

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
  const s = Math.max(0, Math.round(ms / 1000))
  return `${Math.floor(s / 60)}:${String(s % 60).padStart(2, '0')}`
}

/** The workout, live, in the gym: one exercise at a time with its figure, each set ticked
 *  off with the weight and reps already filled in, a rest countdown after each set, one
 *  tap on how it felt, and a summary that saves it as the workout's log. Kept on this
 *  device while it runs, so leaving the screen (or the app) loses nothing. */
export function LiveWorkout({ session, onClose }: { session: Session; onClose: () => void }) {
  const { plan, offline, replacePlan, reloadPlan, refreshPending, toast } = useStore()
  const list = session.prescriptions
  const resumed = useMemo(() => savedWorkout(session.id), [session.id])
  const [startedAt] = useState(() => resumed?.startedAt ?? Date.now())
  const [sets, setSets] = useState<Record<string, SetRow[]>>(() => resumed?.sets ?? Object.fromEntries(list.map((p) => [p.id, firstSets(p, plan ? lastLoadFor(plan, p.display_name, session.date) : null)])))
  const [feel, setFeel] = useState<Record<string, Feel>>(() => resumed?.feel ?? {})
  const [weight, setWeight] = useState<Record<string, Fit>>(() => resumed?.weight ?? {})
  const [at, setAt] = useState(() => {
    const open = list.findIndex((p) => (resumed?.sets[p.id] ?? []).some((r) => !r.done))
    return Math.max(0, open)
  })
  const [rest, setRest] = useState<{ until: number; total: number } | null>(null)
  const [now, setNow] = useState(Date.now())
  const [summary, setSummary] = useState(false)
  const [busy, setBusy] = useState(false)
  const [howTo, setHowTo] = useState<Prescription | null>(null)
  const [figures, setFigures] = useState<Record<string, Movement> | null>(null)
  const buzzed = useRef(false)

  useEffect(() => {
    let live = true
    import('../figure/variants').then((m) => live && setFigures(m.FIGURES)).catch(() => {})
    return () => { live = false }
  }, [])
  useEffect(() => { store({ sessionId: session.id, startedAt, at: Date.now(), sets, feel, weight }) }, [session.id, startedAt, sets, feel, weight])
  useEffect(() => {
    const id = window.setInterval(() => setNow(Date.now()), 250)
    return () => window.clearInterval(id)
  }, [])
  // Rest over: a buzz where the phone can, and the bar says go.
  useEffect(() => {
    if (!rest || now < rest.until || buzzed.current) return
    buzzed.current = true
    try { navigator.vibrate?.([200, 100, 200]) } catch { /* not supported */ }
  }, [rest, now])

  if (!plan) return null
  if (howTo) return <HowToSheet exerciseId={howTo.exercise_id} name={howTo.display_name} onClose={() => setHowTo(null)} />

  const p = list[at]
  const rows = sets[p.id] ?? []
  const timed = isTimed(p)
  const doneSets = Object.values(sets).reduce((n, r) => n + r.filter((x) => x.done).length, 0)
  const allSets = Object.values(sets).reduce((n, r) => n + r.length, 0)
  const exerciseDone = rows.length > 0 && rows.every((r) => r.done)
  const movement = figures?.[p.exercise_id]
  // Nothing known about this lift yet: the weight filled in is the coach's first guess,
  // and the first set says whether the rest move up or down.
  const guess = !timed && p.guess_kg != null && p.start_kg == null && !lastActual(p)
    && lastLoadFor(plan, p.display_name, session.date) == null
  const askFit = guess && rows[0]?.done && !weight[p.id] && rows.some((r) => !r.done)

  function fit(f: Fit) {
    setWeight((w) => ({ ...w, [p.id]: f }))
    if (f === 'right') return
    const step = weightStep(p, num(rows[0].kg) ?? 0)
    setSets((s) => ({
      ...s,
      [p.id]: s[p.id].map((r) => {
        if (r.done) return r
        const kg = Math.max(0, (num(r.kg) ?? 0) + (f === 'light' ? step : -step))
        return { ...r, kg: kg ? String(kg) : '' }
      }),
    }))
  }

  const edit = (i: number, f: 'kg' | 'reps', v: string) =>
    setSets((s) => ({ ...s, [p.id]: s[p.id].map((r, k) => (k === i ? { ...r, [f]: v.replace(/[^\d.,]/g, '') } : r)) }))

  function tick(i: number) {
    const row = rows[i]
    const next = { ...sets, [p.id]: rows.map((r, k) => (k === i ? { ...r, done: !r.done } : r)) }
    // A set ticked: its numbers carry to the sets after it that are still open.
    if (!row.done) next[p.id] = next[p.id].map((r, k) => (k > i && !r.done ? { ...r, kg: row.kg, reps: row.reps } : r))
    setSets(next)
    if (row.done) return
    const partner = p.superset_group ? list[at + 1] : undefined
    const inPair = !!partner && partner.superset_group === p.superset_group
    if (inPair && (p.rest_after_seconds ?? 0) === 0) {
      // Done back to back: straight to the next exercise of the round.
      setAt(at + 1)
      return
    }
    const secs = inPair ? (p.rest_after_seconds ?? 0) : (p.rest_seconds ?? 0)
    // Back to the first exercise of the round when its sets aren't all done.
    if (p.superset_group && !inPair) {
      const first = list.findIndex((x) => x.superset_group === p.superset_group)
      if (first < at && next[list[first].id].some((r) => !r.done)) setAt(first)
    } else if (inPair) setAt(at + 1)
    const lastSet = next[p.id].every((r) => r.done)
    if (secs > 0 && !(lastSet && at === list.length - 1)) {
      buzzed.current = false
      setRest({ until: Date.now() + secs * 1000, total: secs })
    }
  }

  async function save() {
    if (!plan) return
    setBusy(true)
    const entries = list.flatMap((x) => {
      const done = (sets[x.id] ?? []).filter((r) => r.done)
      if (!done.length) return []
      const top = done.reduce((a, b) => ((num(b.kg) ?? 0) > (num(a.kg) ?? 0) ? b : a))
      const reps = num(top.reps)
      const f = feel[x.id]
      return [{
        prescription_id: x.id,
        sets: done.length,
        ...(isTimed(x) ? { reps: null, duration_seconds: reps } : { reps }),
        weight_kg: num(top.kg),
        rpe: f ? 10 - LEFT[f] : null,
      }]
    })
    try {
      const r = await saveLog(plan.id, session, entries, offline)
      replacePlan(patchSession(plan, session.id, { status: 'done' }))
      store(null)
      toast(r === 'queued' ? t`Saved offline, will sync` : t`Workout logged`)
      onClose()
      void refreshPending()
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

  const elapsed = fmtClock(now - startedAt)

  if (summary) {
    const better = list.filter((x) => {
      const prev = lastLoadFor(plan, x.display_name, session.date)
      const top = Math.max(0, ...(sets[x.id] ?? []).filter((r) => r.done).map((r) => num(r.kg) ?? 0))
      return prev != null && top > prev
    })
    const easy = list.filter((x) => feel[x.id] === 'easy').map((x) => x.display_name)
    const hard = list.filter((x) => feel[x.id] === 'hard').map((x) => x.display_name)
    return (
      <div className="live" role="dialog" aria-modal="true" aria-label={t`Workout done`} data-testid="live-summary">
        <div className="live-top">
          <button className="flow-back" aria-label={t`Back`} onClick={() => setSummary(false)}><Icon name="back" /></button>
          <span className="live-title">{focusLabel(session.focus)}</span>
          <span className="flow-back placeholder" />
        </div>
        <div className="live-body">
          <h1 className="flow-title">{t`Workout done`}</h1>
          <div className="live-stats">
            <div><b>{elapsed}</b><small>{t`time`}</small></div>
            <div><b>{doneSets}/{allSets}</b><small>{t`sets`}</small></div>
            <div><b>{better.length}</b><small>{t`heavier than last time`}</small></div>
          </div>
          {better.length > 0 && (
            <ul className="live-better">
              {better.map((x) => <li key={x.id}><Icon name="check" size={14} /> {x.display_name}</li>)}
            </ul>
          )}
          <p className="live-coach">
            <span className="live-coach-ic" aria-hidden="true"><Icon name="coach" size={15} /></span>
            <span>{coachNote(easy, hard)}</span>
          </p>
        </div>
        <div className="flow-foot">
          <button className="btn primary block" disabled={busy || doneSets === 0} onClick={() => void save()}>
            {busy ? t`Saving…` : t`Save workout`}
          </button>
          <button className="flow-link small center" disabled={busy} onClick={discard}>{t`Discard this workout`}</button>
        </div>
      </div>
    )
  }

  const restLeft = rest ? rest.until - now : 0
  return (
    <div className="live" role="dialog" aria-modal="true" aria-label={focusLabel(session.focus)} data-testid="live-workout">
      <div className="live-top">
        <button className="flow-back" aria-label={t`Close`} onClick={onClose}><Icon name="close" /></button>
        <span className="live-title">{focusLabel(session.focus)} · <span className="live-clock">{elapsed}</span></span>
        <button className="btn secondary small" onClick={() => setSummary(true)}>{t`Finish`}</button>
      </div>
      <div className="live-dots" aria-hidden="true">
        {list.map((x, i) => (
          <i key={x.id} className={`${i === at ? 'on' : ''}${(sets[x.id] ?? []).every((r) => r.done) ? ' done' : ''}`} />
        ))}
      </div>
      <div className="live-body" key={p.id}>
        {movement && <button className="live-fig" onClick={() => setHowTo(p)} aria-label={t`How to do ${p.display_name}`}><Figure movement={movement} bare /></button>}
        <p className="flow-eyebrow">
          {t`Exercise ${at + 1} of ${list.length}`}
          {p.superset_group ? ` · ${t`done back to back`}` : ''}
        </p>
        <h1 className="flow-title live-name">
          <button className="live-howto" onClick={() => setHowTo(p)}>{p.display_name}</button>
        </h1>
        <p className="flow-sub">{scheme(p)} · {liftCue(p)}</p>

        <div className="live-sets" role="list" aria-label={t`Sets`}>
          <div className="live-set head" aria-hidden="true">
            <span>{t`Set`}</span><span>{timed ? '' : p.load_per ? t`kg each` : t`kg`}</span><span>{timed ? t`sec` : t`reps`}</span><span />
          </div>
          {rows.map((r, i) => (
            <div key={i} className={`live-set${r.done ? ' done' : ''}`} role="listitem">
              <span className="live-n">{i + 1}</span>
              {timed ? <span /> : (
                <input inputMode="decimal" value={r.kg} placeholder="—" aria-label={t`Set ${i + 1} kg`}
                  onChange={(e) => edit(i, 'kg', e.target.value)} />
              )}
              <input inputMode="numeric" value={r.reps} placeholder="—"
                aria-label={timed ? t`Set ${i + 1} seconds` : t`Set ${i + 1} reps`} onChange={(e) => edit(i, 'reps', e.target.value)} />
              <button className="live-tick" aria-pressed={r.done} aria-label={t`Set ${i + 1} done`} onClick={() => tick(i)}>
                <Icon name="check" size={20} />
              </button>
            </div>
          ))}
          {askFit && (
            <div className="live-fit" role="group" aria-label={t`How was that weight?`} data-testid="live-fit">
              <span>{t`How was that weight?`}</span>
              <button onClick={() => fit('light')}>{t`Too light`}</button>
              <button onClick={() => fit('right')}>{t`Right`}</button>
              <button onClick={() => fit('heavy')}>{t`Too heavy`}</button>
            </div>
          )}
          <button className="flow-link small" onClick={() => setSets((s) => ({ ...s, [p.id]: [...rows, { ...(rows[rows.length - 1] ?? { kg: '', reps: '' }), done: false }] }))}>
            {t`Add a set`}
          </button>
        </div>

        {exerciseDone && (
          <section className="live-feel" aria-label={t`How did that feel?`}>
            <h2 className="flow-label">{t`How did that feel?`}</h2>
            <div className="flow-seg" role="radiogroup" aria-label={t`How did that feel?`}>
              {(['easy', 'right', 'hard'] as Feel[]).map((f) => (
                <button key={f} role="radio" aria-checked={feel[p.id] === f} className={feel[p.id] === f ? 'on' : ''}
                  onClick={() => setFeel((x) => ({ ...x, [p.id]: f }))}>
                  {{ easy: t`Too easy`, right: t`About right`, hard: t`Too hard` }[f]}
                </button>
              ))}
            </div>
          </section>
        )}
      </div>

      <div className="flow-foot live-foot">
        {rest && restLeft > -5000 ? (
          <div className={`live-rest${restLeft <= 0 ? ' go' : ''}`} role="timer" aria-live="polite" data-testid="live-rest">
            <div className="live-rest-bar" style={{ width: `${Math.max(0, Math.min(100, (restLeft / (rest.total * 1000)) * 100))}%` }} />
            <span className="live-rest-text">{restLeft > 0 ? t`Rest ${fmtClock(restLeft)}` : t`Go`}</span>
            <button onClick={() => setRest({ ...rest, until: rest.until - 15000 })} aria-label={t`15 seconds less`}>−15</button>
            <button onClick={() => setRest({ ...rest, until: rest.until + 15000 })} aria-label={t`15 seconds more`}>+15</button>
            <button onClick={() => setRest(null)}>{t`Skip`}</button>
          </div>
        ) : (
          <div className="live-nav">
            <button className="btn secondary" disabled={at === 0} onClick={() => setAt(at - 1)}>{t`Previous`}</button>
            {at < list.length - 1
              ? <button className={`btn ${exerciseDone ? 'primary' : 'secondary'}`} onClick={() => setAt(at + 1)}>{t`Next exercise`}</button>
              : <button className={`btn ${exerciseDone ? 'primary' : 'secondary'}`} onClick={() => setSummary(true)}>{t`Finish`}</button>}
          </div>
        )}
      </div>
    </div>
  )
}

/** The sets to start from: the planned count, each with the weight to lift (what they
 *  lifted last time, else the coach's starting weight) and the top of the rep range. */
function firstSets(p: Prescription, prev: number | null): SetRow[] {
  const a = lastActual(p)
  const kg = a?.weight_kg ?? prev ?? p.start_kg ?? (isTimed(p) ? null : p.guess_kg) ?? null
  const reps = isTimed(p) ? (a?.duration_seconds ?? p.work_seconds ?? null) : (a?.reps ?? p.rep_high ?? p.rep_low ?? null)
  return Array.from({ length: Math.max(1, p.sets) }, () => ({ kg: kg != null ? String(kg) : '', reps: reps != null ? String(reps) : '', done: false }))
}

/** One step up or down from a first guess: the next dumbbell or kettlebell, or a small
 *  plate change on a bar, machine or cable. */
function weightStep(p: Prescription, kg: number): number {
  if (p.load_per === 'kettlebell') return 4
  if (p.load_per === 'dumbbell') return 2
  return kg >= 20 ? 5 : 2.5
}

/** The coach's one line at the end: what it heard, in plain words. How it felt is saved
 *  with the log as reps left in the tank, which the next workouts' weights are set from. */
function coachNote(easy: string[], hard: string[]): string {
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
  return t`Good work. Your next workouts build on today.`
}

