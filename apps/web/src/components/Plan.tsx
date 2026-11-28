import { useState } from 'react'
import { adaptApply, adaptPreview, addEvent, deleteEvent, eventOptions, PlanConflictError, slidePlan } from '../api'
import { useStore } from '../store'
import type { AdaptPreview, PlannedEvent, Session } from '../types'
import { addDays, allSessions, allWeeks, currentWeek, focusLabel, fmtDay, isOpen, isoDay, planWeeks, weekLabel, weekMonday, weekStart } from '../lib/plan'
import { EventRow, EventSheet, OptionsCard, eventWhen, withOption } from './EventCards'
import { errMsg } from '../lib/sessionOps'
import { ForecastCard } from './Forecast'
import { ExerciseList } from './Today'
import { LogSheet, SessionMenu, WorkoutSheet } from './SessionSheets'
import { ActionSheet, Sheet } from './ui/Sheet'
import { Icon } from './ui/Icon'
import { WhySheet } from './WhySheet'
import { NoveltyCard } from './NoveltyCard'

export function Plan() {
  const { plan, planLoaded, offline, replacePlan, toast, setTab, syncJob, startSync, integrations } = useStore()
  const syncing = syncJob?.state === 'running'
  const today = isoDay()
  const cw = plan ? currentWeek(plan, today) : null
  const [open, setOpen] = useState<Set<number>>(() => new Set(cw ? [cw.ordinal] : [1]))
  const [expanded, setExpanded] = useState<string | null>(null)
  const [logFor, setLogFor] = useState<Session | null>(null)
  const [menuFor, setMenuFor] = useState<Session | null>(null)
  const [detailFor, setDetailFor] = useState<Session | null>(null)
  const [planMenu, setPlanMenu] = useState(false)
  const [shift, setShift] = useState(false)
  const [busy, setBusy] = useState<string | null>(null)
  const [adapt, setAdapt] = useState<AdaptPreview | null>(null)
  const [eventSheet, setEventSheet] = useState(false)
  const [eventCard, setEventCard] = useState<{ preview: AdaptPreview; picked: number; conflict?: boolean } | null>(null)
  const [eventMenu, setEventMenu] = useState<PlannedEvent | null>(null)
  const [planWhy, setPlanWhy] = useState(false)

  if (!plan) {
    return (
      <div className="screen">
        <header className="screen-head"><h1>Plan</h1></header>
        {!planLoaded ? <div className="card skeleton" style={{ height: 240 }} /> : (
          <section className="card empty-card">
            <p>No plan yet.</p>
            <button className="btn primary" onClick={() => setTab('coach')}>Build one with the coach</button>
          </section>
        )}
      </div>
    )
  }
  const planId = plan.id
  const weeks = allWeeks(plan)
  const sessions = allSessions(plan)
  const done = sessions.filter((s) => s.status === 'done').length
  const blockWhy = plan.blocks.flatMap((b) => b.why ?? [])

  async function run(key: string, fn: () => Promise<string | void>) {
    setBusy(key)
    try {
      const msg = await fn()
      if (msg) toast(msg)
    } catch (e) {
      toast(errMsg(e), 'error')
    } finally {
      setBusy(null)
    }
  }

  const showCard = (preview: AdaptPreview) => {
    const best = Math.max(0, (preview.options ?? []).findIndex((o) => o.recommended))
    setEventCard({ preview, picked: best })
    window.scrollTo({ top: 0, behavior: 'smooth' })
  }
  const planEvents = plan.events ?? []
  // A week's events: from its Monday (the first session's) to Sunday.
  const eventsIn = (sessions: Session[]) => {
    if (!sessions.length) return []
    const first = sessions[0].date
    const dow = (new Date(`${first}T12:00:00`).getDay() + 6) % 7
    const mon = addDays(first, -dow)
    const sun = addDays(mon, 6)
    return planEvents.filter((e) => e.date >= mon && e.date <= sun)
  }

  const thisMonday = weekStart(today)
  const toggle = (n: number) => setOpen((s) => { const x = new Set(s); if (x.has(n)) x.delete(n); else x.add(n); return x })

  return (
    <div className="screen">
      <header className="screen-head row">
        <div className="grow">
          <h1>Plan</h1>
          <p className="sub">{plan.title} · <span className="num">{done}/{sessions.length}</span> workouts</p>
          {blockWhy.length > 0 && <button className="why-link" onClick={() => setPlanWhy(true)}>Why this plan?</button>}
        </div>
        {!offline && (
          <button className="icon-btn bordered" onClick={() => setPlanMenu(true)} aria-label="Plan actions" disabled={!!busy}>
            {busy ? <span className="spinner" /> : <Icon name="more" />}
          </button>
        )}
      </header>

      {offline && <div className="notice">Offline. Showing the saved plan; logs are queued.</div>}

      <NoveltyCard plan={plan} />

      {adapt && (
        <section className="card proposal">
          <div className="card-head"><h3>Progress review</h3></div>
          <p>{adapt.rationale}</p>
          {adapt.ops.length > 0 && (
            <ul className="ops">
              {adapt.ops.map((op, i) => <li key={i}>{String((op as { rationale?: string }).rationale ?? op.op)}</li>)}
            </ul>
          )}
          {adapt.ops.length > 0 && !adapt.applicable && (
            <p className="error-text">Blocked: {adapt.rejected_reason}{adapt.new_issues.length ? ` (${adapt.new_issues.join('; ')})` : ''}</p>
          )}
          <div className="row-end">
            <button className="btn ghost" onClick={() => setAdapt(null)}>{adapt.ops.length && adapt.applicable ? 'Dismiss' : 'Close'}</button>
            {adapt.ops.length > 0 && adapt.applicable && (
              <button className="btn primary" disabled={busy === 'apply'} onClick={() => void run('apply', async () => {
                replacePlan(await adaptApply(planId, adapt))
                setAdapt(null)
                return 'Plan updated'
              })}>Apply</button>
            )}
          </div>
        </section>
      )}

      {eventCard && (
        <section className="card proposal">
          <OptionsCard
            preview={eventCard.preview}
            picked={eventCard.picked}
            onPick={(i) => setEventCard((c) => (c ? { ...c, picked: i } : c))}
            busy={busy === 'event-apply'}
            conflict={eventCard.conflict}
            onDismiss={() => setEventCard(null)}
            onApply={() => void run('event-apply', async () => {
              try {
                replacePlan(await adaptApply(planId, withOption(eventCard.preview, eventCard.picked)))
                setEventCard(null)
                return 'Plan updated'
              } catch (e) {
                if (e instanceof PlanConflictError) { setEventCard((c) => (c ? { ...c, conflict: true } : c)); return }
                throw e
              }
            })}
          />
        </section>
      )}

      <ForecastCard planId={planId} version={plan.version} week={cw && !cw.extra ? cw.week.index : null} />

      {weeks.map(({ week, ordinal }) => {
        const isCur = cw?.ordinal === ordinal
        const monday = weekMonday(week)
        const wDone = week.sessions.filter((s) => s.status === 'done').length
        const isOpenW = open.has(ordinal)
        const past = week.sessions.length > 0 && week.sessions.every((s) => s.date < today)
        return (
          <section key={ordinal} className={`week-card${isCur ? ' current' : ''}${past ? ' past' : ''}`}>
            <button className="week-head" onClick={() => toggle(ordinal)} aria-expanded={isOpenW}>
              <span className="week-title">
                {monday ? weekLabel(monday, today) : 'Week'}
                {isCur && monday !== thisMonday && <span className="pill accent">Now</span>}
                {week.is_deload && <span className="pill">Lighter week</span>}
              </span>
              <span className="week-meta num">{wDone}/{week.sessions.length} done</span>
              <Icon name="down" className={`caret${isOpenW ? ' up' : ''}`} />
            </button>
            {isOpenW && (
              <div className="sessions">
                {[
                  ...week.sessions.map((s) => ({ date: s.date, s, e: null as PlannedEvent | null })),
                  ...eventsIn(week.sessions).map((e) => ({ date: e.date, s: null as Session | null, e })),
                ].sort((a, b) => a.date.localeCompare(b.date) || (a.e ? -1 : 1)).map(({ s, e }) => e ? (
                  <EventRow key={e.id} e={e} onOpen={() => setEventMenu(e)} />
                ) : s && (
                  <SessionRow
                    key={s.id}
                    s={s}
                    today={today}
                    expanded={expanded === s.id}
                    onToggle={() => setExpanded((x) => (x === s.id ? null : s.id))}
                    onLog={() => setLogFor(s)}
                    onMenu={() => setMenuFor(s)}
                    onOpen={() => setDetailFor(s)}
                  />
                ))}
              </div>
            )}
          </section>
        )
      })}

      {planMenu && (
        <ActionSheet
          title="Plan"
          onClose={() => setPlanMenu(false)}
          actions={[
            { label: 'Add an event', keepOpen: true, onClick: () => { setPlanMenu(false); setEventSheet(true) } },
            { label: 'Review my progress', onClick: () => void run('review', async () => { setAdapt(await adaptPreview(planId)) }) },
            ...(integrations?.any_connected ? [{ label: 'Sync', disabled: syncing, onClick: () => void startSync('sync', planId) }] : []),
            { label: 'Shift schedule', keepOpen: true, onClick: () => { setPlanMenu(false); setShift(true) } },
          ]}
        />
      )}
      {shift && <ShiftSheet weeks={planWeeks(plan).map((w) => { const m = weekMonday(w.week); return m ? weekLabel(m, today) : `Week ${w.ordinal}` })} current={cw && !cw.extra ? cw.ordinal : 1} onClose={() => setShift(false)} onApply={(from, days) => {
        setShift(false)
        void run('shift', async () => {
          replacePlan(await slidePlan(planId, from, days))
          return `Schedule moved ${days} day${days === 1 ? '' : 's'} later`
        })
      }} />}
      {eventSheet && (
        <EventSheet
          busy={busy === 'event'}
          onClose={() => setEventSheet(false)}
          onSave={(body) => void run('event', async () => {
            const out = await addEvent(planId, body)
            replacePlan(out.plan)
            setEventSheet(false)
            showCard(out.preview)
          })}
        />
      )}
      {eventMenu && (
        <ActionSheet
          title={`${eventMenu.activity} · ${eventWhen(eventMenu)}`}
          onClose={() => setEventMenu(null)}
          actions={[
            { label: 'Fit the week around it', onClick: () => void run('event-options', async () => { showCard(await eventOptions(planId, eventMenu.id)) }) },
            { label: eventMenu.series ? 'Remove this week only' : 'Remove', danger: !eventMenu.series, onClick: () => void run('event-remove', async () => {
              replacePlan(await deleteEvent(planId, eventMenu.id))
              return 'Event removed'
            }) },
            ...(eventMenu.series ? [{ label: 'Remove every week', danger: true, onClick: () => void run('event-remove', async () => {
              replacePlan(await deleteEvent(planId, eventMenu.id, true))
              return 'Weekly event removed'
            }) }] : []),
          ]}
        />
      )}
      {planWhy && <WhySheet title="Why this plan" sections={[{ why: blockWhy }]} onClose={() => setPlanWhy(false)} />}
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

function SessionRow({ s, today, expanded, onToggle, onLog, onMenu, onOpen }: {
  s: Session; today: string; expanded: boolean; onToggle: () => void; onLog: () => void; onMenu: () => void; onOpen: () => void
}) {
  const missed = s.date < today && isOpen(s)
  const state = s.status === 'done' ? 'done' : s.status === 'skipped' ? 'skipped' : missed ? 'missed' : s.date === today ? 'today' : 'planned'
  const label = { done: 'Done', skipped: 'Skipped', missed: 'Missed', today: 'Today', planned: s.status === 'synced' ? 'On watch' : '' }[state]
  return (
    <div className={`srow ${state}${expanded ? ' open' : ''}`}>
      <button className="srow-main" onClick={onToggle} aria-expanded={expanded}>
        <span className="srow-date">
          <span className="dow">{fmtDay(s.date, { weekday: 'short' })}</span>
          <span className="dnum num">{fmtDay(s.date, { day: 'numeric' })}</span>
        </span>
        <span className="srow-body">
          <span className="srow-title">{focusLabel(s.focus)}{s.ad_hoc && <span className="pill">Extra</span>}</span>
          <span className="srow-sub">{s.prescriptions.length} exercises · {s.prescriptions.reduce((n, p) => n + p.sets, 0)} sets</span>
        </span>
        {label && <span className={`status ${state}`}>{state === 'done' && <Icon name="check" size={14} />}{label}</span>}
      </button>
      {expanded && (
        <div className="srow-detail">
          <ExerciseList session={s} onOpen={onOpen} />
          <div className="row-end">
            <button className="icon-btn bordered" onClick={onMenu} aria-label="Session actions"><Icon name="more" /></button>
            {s.status !== 'skipped' && (
              <button className={`btn ${s.status === 'done' ? 'secondary' : 'primary'}`} onClick={onLog}>
                {s.status === 'done' ? 'Edit log' : 'Log'}
              </button>
            )}
          </div>
        </div>
      )}
    </div>
  )
}

function ShiftSheet({ weeks, current, onClose, onApply }: { weeks: string[]; current: number; onClose: () => void; onApply: (from: number, days: number) => void }) {
  const [from, setFrom] = useState(current)
  const [days, setDays] = useState(7)
  return (
    <Sheet title="Shift schedule" onClose={onClose} footer={<button className="btn primary block" onClick={() => onApply(from, days)}>Shift</button>}>
      <label className="field">
        <span>Starting</span>
        <select value={from} onChange={(e) => setFrom(Number(e.target.value))}>
          {weeks.map((label, i) => <option key={i} value={i + 1}>{label}</option>)}
        </select>
      </label>
      <label className="field">
        <span>Push back by</span>
        <div className="chips">
          {[1, 2, 3, 7, 14].map((d) => (
            <button key={d} className={`chip wide${days === d ? ' on' : ''}`} onClick={() => setDays(d)}>{d === 7 ? '1 wk' : d === 14 ? '2 wk' : `${d} d`}</button>
          ))}
        </div>
      </label>
    </Sheet>
  )
}
