import { useEffect, useState } from 'react'
import { revealSoon, useRevealOnOpen } from '../lib/reveal'
import { adaptApply, adaptPreview, addEvent, deleteEvent, eventOptions, PlanConflictError, slidePlan, undoChange } from '../api'
import { Ridge } from './Ridge'
import { useStore } from '../store'
import type { Activity, AdaptPreview, PlannedEvent, Session } from '../types'
import { addDays, allSessions, allWeeks, currentWeek, focusLabel, fmtDay, isOpen, isoDay, planWeeks, weekLabel, weekMonday, weekStart } from '../lib/plan'
import { EventRow, EventSheet, OptionsCard, eventWhen, takeAwayRequest, withOption } from './EventCards'
import type { AwayRequest } from './EventCards'
import { errMsg } from '../lib/sessionOps'
import { ForecastCard } from './Forecast'
import { ExerciseList } from './Today'
import { LogSheet, SessionMenu, WorkoutSheet } from './SessionSheets'
import { ActionSheet, Sheet } from './ui/Sheet'
import { Icon } from './ui/Icon'
import { WhySheet } from './WhySheet'
import { NoveltyCard } from './NoveltyCard'
import { ActivityRow, ActivitySheet, countedFrom, usePlanActivities, viaLine } from './Activities'
import { plural, t } from '@lingui/core/macro'
import { Trans } from '@lingui/react/macro'

export function Plan() {
  const { plan, planLoaded, offline, replacePlan, toast, setTab, setCoachDraft, syncJob, startSync, integrations } = useStore()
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
  // The progress review, saved as soon as it comes back (no Apply step): `version` is the
  // plan's after it (Undo is offered while the plan is still there), `undone` after Undo.
  const [adapt, setAdapt] = useState<{ preview: AdaptPreview; version: number | null; undone?: boolean } | null>(null)
  const [eventSheet, setEventSheet] = useState(false)
  // The holiday check-in's "Away" tap opens the sheet on Away, with the days filled in.
  const [awayAsk] = useState<AwayRequest | null>(() => takeAwayRequest())
  useEffect(() => { if (awayAsk) setEventSheet(true) }, [awayAsk])
  // A link to one workout (/plan?workout=<id>, e.g. from a watch app's calendar) opens it.
  const [linked] = useState(() => new URLSearchParams(window.location.search).get('workout'))
  useEffect(() => {
    if (!linked || !plan) return
    window.history.replaceState(null, '', window.location.pathname)
    const s = allSessions(plan).find((x) => x.id === linked)
    if (!s) return
    const w = allWeeks(plan).find((x) => x.week.sessions.some((y) => y.id === s.id))
    if (w) setOpen((o) => new Set(o).add(w.ordinal))
    setDetailFor(s)
  }, [linked, plan])
  // An event's ways to fit the week: `picked` is the one in the plan (the best, saved at
  // once), null when none is; `version` the plan's after it.
  const [eventCard, setEventCard] = useState<{ preview: AdaptPreview; picked: number | null; version: number | null; conflict?: boolean } | null>(null)
  const [eventMenu, setEventMenu] = useState<PlannedEvent | null>(null)
  const [planWhy, setPlanWhy] = useState(false)
  const [activityFor, setActivityFor] = useState<Activity | null>(null)
  const activities = usePlanActivities(plan)

  if (!plan) {
    return (
      <div className="screen">
        <header className="screen-head"><h1><Trans>Plan</Trans></h1></header>
        {!planLoaded ? <div className="card skeleton" style={{ height: 240 }} /> : (
          <section className="card empty-card">
            <p><Trans>No plan yet.</Trans></p>
            <button className="btn primary" onClick={() => setTab('coach')}><Trans>Build one with the coach</Trans></button>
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

  /** An event's card, with its best way saved straight away (the athlete can switch). */
  const showCard = async (preview: AdaptPreview) => {
    const best = Math.max(0, (preview.options ?? []).findIndex((o) => o.recommended))
    const diff = withOption(preview, best)
    let version: number | null = null
    if (preview.options?.length && diff.ops.length) {
      const p = await adaptApply(planId, diff)
      replacePlan(p)
      version = p.version
    }
    setEventCard({ preview, picked: preview.options?.length ? best : null, version })
    window.scrollTo({ top: 0, behavior: 'smooth' })
  }

  /** Another way for the event card: the one in the plan is undone first. */
  const switchOption = (j: number) => void run('event-apply', async () => {
    const card = eventCard
    if (!card || card.picked === j) return
    try {
      const base = card.picked !== null && card.version !== null ? await undoChange(planId, card.version) : null
      const diff = withOption(card.preview, j)
      const p = diff.ops.length ? await adaptApply(planId, diff, base?.version ?? plan.version) : base
      if (p) replacePlan(p)
      setEventCard({ ...card, picked: j, version: diff.ops.length ? p?.version ?? null : null, conflict: false })
    } catch (e) {
      if (e instanceof PlanConflictError) { setEventCard((c) => (c ? { ...c, conflict: true } : c)); return }
      throw e
    }
  })

  /** "Review my progress": the review's change is made at once, with Undo on its card. */
  const review = () => void run('review', async () => {
    const preview = await adaptPreview(planId)
    let version: number | null = null
    if (preview.ops.length && preview.applicable) {
      const p = await adaptApply(planId, preview)
      replacePlan(p)
      version = p.version
    }
    setAdapt({ preview, version })
  })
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

  // Imported workouts: one the plan counted shows on its workout's row, the rest on
  // their own day.
  const counted = countedFrom(activities)
  const outside = activities.filter((a) => !a.session_id || !sessions.some((s) => s.id === a.session_id))
  const activitiesIn = (sessions: Session[]) => {
    if (!sessions.length) return []
    const first = sessions[0].date
    const dow = (new Date(`${first}T12:00:00`).getDay() + 6) % 7
    const mon = addDays(first, -dow)
    const sun = addDays(mon, 6)
    return outside.filter((a) => a.day >= mon && a.day <= sun)
  }

  const thisMonday = weekStart(today)
  const toggle = (n: number) => {
    const opening = !open.has(n)
    setOpen((s) => { const x = new Set(s); if (x.has(n)) x.delete(n); else x.add(n); return x })
    if (opening) revealSoon(document.getElementById(`week-${n}`))
  }

  return (
    <div className="screen">
      <header className="screen-head row">
        <div className="grow">
          <h1><Trans>Plan</Trans></h1>
          <p className="sub">{plan.title} · <span className="num">{done}/{sessions.length}</span> <Trans>workouts</Trans></p>
          {blockWhy.length > 0 && <button className="why-link" onClick={() => setPlanWhy(true)}><Trans>Why this plan?</Trans></button>}
        </div>
        {!offline && (
          <button className="icon-btn bordered" onClick={() => setPlanMenu(true)} aria-label={t`Plan actions`} disabled={!!busy}>
            {busy ? <span className="spinner" /> : <Icon name="more" />}
          </button>
        )}
      </header>

      <Ridge plan={plan} today={today} onWeek={(n) => {
        setOpen((o) => new Set(o).add(n))
        requestAnimationFrame(() => document.getElementById(`week-${n}`)?.scrollIntoView?.({ behavior: 'smooth', block: 'start' }))
      }} />

      {offline && <div className="notice"><Trans>Offline. Showing the saved plan; logs are queued.</Trans></div>}

      <NoveltyCard plan={plan} />

      {adapt && (
        <section className="card proposal">
          <div className="card-head">
            <h3><Trans>Progress review</Trans></h3>
            {adapt.version !== null && !adapt.undone && plan.version === adapt.version && (
              <button className="btn ghost small" disabled={busy === 'undo'} onClick={() => void run('undo', async () => {
                replacePlan(await undoChange(planId, adapt.version))
                setAdapt({ ...adapt, undone: true })
              })}><Trans>Undo</Trans></button>
            )}
          </div>
          <p>{adapt.preview.rationale}</p>
          {adapt.preview.adjusted && <p className="sub" data-testid="adapt-adjusted">{adapt.preview.adjusted}</p>}
          {adapt.preview.ops.length > 0 && (
            <ul className={`ops${adapt.undone ? ' undone' : ''}`}>
              {adapt.preview.ops.map((op, i) => <li key={i}>{String((op as { rationale?: string }).rationale ?? op.op)}</li>)}
            </ul>
          )}
          {adapt.preview.ops.length > 0 && !adapt.preview.applicable && adapt.preview.blocked_why && (
            <p className="sub" data-testid="adapt-blocked">{adapt.preview.blocked_why}</p>
          )}
          {adapt.version !== null && (
            <p className={adapt.undone ? 'sub' : 'ok-text'}>{adapt.undone ? <Trans>Undone</Trans> : <><Icon name="check" size={14} /> <Trans>Plan updated</Trans></>}</p>
          )}
          <div className="row-end">
            <button className="btn ghost" onClick={() => setAdapt(null)}><Trans>Close</Trans></button>
          </div>
        </section>
      )}

      {eventCard && (
        <section className="card proposal">
          <OptionsCard
            preview={eventCard.preview}
            picked={eventCard.picked}
            onPick={switchOption}
            busy={busy === 'event-apply' || busy === 'undo'}
            conflict={eventCard.conflict}
            onUndo={eventCard.version !== null && plan.version === eventCard.version ? () => void run('undo', async () => {
              replacePlan(await undoChange(planId, eventCard.version))
              setEventCard({ ...eventCard, picked: null, version: null })
            }) : undefined}
            onClose={() => setEventCard(null)}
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
          <section key={ordinal} id={`week-${ordinal}`} className={`week-card${isCur ? ' current' : ''}${past ? ' past' : ''}`}>
            <button className="week-head" onClick={() => toggle(ordinal)} aria-expanded={isOpenW}>
              <span className="week-title">
                {monday ? weekLabel(monday, today) : t`Week`}
                {isCur && monday !== thisMonday && <span className="pill accent"><Trans>Now</Trans></span>}
                {week.is_deload && <span className="pill"><Trans>Lighter week</Trans></span>}
              </span>
              <span className="week-meta num"><Trans>{wDone}/{week.sessions.length} done</Trans></span>
              <Icon name="down" className={`caret${isOpenW ? ' up' : ''}`} />
            </button>
            {isOpenW && (
              <div className="sessions">
                {[
                  ...week.sessions.map((s) => ({ date: s.date, s, e: null as PlannedEvent | null, a: null as Activity | null })),
                  ...eventsIn(week.sessions).map((e) => ({ date: e.date, s: null as Session | null, e, a: null as Activity | null })),
                  ...activitiesIn(week.sessions).map((a) => ({ date: a.day, s: null as Session | null, e: null as PlannedEvent | null, a })),
                ].sort((x, y) => x.date.localeCompare(y.date) || (x.e ? -1 : y.e ? 1 : x.a ? 1 : y.a ? -1 : 0)).map(({ s, e, a }) => a ? (
                  <ActivityRow key={a.id} a={a} sessions={sessions} onOpen={() => setActivityFor(a)} />
                ) : e ? (
                  <EventRow key={e.id} e={e} onOpen={() => setEventMenu(e)} />
                ) : s && (
                  <SessionRow
                    key={s.id}
                    s={s}
                    from={counted.get(s.id)}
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
          title={t`Plan`}
          onClose={() => setPlanMenu(false)}
          actions={[
            { label: t`Add an event`, keepOpen: true, onClick: () => { setPlanMenu(false); setEventSheet(true) } },
            { label: t`Review my progress`, onClick: review },
            ...(integrations?.any_connected ? [{ label: t`Sync`, disabled: syncing, onClick: () => void startSync('sync', planId) }] : []),
            { label: t`Shift schedule`, keepOpen: true, onClick: () => { setPlanMenu(false); setShift(true) } },
          ]}
        />
      )}
      {shift && <ShiftSheet weeks={planWeeks(plan).map((w) => { const m = weekMonday(w.week); return { label: m ? weekLabel(m, today) : t`Week ${w.ordinal}`, from: shiftFrom(m, w.ordinal, today) } })} current={cw && !cw.extra ? cw.ordinal : 1} onClose={() => setShift(false)} onApply={(from, days) => {
        setShift(false)
        void run('shift', async () => {
          replacePlan(await slidePlan(planId, from, days))
          return plural(days, { one: 'Schedule moved # day later', other: 'Schedule moved # days later' })
        })
      }} />}
      {eventSheet && (
        <EventSheet
          busy={busy === 'event'}
          initial={awayAsk ?? undefined}
          onClose={() => setEventSheet(false)}
          onSave={(body) => void run('event', async () => {
            const out = await addEvent(planId, body)
            replacePlan(out.plan)
            setEventSheet(false)
            await showCard(out.preview)
          })}
        />
      )}
      {eventMenu && (
        <ActionSheet
          title={`${eventMenu.activity} · ${eventWhen(eventMenu)}`}
          onClose={() => setEventMenu(null)}
          actions={[
            { label: t`Fit the week around it`, onClick: () => void run('event-options', async () => { await showCard(await eventOptions(planId, eventMenu.id)) }) },
            { label: eventMenu.series ? t`Remove this week only` : t`Remove`, danger: !eventMenu.series, onClick: () => void run('event-remove', async () => {
              replacePlan(await deleteEvent(planId, eventMenu.id))
              return t`Event removed`
            }) },
            ...(eventMenu.series ? [{ label: t`Remove every week`, danger: true, onClick: () => void run('event-remove', async () => {
              replacePlan(await deleteEvent(planId, eventMenu.id, true))
              return t`Weekly event removed`
            }) }] : []),
          ]}
        />
      )}
      {activityFor && (
        <ActivitySheet a={activityFor} sessions={sessions} onClose={() => setActivityFor(null)}
          onAsk={(text) => { setActivityFor(null); setCoachDraft(text); setTab('coach') }} />
      )}
      {planWhy && <WhySheet title={t`Why this plan`} sections={[{ why: blockWhy }]} onClose={() => setPlanWhy(false)} />}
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

function SessionRow({ s, from, today, expanded, onToggle, onLog, onMenu, onOpen }: {
  s: Session; from?: Activity; today: string; expanded: boolean; onToggle: () => void; onLog: () => void; onMenu: () => void; onOpen: () => void
}) {
  const missed = s.date < today && isOpen(s)
  const state = s.status === 'done' ? 'done' : s.status === 'skipped' ? 'skipped' : missed ? 'missed' : s.date === today ? 'today' : 'planned'
  const label = { done: t`Done`, skipped: t`Skipped`, missed: t`Missed`, today: t`Today`, planned: s.status === 'synced' ? t`On watch` : '' }[state]
  const setCount = s.prescriptions.reduce((n, p) => n + p.sets, 0)
  const ref = useRevealOnOpen<HTMLDivElement>(expanded)
  return (
    <div ref={ref} className={`srow ${state}${expanded ? ' open' : ''}`}>
      <button className="srow-main" onClick={onToggle} aria-expanded={expanded}>
        <span className="srow-date">
          <span className="dow">{fmtDay(s.date, { weekday: 'short' })}</span>
          <span className="dnum num">{fmtDay(s.date, { day: 'numeric' })}</span>
        </span>
        <span className="srow-body">
          <span className="srow-title">{focusLabel(s.focus)}{s.ad_hoc && <span className="pill"><Trans>Extra</Trans></span>}</span>
          <span className="srow-sub">{from
            ? viaLine(from)
            : <>{plural(s.prescriptions.length, { one: '# exercise', other: '# exercises' })} · {plural(setCount, { one: '# set', other: '# sets' })}</>}</span>
        </span>
        {label && <span className={`status ${state}`}>{state === 'done' && <Icon name="check" size={14} />}{label}</span>}
      </button>
      {expanded && (
        <div className="srow-detail">
          <ExerciseList session={s} onOpen={onOpen} />
          <div className="row-end">
            <button className="icon-btn bordered" onClick={onMenu} aria-label={t`Session actions`}><Icon name="more" /></button>
            {s.status !== 'skipped' && (
              <button className={`btn ${s.status === 'done' ? 'secondary' : 'primary'}`} onClick={onLog}>
                {s.status === 'done' ? t`Edit log` : t`Log`}
              </button>
            )}
          </div>
        </div>
      )}
    </div>
  )
}

/** "from next week on", for the Shift schedule summary line. */
function shiftFrom(monday: string | null, ordinal: number, today: string): string {
  if (!monday) return t`from week ${ordinal} on`
  const cur = weekStart(today)
  if (monday === cur) return t`from this week on`
  if (monday === addDays(cur, 7)) return t`from next week on`
  if (monday === addDays(cur, -7)) return t`from last week on`
  const sameYear = monday.slice(0, 4) === today.slice(0, 4)
  const day = fmtDay(monday, { day: 'numeric', month: 'short', ...(sameYear ? {} : { year: 'numeric' }) })
  return t`from the week of ${day} on`
}

function shiftBy(days: number): string {
  if (days === 7) return t`1 week later`
  if (days === 14) return t`2 weeks later`
  return plural(days, { one: '# day later', other: '# days later' })
}

function ShiftSheet({ weeks, current, onClose, onApply }: { weeks: { label: string; from: string }[]; current: number; onClose: () => void; onApply: (from: number, days: number) => void }) {
  const [from, setFrom] = useState(current)
  const [days, setDays] = useState(7)
  const start = weeks[from - 1]?.from ?? ''
  const by = shiftBy(days)
  return (
    <Sheet title={t`Shift schedule`} onClose={onClose} footer={<button className="btn primary block" onClick={() => onApply(from, days)}><Trans>Shift</Trans></button>}>
      <p className="hint" aria-live="polite">{t`Your workouts ${start} move ${by}.`}</p>
      <label className="field">
        <span><Trans>Starting from</Trans></span>
        <select value={from} onChange={(e) => setFrom(Number(e.target.value))}>
          {weeks.map((w, i) => <option key={i} value={i + 1}>{w.label}</option>)}
        </select>
      </label>
      <div className="field" role="group" aria-labelledby="shift-by">
        <span id="shift-by"><Trans>Push back by</Trans></span>
        <div className="chips shift-chips">
          {[1, 2, 3, 7, 14].map((d) => (
            <button key={d} className={`chip wide${days === d ? ' on' : ''}`} aria-pressed={days === d} onClick={() => setDays(d)}>{d === 7 ? t`1 week` : d === 14 ? t`2 weeks` : plural(d, { one: '# day', other: '# days' })}</button>
          ))}
        </div>
      </div>
    </Sheet>
  )
}
