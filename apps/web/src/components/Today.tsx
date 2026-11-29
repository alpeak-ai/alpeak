import { useEffect, useMemo, useState } from 'react'
import type { KeyboardEvent } from 'react'
import { confirmProfileTrait, getForecast, rejectProfileTrait, saveReadiness } from '../api'
import { syncQueue } from '../offlineQueue'
import { useStore } from '../store'
import type { ForecastReport, Plan, PlannedEvent, Session } from '../types'
import {
  adherence, allSessions, addDays, currentWeek, focusLabel, fmtDay, isOpen, isoDay,
  actualScheme, lastActual, lastLoadFor, nextSession, relDay, scheme, todaySession, weekStart,
} from '../lib/plan'
import { numericValue, traitLabel, traitValue } from '../lib/traits'
import { errMsg } from '../lib/sessionOps'
import { syncFailureReason } from '../lib/integrations'
import { LogSheet, SessionMenu, WorkoutSheet, needsWeight } from './SessionSheets'
import { KnownWeightsSheet } from './KnownWeights'
import { Icon } from './ui/Icon'
import { Sheet } from './ui/Sheet'
import { eventMeta } from './EventCards'
import { LIFT_LABEL } from './Forecast'

/** No plan yet: start the questions, or (some answered) "Finish setting up: N of 7
 *  answered" with Continue, which opens the coach on the current question. */
function SetupCard({ onOpen }: { onOpen: () => void }) {
  const { onboarding } = useStore()
  const answered = onboarding?.answered ?? 0
  const total = onboarding?.total ?? 7
  if (answered > 0 && (onboarding?.question || onboarding?.recap)) {
    const left = onboarding.recap && !onboarding.question
    return (
      <section className="card hero" data-testid="resume-card">
        <p className="hero-label">No plan yet</p>
        <h2 className="hero-title">Finish setting up</h2>
        <p className="muted">{left ? 'All answered. Check it and build your plan.' : `${answered} of ${total} answered`}</p>
        <div className="resume-progress" aria-hidden="true"><span style={{ width: `${Math.round((Math.min(answered, total) / total) * 100)}%` }} /></div>
        <button className="btn primary block" onClick={onOpen}>Continue</button>
      </section>
    )
  }
  return (
    <section className="card hero">
      <p className="hero-label">No plan yet</p>
      <h2 className="hero-title">Let's set up your training</h2>
      <p className="muted">A few quick questions, mostly taps. About two minutes.</p>
      <button className="btn primary block" onClick={onOpen}>Start with the coach</button>
    </section>
  )
}

export function Today() {
  const { plan, planLoaded, profile, setTab, setCoachDraft } = useStore()
  const today = isoDay()
  const [logFor, setLogFor] = useState<Session | null>(null)
  const [menuFor, setMenuFor] = useState<Session | null>(null)
  const [detailFor, setDetailFor] = useState<Session | null>(null)
  const [dayFor, setDayFor] = useState<string | null>(null)
  const [ask, setAsk] = useState('')

  const traits = profile?.traits ?? []
  const byKey = useMemo(() => new Map(traits.filter((t) => t.status !== 'rejected').map((t) => [t.key, t])), [traits])

  const goCoach = (text?: string) => {
    if (text) setCoachDraft(text)
    setTab('coach')
  }

  const dateLine = new Date().toLocaleDateString(undefined, { weekday: 'long', day: 'numeric', month: 'long' })

  if (!plan) {
    return (
      <div className="screen">
        <header className="screen-head">
          <p className="eyebrow">{dateLine}</p>
          <h1>Today</h1>
        </header>
        {!planLoaded ? (
          <div className="card skeleton" style={{ height: 180 }} />
        ) : (
          <SetupCard onOpen={() => goCoach()} />
        )}
        <NeedsYou />
      </div>
    )
  }

  const sessions = allSessions(plan)
  const cw = currentWeek(plan, today)
  const ts = todaySession(plan, today)
  const next = nextSession(plan, today)
  const last = [...sessions].reverse().find((s) => s.status === 'done' && s.id !== ts?.id) ?? null
  const adh = adherence(plan, today)

  const hrv = numericValue(byKey.get('hrv_baseline_ms'))
  const rhr = numericValue(byKey.get('rhr_baseline_bpm'))

  // A tapped day: its one workout opens directly; otherwise the day sheet lists what's
  // on it, or offers to plan (or log) one with the coach.
  const openDay = (d: string) => {
    const on = sessions.filter((s) => s.date === d)
    if (on.length === 1 && !(plan.events ?? []).some((e) => e.date === d)) setDetailFor(on[0])
    else setDayFor(d)
  }

  // Nothing logged or skipped yet: the plan is new and its first workout leads the screen.
  const started = sessions.some((s) => s.status === 'done' || s.status === 'skipped')
  const upNext = (
    <UpNext
      today={ts}
      next={next}
      first={!started}
      onLog={(s) => setLogFor(s)}
      onMenu={(s) => setMenuFor(s)}
      onOpen={(s) => setDetailFor(s)}
    />
  )

  return (
    <div className="screen">
      <header className="screen-head">
        <p className="eyebrow">{dateLine}</p>
        <h1>Today</h1>
        {cw?.week.is_deload && <p className="sub">Lighter week: easier loads, fresher by next week.</p>}
      </header>

      {/* A new plan: the first workout comes first ("Your first workout: today"). */}
      {!started && upNext}

      <WeekCard sessions={sessions} today={today} onDay={openDay} />

      {started && upNext}

      <Readiness />

      <LiftsCard planId={plan.id} version={plan.version} week={cw && !cw.extra ? cw.week.index : null} onOpen={() => setTab('plan')} />

      {cw && <VolumeCard weekIndex={cw.week.index} upcoming={cw.week.sessions.length > 0 && weekStart(cw.week.sessions.map((s) => s.date).sort()[0]) > weekStart(today)} />}

      {last && <LastWorkout session={last} today={today} onOpen={() => setDetailFor(last)} />}

      <NeedsYou />

      <div className="stats">
        <Stat label="Consistency" value={adh.pct != null ? `${adh.pct}%` : '—'} hint={adh.due ? `${adh.done} of ${adh.due} done` : 'Nothing due yet'} />
        <Stat label="HRV" value={hrv != null ? `${Math.round(hrv)}` : '—'} unit={hrv != null ? 'ms' : ''} hint="7-day baseline" />
        <Stat label="Resting HR" value={rhr != null ? `${Math.round(rhr)}` : '—'} unit={rhr != null ? 'bpm' : ''} hint="7-day baseline" />
      </div>

      <form
        className="ask"
        onSubmit={(e) => {
          e.preventDefault()
          goCoach(ask.trim() || undefined)
          setAsk('')
        }}
      >
        <input value={ask} onChange={(e) => setAsk(e.target.value)} placeholder="Ask your coach" aria-label="Ask your coach" />
        <button className="icon-btn accent" type="submit" aria-label="Open coach"><Icon name="send" /></button>
      </form>

      {dayFor && (
        <DaySheet
          day={dayFor}
          today={today}
          sessions={sessions.filter((s) => s.date === dayFor)}
          events={(plan.events ?? []).filter((e) => e.date === dayFor)}
          onClose={() => setDayFor(null)}
          onOpen={(s) => { setDayFor(null); setDetailFor(s) }}
          onAsk={(text) => { setDayFor(null); goCoach(text) }}
        />
      )}
      {logFor && <LogSheet session={logFor} onClose={() => setLogFor(null)} />}
      {menuFor && (
        <SessionMenu
          session={menuFor}
          onClose={() => setMenuFor(null)}
          onLog={() => { const s = menuFor; setMenuFor(null); setLogFor(s) }}
          onDetails={() => { const s = menuFor; setMenuFor(null); setDetailFor(s) }}
        />
      )}
      {detailFor && (
        <WorkoutSheet session={detailFor} onClose={() => setDetailFor(null)} onLog={() => { const s = detailFor; setDetailFor(null); setLogFor(s) }} />
      )}
    </div>
  )
}

const sumSets = (s: Session) => s.prescriptions.reduce((n, p) => n + p.sets, 0)

function sessionMeta(s: Session): string {
  const parts = [`${s.prescriptions.length} exercises`]
  if (s.estimated_minutes) parts.push(`~${s.estimated_minutes} min`)
  else parts.push(`${sumSets(s)} sets`)
  return parts.join(' · ')
}

/** The next workout in one compact card: today's (to log), else the next one coming up.
 *  The exercise list is one tap away in the workout sheet. */
function UpNext({ today, next, first = false, onLog, onMenu, onOpen }: {
  today: Session | null; next: Session | null
  /** The plan's first workout: "Your first workout: today / Wednesday". */
  first?: boolean
  onLog: (s: Session) => void; onMenu: (s: Session) => void; onOpen: (s: Session) => void
}) {
  const { offline } = useStore()
  const [weights, setWeights] = useState(false)
  const s = today && today.status !== 'skipped' ? today : next
  if (!s) {
    return (
      <section className="card upnext rest">
        <p className="hero-label">Up next</p>
        <h2 className="upnext-title">Nothing scheduled</h2>
        <p className="muted">Ask your coach for your next plan.</p>
      </section>
    )
  }
  const isToday = s === today
  const done = s.status === 'done'
  const label = first && !done
    ? `Your first workout: ${isToday ? 'today' : fmtDay(s.date, { weekday: 'long' })}`
    : isToday ? (done ? 'Done today' : 'Today') : `Next · ${relDay(s.date)}`
  return (
    <section className={`card upnext${isToday && !done ? ' live' : ''}${done ? ' done' : ''}`}>
      <div className="upnext-row">
        <button className="upnext-main" onClick={() => onOpen(s)} aria-label={`${focusLabel(s.focus)} details`}>
          <p className="hero-label">{label}{s.status === 'synced' && <span className="pill">On watch</span>}</p>
          <h2 className="upnext-title">{focusLabel(s.focus)}</h2>
          <p className="muted">
            {done ? s.prescriptions.filter((p) => p.actuals.length).length + ' exercises logged' : sessionMeta(s)}
            {offline && isToday && !done ? ' · offline, logs will sync' : ''}
          </p>
          {s.load_note && !done && <p className="muted small-note">{s.load_note}</p>}
        </button>
        <button className="icon-btn" onClick={() => onMenu(s)} aria-label="Workout actions"><Icon name="more" /></button>
      </div>
      {first && !done && !offline && s.prescriptions.some(needsWeight) && (
        <button className="why-link" onClick={() => setWeights(true)}>Set starting weights</button>
      )}
      {weights && <KnownWeightsSheet onClose={() => setWeights(false)} />}
      <div className="row-end upnext-actions">
        <button className="btn secondary" onClick={() => onOpen(s)}>Details</button>
        {isToday && (
          <button className={`btn ${done ? 'secondary' : 'primary'}`} onClick={() => onLog(s)}>{done ? 'Edit log' : 'Log workout'}</button>
        )}
      </div>
    </section>
  )
}

/** The most recent finished workout: what was done, at a glance. */
function LastWorkout({ session, today, onOpen }: { session: Session; today: string; onOpen: () => void }) {
  const logged = session.prescriptions.filter((p) => p.actuals.length > 0)
  const sets = logged.reduce((n, p) => n + p.actuals.reduce((m, a) => m + (a.sets ?? 1), 0), 0)
  // The heaviest logged set, as the headline of the session.
  let top: { name: string; text: string; kg: number } | null = null
  for (const p of logged) {
    for (const a of p.actuals) {
      if (a.weight_kg != null && (!top || a.weight_kg > top.kg)) top = { name: p.display_name, text: actualScheme(a), kg: a.weight_kg }
    }
  }
  return (
    <section className="card tappable-card" role="button" tabIndex={0} onClick={onOpen}
      onKeyDown={(e) => { if (e.key === 'Enter' || e.key === ' ') { e.preventDefault(); onOpen() } }}>
      <div className="card-head">
        <h3>Last workout</h3>
        <span className="muted">{relDay(session.date, today)}</span>
      </div>
      <div className="last-row">
        <span className="last-title">{focusLabel(session.focus)}</span>
        <span className="muted num">{logged.length ? `${sets} sets` : 'Done'}</span>
      </div>
      {top && <p className="muted last-top">Heaviest: {top.name}, {top.text}</p>}
    </section>
  )
}

/** Main exercises: where each should be this week, and whether you're on track. */
function LiftsCard({ planId, version, week, onOpen }: { planId: string; version: number; week: number | null; onOpen: () => void }) {
  const [report, setReport] = useState<ForecastReport | null>(null)
  useEffect(() => {
    let live = true
    getForecast(planId).then((r) => { if (live) setReport(r) }).catch(() => { if (live) setReport(null) })
    return () => { live = false }
  }, [planId, version])
  if (!report || report.forecasts.length === 0) return null
  const status = new Map(report.status.map((s) => [s.exercise_id, s]))
  return (
    <section className="card tappable-card" role="button" tabIndex={0} onClick={onOpen}
      onKeyDown={(e) => { if (e.key === 'Enter' || e.key === ' ') { e.preventDefault(); onOpen() } }}>
      <div className="card-head">
        <h3>Main exercises</h3>
        <Icon name="chevron" />
      </div>
      <div className="lifts">
        {report.forecasts.slice(0, 4).map((f) => {
          const st = status.get(f.exercise_id)
          const w = f.weeks.find((x) => x.index === week) ?? f.weeks[0]
          const tone = st?.status === 'ahead' ? 'accent' : st?.status === 'below' ? 'warn' : st?.status === 'inside' ? 'ok' : ''
          return (
            <div className="lift-row" key={f.exercise_id}>
              <span className="lift-name">{f.display_name}</span>
              <span className="lift-target num muted">{w && !w.deload ? `${w.weight_mid} kg × ${f.reps}` : 'Lighter week'}</span>
              {st && <span className={`pill ${tone}`}>{LIFT_LABEL[st.status]}</span>}
            </div>
          )
        })}
      </div>
    </section>
  )
}

/** One day from the week strip: its workouts and events, or a way to add one. */
function DaySheet({ day, today, sessions, events, onClose, onOpen, onAsk }: {
  day: string; today: string; sessions: Session[]; events: PlannedEvent[]
  onClose: () => void; onOpen: (s: Session) => void; onAsk: (text: string) => void
}) {
  const long = fmtDay(day, { weekday: 'long', day: 'numeric', month: 'long' })
  const past = day < today
  const when = day === today ? 'today' : `on ${long}`
  return (
    <Sheet title={relDay(day, today) === fmtDay(day) ? long : `${relDay(day, today)} · ${fmtDay(day, { day: 'numeric', month: 'short' })}`} onClose={onClose}>
      {sessions.length === 0 && events.length === 0 && (
        <p className="muted">{past ? 'No workout logged.' : 'Rest day.'}</p>
      )}
      {(sessions.length > 0 || events.length > 0) && (
        <div className="action-list">
          {sessions.map((s) => (
            <button key={s.id} className="action-row day-row" onClick={() => onOpen(s)}>
              <span className="grow">
                <span className="need-title">{focusLabel(s.focus)}</span>
                <span className="need-sub">{s.status === 'done' ? 'Done' : s.status === 'skipped' ? 'Skipped' : sessionMeta(s)}</span>
              </span>
              <Icon name="chevron" />
            </button>
          ))}
          {events.map((e) => (
            <div key={e.id} className="action-row day-row static">
              <span className="grow">
                <span className="need-title">{e.activity}</span>
                <span className="need-sub">{eventMeta(e)}</span>
              </span>
            </div>
          ))}
        </div>
      )}
      <div className="day-actions">
        {past ? (
          <button className="btn secondary block" onClick={() => onAsk(`I trained ${when} but it isn't logged. Can you help me log it?`)}>
            Log a workout I did
          </button>
        ) : (
          <button className="btn secondary block" onClick={() => onAsk(`Can you add a workout ${when}?`)}>
            {sessions.length ? 'Add another workout with the coach' : 'Plan a workout with the coach'}
          </button>
        )}
      </div>
    </Sheet>
  )
}

/** Tapping the list (when `onOpen` is given) drills into the workout details. */
/** New to the athlete this block and not vetoed (novelty budget). */
function isNew(plan: Plan | null, exerciseId: string): boolean {
  return !!plan?.blocks.some((b) => (b.novelty ?? []).some((e) => e.exercise_id === exerciseId && e.status !== 'vetoed'))
}

export function ExerciseList({ session, onOpen }: { session: Session; onOpen?: () => void }) {
  const { plan } = useStore()
  const open = onOpen
    ? {
        role: 'button', tabIndex: 0, 'aria-label': 'Workout details', onClick: onOpen,
        onKeyDown: (e: KeyboardEvent) => { if (e.key === 'Enter' || e.key === ' ') { e.preventDefault(); onOpen() } },
      }
    : {}
  return (
    <ul className={`ex-list${onOpen ? ' tappable' : ''}`} {...open}>
      {session.prescriptions.map((p) => {
        const a = lastActual(p)
        const prev = plan && !a ? lastLoadFor(plan, p.display_name, session.date) : null
        return (
          <li key={p.id}>
            <span className="ex-name">
              {p.superset_group && <span className="ss">{p.superset_group}</span>}
              {p.display_name}
              {isNew(plan, p.exercise_id) && <span className="pill new">New</span>}
            </span>
            <span className="ex-scheme num">
              {a ? (
                <span className="ok">{actualScheme(a)}</span>
              ) : (
                <>
                  {scheme(p)}
                  {prev != null && <span className="dim"> · {prev} kg</span>}
                </>
              )}
            </span>
          </li>
        )
      })}
    </ul>
  )
}

/** This week's hard sets per muscle: performed vs planned (from the plan report). */
function VolumeCard({ weekIndex, upcoming = false }: { weekIndex: number; upcoming?: boolean }) {
  const { report } = useStore()
  const [all, setAll] = useState(false)
  if (!report) return <div className="card skeleton" style={{ height: 200 }} />
  const planned = report.by_week[String(weekIndex)] ?? {}
  const done = report.completed_by_week?.[String(weekIndex)] ?? {}
  const rows = Object.entries(planned)
    .filter(([, n]) => n > 0)
    .map(([m, n]) => ({ muscle: m, planned: n, done: done[m] ?? 0 }))
    .sort((a, b) => b.planned - a.planned || a.muscle.localeCompare(b.muscle))
  if (rows.length === 0) return null
  const totP = rows.reduce((n, r) => n + r.planned, 0)
  const totD = rows.reduce((n, r) => n + r.done, 0)
  const scale = Math.max(...rows.map((r) => Math.max(r.planned, r.done)))
  return (
    <section className="card">
      <div className="card-head">
        <h3>{upcoming ? 'Sets next week' : 'Sets this week'}</h3>
        <span className="muted num">{totD} / {totP} sets</span>
      </div>
      <div className="vol">
        {(all ? rows : rows.slice(0, 5)).map((r) => (
          <div className="vol-row" key={r.muscle}>
            <span className="vol-name">{r.muscle.charAt(0).toUpperCase() + r.muscle.slice(1)}</span>
            <span className="vol-track">
              <span className="vol-plan" style={{ width: `${(r.planned / scale) * 100}%` }} />
              <span className="vol-done" style={{ width: `${(Math.min(r.done, r.planned) / scale) * 100}%` }} />
            </span>
            <span className="vol-num num">{r.done}<span className="dim">/{r.planned}</span></span>
          </div>
        ))}
      </div>
      {rows.length > 5 && (
        <button className="link vol-more" onClick={() => setAll((x) => !x)}>{all ? 'Show less' : `All ${rows.length} muscles`}</button>
      )}
    </section>
  )
}

function Stat({ label, value, unit, hint }: { label: string; value: string; unit?: string; hint?: string }) {
  return (
    <div className="stat">
      <span className="stat-label">{label}</span>
      <span className="stat-value num">{value}{unit && <small> {unit}</small>}</span>
      {hint && <span className="stat-hint">{hint}</span>}
    </div>
  )
}

/** This week, Monday to Sunday. Every day is tappable: it opens that day's workout, or
 *  offers to plan one (or log one already done) with the coach. */
/** The week to show: this one, or the next when this one has nothing done and nothing
 *  left to do (a plan built on a Sunday that starts Monday) and the next has workouts. */
function shownWeek(sessions: Session[], today: string): { start: string; next: boolean } {
  const start = weekStart(today)
  const end = addDays(start, 6)
  const thisWeek = sessions.filter((s) => s.date >= start && s.date <= end)
  const left = thisWeek.some((s) => s.status === 'done' || (s.date >= today && isOpen(s)))
  if (left) return { start, next: false }
  const nextStart = addDays(start, 7)
  const nextEnd = addDays(nextStart, 6)
  const upcoming = sessions.some((s) => s.date >= nextStart && s.date <= nextEnd && s.status !== 'skipped')
  return upcoming ? { start: nextStart, next: true } : { start, next: false }
}

function WeekCard({ sessions, today, onDay }: { sessions: Session[]; today: string; onDay: (d: string) => void }) {
  const { start, next } = shownWeek(sessions, today)
  const days = Array.from({ length: 7 }, (_, i) => addDays(start, i))
  const week = sessions.filter((s) => s.date >= start && s.date <= days[6])
  const done = week.filter((s) => s.status === 'done').length
  const planned = week.filter((s) => s.status !== 'skipped').length
  return (
    <section className="card" aria-label={next ? 'Next week' : 'This week'}>
      <div className="card-head">
        <h3>{next ? 'Next week' : 'This week'}</h3>
        <span className="muted num">
          {next ? `${planned} workout${planned === 1 ? '' : 's'}` : planned ? `${done} of ${planned} done` : 'No workouts planned'}
        </span>
      </div>
      {planned > 0 && !next && (
        <div className="week-progress" aria-hidden="true"><span style={{ width: `${(done / planned) * 100}%` }} /></div>
      )}
      <div className="week-strip">
        {days.map((d) => {
          const on = week.filter((s) => s.date === d)
          const s = on.find((x) => x.status === 'done') ?? on.find((x) => isOpen(x)) ?? on[0]
          const state = !s ? 'rest' : s.status === 'done' ? 'done' : s.status === 'skipped' ? 'skipped' : d < today && isOpen(s) ? 'missed' : 'planned'
          const what = s ? `${focusLabel(s.focus)}, ${state === 'planned' ? 'planned' : state}` : 'rest day'
          return (
            <button
              key={d}
              className={`day ${state}${d === today ? ' today' : ''}`}
              onClick={() => onDay(d)}
              aria-label={`${fmtDay(d, { weekday: 'long', day: 'numeric', month: 'long' })}: ${what}`}
            >
              <span className="dow">{fmtDay(d, { weekday: 'narrow' })}</span>
              <span className="dot">{state === 'done' ? <Icon name="check" size={14} /> : fmtDay(d, { day: 'numeric' })}</span>
            </button>
          )
        })}
      </div>
    </section>
  )
}

const SCALES = [
  { key: 'sleep', label: 'Sleep', lo: 'Poor', hi: 'Great' },
  { key: 'energy', label: 'Energy', lo: 'Low', hi: 'High' },
  { key: 'soreness', label: 'Soreness', lo: 'None', hi: 'Very' },
  { key: 'stress', label: 'Stress', lo: 'Low', hi: 'High' },
] as const

function Readiness() {
  const { readiness, setReadiness, offline, toast } = useStore()
  const [editing, setEditing] = useState(false)
  const [vals, setVals] = useState<Record<string, number | null>>({})
  const [busy, setBusy] = useState(false)
  const [open, setOpen] = useState(false)
  const logged = readiness && !editing

  if (logged) {
    const r = readiness as Record<string, number | null>
    return (
      <section className="card compact">
        <div className="readiness-done">
          <span className="ok-dot"><Icon name="check" size={14} /></span>
          <span className="grow">
            {SCALES.filter((s) => r[s.key] != null).map((s) => `${s.label} ${r[s.key]}`).join(' · ') || 'Readiness logged'}
          </span>
          {!offline && <button className="link" onClick={() => { setVals({ ...r }); setEditing(true) }}>Edit</button>}
        </div>
      </section>
    )
  }
  if (offline) return null
  if (!editing && !open) {
    return (
      <section className="card compact">
        <div className="readiness-done">
          <span className="grow">How do you feel today?</span>
          <button className="btn small" onClick={() => setOpen(true)}>Check in</button>
        </div>
      </section>
    )
  }

  async function save() {
    setBusy(true)
    try {
      const payload = { day: isoDay(), sleep: vals.sleep ?? null, energy: vals.energy ?? null, soreness: vals.soreness ?? null, stress: vals.stress ?? null }
      const saved = await saveReadiness(payload)
      setReadiness(saved ?? payload)
      setEditing(false)
      setOpen(false)
      toast('Check-in saved')
    } catch (e) {
      toast(errMsg(e), 'error')
    } finally {
      setBusy(false)
    }
  }

  const any = SCALES.some((s) => vals[s.key] != null)
  return (
    <section className="card">
      <div className="card-head"><h3>How do you feel?</h3></div>
      <div className="scales">
        {SCALES.map((s) => (
          <div className="scale" key={s.key}>
            <span className="scale-label">{s.label}</span>
            <div className="chips" role="radiogroup" aria-label={s.label}>
              {[1, 2, 3, 4, 5].map((n) => (
                <button
                  key={n}
                  role="radio"
                  aria-checked={vals[s.key] === n}
                  className={`chip${vals[s.key] === n ? ' on' : ''}`}
                  onClick={() => setVals((v) => ({ ...v, [s.key]: v[s.key] === n ? null : n }))}
                  title={n === 1 ? s.lo : n === 5 ? s.hi : undefined}
                >
                  {n}
                </button>
              ))}
            </div>
          </div>
        ))}
      </div>
      <div className="row-end">
        <button className="btn ghost" onClick={() => { setEditing(false); setOpen(false) }}>Cancel</button>
        <button className="btn primary" disabled={!any || busy} onClick={() => void save()}>{busy ? 'Saving…' : 'Save'}</button>
      </div>
    </section>
  )
}

/** Only what needs the athlete's attention; renders nothing when all clear. */
function NeedsYou() {
  const { profile, pendingLogs, integrations, chatStatus, offline, reloadProfile, reloadPlan, refreshPending, toast, setTab, openSettings } = useStore()
  const [busy, setBusy] = useState<string | null>(null)
  const toConfirm = new Set(profile?.to_confirm ?? [])
  const pendingTraits = (profile?.traits ?? []).filter((t) => toConfirm.has(t.key))
  const candidates = pendingTraits.slice(0, 3)
  const more = pendingTraits.length - candidates.length
  const failedSyncs = (integrations?.providers ?? []).filter((p) => p.state === 'needs_attention')
  const budget = chatStatus?.budget
  const budgetNear = budget && budget.monthly_budget_usd > 0 && budget.spent_usd / budget.monthly_budget_usd >= 0.8

  const items: JSX.Element[] = []

  if (pendingLogs > 0) {
    items.push(
      <div className="need" key="pending">
        <Icon name="sync" />
        <span className="grow">{pendingLogs} log{pendingLogs > 1 ? 's' : ''} waiting to sync</span>
        {!offline && (
          <button className="btn small" disabled={busy === 'sync'} onClick={async () => {
            setBusy('sync')
            const r = await syncQueue().catch(() => null)
            setBusy(null)
            if (r) toast(r.failed ? `Synced ${r.synced}, ${r.failed} failed` : `Synced ${r.synced}`, r.failed ? 'error' : 'ok')
            void refreshPending()
            void reloadPlan()
          }}>Sync</button>
        )}
      </div>,
    )
  }
  for (const t of candidates) {
    items.push(
      <div className="need" key={t.key}>
        <Icon name="you" />
        <span className="grow">
          <span className="need-title">{traitLabel(t.key)}: {traitValue(t)}</span>
          <span className="need-sub">Is this right?</span>
        </span>
        <button className="btn small ghost" disabled={!!busy || offline} aria-label={`Reject ${traitLabel(t.key)}`} onClick={async () => {
          setBusy(t.key)
          try { await rejectProfileTrait(t.key, 'rejected from Today'); toast('Removed') } catch (e) { toast(errMsg(e), 'error') }
          setBusy(null); void reloadProfile()
        }}>No</button>
        <button className="btn small" disabled={!!busy || offline} aria-label={`Confirm ${traitLabel(t.key)}`} onClick={async () => {
          setBusy(t.key)
          try { await confirmProfileTrait(t.key); toast('Confirmed') } catch (e) { toast(errMsg(e), 'error') }
          setBusy(null); void reloadProfile()
        }}>Yes</button>
      </div>,
    )
  }
  if (more > 0) {
    items.push(
      <button className="need link-row" key="more" onClick={() => setTab('profile')}>
        <span className="grow">{more} more to review</span><Icon name="chevron" />
      </button>,
    )
  }
  for (const p of failedSyncs) {
    items.push(
      <button className="need link-row" key={`sync-${p.id}`} onClick={openSettings}>
        <Icon name="watch" />
        <span className="grow"><span className="need-title">Sync failed</span><span className="need-sub">{p.name}: {syncFailureReason(p.last_sync_detail)}</span></span>
        <Icon name="chevron" />
      </button>,
    )
  }
  const allow = chatStatus?.allowance
  if (allow && allow.tier !== 'owner' && (allow.state === 'low' || allow.state === 'reached')) {
    // A member's allowance: plain words, never dollars.
    items.push(
      <button className="need link-row" key="allowance" onClick={openSettings}>
        <Icon name="alert" />
        <span className="grow">{allow.message}</span>
        <Icon name="chevron" />
      </button>,
    )
  } else if (budgetNear && budget) {
    items.push(
      <div className="need" key="budget">
        <Icon name="alert" />
        <span className="grow">Coach budget {budget.reached ? 'reached' : 'at ' + Math.round((budget.spent_usd / budget.monthly_budget_usd) * 100) + '%'} (${budget.spent_usd.toFixed(2)} / ${budget.monthly_budget_usd.toFixed(0)})</span>
      </div>,
    )
  }

  if (items.length === 0) return null
  return (
    <section className="card">
      <div className="card-head"><h3>Needs you</h3></div>
      <div className="needs">{items}</div>
    </section>
  )
}
