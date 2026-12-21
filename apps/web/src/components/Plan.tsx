import { useEffect, useRef, useState } from 'react'
import { revealSoon, useRevealOnOpen } from '../lib/reveal'
import { adaptApply, adaptPreview, addEvent, deleteEvent, eventOptions, PlanConflictError, undoChange } from '../api'
import { Ridge } from './Ridge'
import { SummitSheet, WeekMarkSheet } from './SummitSheet'
import { useStore } from '../store'
import type { Activity, AdaptPreview, PlannedEvent, Session } from '../types'
import { addDays, afterWorkout, allSessions, allWeeks, currentWeek, findSession, focusLabel, fmtDay, isMobility, isOpen, isoDay, weekLabel, weekMonday, weekStart } from '../lib/plan'
import { EventRow, EventSheet, OptionsCard, eventName, isDayRecord, eventWhen, takeAwayRequest, takeEventCardRequest, withOption } from './EventCards'
import type { AwayRequest } from './EventCards'
import { errMsg } from '../lib/sessionOps'
import { ForecastCard } from './Forecast'
import { ExerciseList } from './Today'
import { alreadyDone, LogSheet, SessionMenu, WorkoutSheet } from './SessionSheets'
import { LiveWorkout, savedWorkout } from './LiveWorkout'
import { ActionSheet } from './ui/Sheet'
import { Icon } from './ui/Icon'
import { WhySheet } from './WhySheet'
import { KeepSheet, LifeCard, useLifeActions } from './LifeCard'
import { NoveltyCard } from './NoveltyCard'
import { ActivityRow, ActivitySheet, countedFrom, usePlanActivities, viaLine } from './Activities'
import { plural, t } from '@lingui/core/macro'
import { Trans } from '@lingui/react/macro'

export function Plan() {
  const { plan, planLoaded, offline, replacePlan, toast, setTab, setCoachDraft, syncJob, startSync, integrations, watchWeek } = useStore()
  const syncing = syncJob?.state === 'running'
  const today = isoDay()
  const cw = plan ? currentWeek(plan, today) : null
  const [open, setOpen] = useState<Set<number>>(() => new Set(cw ? [cw.ordinal] : [1]))
  // The current week can change under the screen: the plan arrives after the first render
  // (a reload on /plan shows the saved copy first), or a change moves today's workout into
  // another week. The week with today in it opens whenever that happens.
  const shownCurrent = useRef(cw?.ordinal ?? null)
  useEffect(() => {
    if (cw && cw.ordinal !== shownCurrent.current) {
      shownCurrent.current = cw.ordinal
      setOpen((o) => new Set(o).add(cw.ordinal))
    }
  }, [cw])
  const [expanded, setExpanded] = useState<string | null>(null)
  const [logFor, setLogFor] = useState<Session | null>(null)
  const [menuFor, setMenuFor] = useState<Session | null>(null)
  const [detailFor, setDetailFor] = useState<Session | null>(null)
  const [liveFor, setLiveFor] = useState<Session | null>(null)
  const [planMenu, setPlanMenu] = useState(false)
  // Undefined until known: the mountain is drawn once, in its real shape.
  const [summit, setSummit] = useState(false)
  const [weekMark, setWeekMark] = useState<number | null>(null)
  const [busy, setBusy] = useState<string | null>(null)
  // The progress review, saved as soon as it comes back (no Apply step): `version` is the
  // plan's after it (Undo is offered while the plan is still there), `undone` after Undo.
  const [adapt, setAdapt] = useState<{ preview: AdaptPreview; version: number | null; undone?: boolean } | null>(null)
  const [eventSheet, setEventSheet] = useState(false)
  // The holiday check-in's "Away" tap opens the sheet on Away, with the days filled in.
  const [awayAsk] = useState<AwayRequest | null>(() => takeAwayRequest())
  useEffect(() => { if (awayAsk) setEventSheet(true) }, [awayAsk])
  // From the Plan menu ("Away or busy"): the sheet opens on Away.
  const [fromMenu, setFromMenu] = useState(false)
  // A link to one workout (/plan?workout=<id>, e.g. from a watch app's calendar) opens it.
  const [linked] = useState(() => new URLSearchParams(window.location.search).get('workout'))
  useEffect(() => {
    if (!linked || !plan) return
    window.history.replaceState(null, '', window.location.pathname)
    const s = findSession(plan, linked)
    if (!s) return
    const w = allWeeks(plan).find((x) => [...x.week.sessions, ...(x.week.mobility ?? [])].some((y) => y.id === s.id))
    if (w) setOpen((o) => new Set(o).add(w.ordinal))
    setDetailFor(s)
  }, [linked, plan])
  // An event's ways to fit the week: `picked` is the one in the plan (the best, saved at
  // once), null when none is; `version` the plan's after it.
  const [eventCard, setEventCard] = useState<{ preview: AdaptPreview; picked: number | null; version: number | null; conflict?: boolean; done?: boolean; undone?: boolean } | null>(null)
  const [eventMenu, setEventMenu] = useState<PlannedEvent | null>(null)
  const [planWhy, setPlanWhy] = useState(false)
  const [activityFor, setActivityFor] = useState<Activity | null>(null)
  const activities = usePlanActivities(plan)
  const life = useLifeActions()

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
  // From Today's day sheet: open that event's card ("Fit the week around it").
  const [cardAsk] = useState<string | null>(() => takeEventCardRequest())
  useEffect(() => {
    if (cardAsk && planId) void run('event-options', async () => { await showCard(await eventOptions(planId, cardAsk)) })
  }, [cardAsk, planId])
  const showCard = async (preview: AdaptPreview) => {
    const best = Math.max(0, (preview.options ?? []).findIndex((o) => o.recommended))
    const diff = withOption(preview, best)
    let version: number | null = null
    if (preview.applied) {
      version = preview.expected_version ?? null
    } else if (preview.options?.length && diff.ops.length) {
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

  const goToWeek = (n: number) => {
    setOpen((o) => new Set(o).add(n))
    requestAnimationFrame(() => document.getElementById(`week-${n}`)?.scrollIntoView?.({ behavior: 'smooth', block: 'start' }))
  }

  return (
    <div className="screen">
      <header className="screen-head row">
        <div className="grow">
          <h1><Trans>Plan</Trans></h1>
          <p className="sub">{plan.title} · <span className="num">{done}/{sessions.filter((s) => s.status !== 'skipped').length}</span> <Trans>workouts</Trans></p>
          {blockWhy.length > 0 && <button className="why-link" onClick={() => setPlanWhy(true)}><Trans>Why this plan?</Trans></button>}
        </div>
        {!offline && (
          <button className="icon-btn bordered" onClick={() => setPlanMenu(true)} aria-label={t`Plan actions`} disabled={!!busy}>
            {busy ? <span className="spinner" /> : <Icon name="more" />}
          </button>
        )}
      </header>

      <Ridge plan={plan} today={today} onWeek={goToWeek} onSummit={() => setSummit(true)} onWeekMark={setWeekMark} />
      {summit && <SummitSheet plan={plan} onClose={() => setSummit(false)} onWeek={goToWeek} />}
      {weekMark !== null && <WeekMarkSheet plan={plan} index={weekMark} onClose={() => setWeekMark(null)} onWeek={goToWeek} />}

      {offline && <div className="notice"><Trans>Offline. Showing the saved plan; logs are queued.</Trans></div>}

      <LifeCard />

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
              // After Apply the card stays on its way, now undone; before, no way is lit.
              setEventCard({ ...eventCard, picked: eventCard.done ? eventCard.picked : null, version: null, undone: eventCard.done })
            }) : undefined}
            onApply={() => setEventCard({ ...eventCard, done: true })}
            done={eventCard.done}
            undone={eventCard.undone}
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
              <span className="week-meta num"><Trans>{wDone}/{week.sessions.filter((x) => x.status !== 'skipped').length} done</Trans></span>
              <Icon name="down" className={`caret${isOpenW ? ' up' : ''}`} />
            </button>
            {isOpenW && (
              <div className="sessions">
                {[
                  ...[...week.sessions, ...(week.mobility ?? [])].map((s) => ({ date: s.date, s, e: null as PlannedEvent | null, a: null as Activity | null })),
                  ...eventsIn(week.sessions).map((e) => ({ date: e.date, s: null as Session | null, e, a: null as Activity | null })),
                  ...activitiesIn(week.sessions).map((a) => ({ date: a.day, s: null as Session | null, e: null as PlannedEvent | null, a })),
                ].sort((x, y) => x.date.localeCompare(y.date) || (x.e ? -1 : y.e ? 1 : x.a ? 1 : y.a ? -1 : 0)).map(({ s, e, a }) => a ? (
                  <ActivityRow key={a.id} a={a} sessions={sessions} onOpen={() => setActivityFor(a)} />
                ) : e ? (
                  <EventRow key={e.id} e={e} onOpen={() => setEventMenu(e)}
                    sameDay={!(e.end_date && e.end_date > e.date) && week.sessions.some((x) => x.date === e.date && x.status !== 'skipped')} />
                ) : s && !(s.status === 'skipped' && s.date >= today && ((plan.events ?? []).some((x) => x.unavailable && x.date <= s.date && (x.end_date ?? x.date) >= s.date)
                  // A rest day while keeping what they've built, not a skipped workout.
                  || !!plan.keep?.dropped?.includes(s.id))) && (
                  <SessionRow
                    key={s.id}
                    s={s}
                    from={counted.get(s.id)}
                    events={plan.events ?? []}
                    today={today}
                    expanded={expanded === s.id}
                    onToggle={() => setExpanded((x) => (x === s.id ? null : s.id))}
                    onLog={() => setLogFor(s)}
                    onStart={() => setLiveFor(s)}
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
            { label: t`Away or busy`, keepOpen: true, onClick: () => { setPlanMenu(false); setFromMenu(true); setEventSheet(true) } },
            ...(life.on && !life.keeping ? [{ label: t`Busy for a few weeks`, keepOpen: true, onClick: () => { setPlanMenu(false); life.openKeep() } }] : []),
            ...(life.on && !life.sick ? [{ label: t`I'm sick`, onClick: () => void life.sayingSick() }] : []),
            { label: t`Review my progress`, onClick: review },
            ...(integrations?.any_connected && !integrations.membership_needed ? [{ label: t`Sync`, disabled: syncing, onClick: () => void startSync('sync', planId) }] : []),
          ]}
        />
      )}
      {life.keepSheet && <KeepSheet onClose={life.closeKeep} />}
      {eventSheet && (
        <EventSheet
          busy={busy === 'event'}
          initial={awayAsk ?? (fromMenu ? {} : undefined)}
          onClose={() => { setEventSheet(false); setFromMenu(false) }}
          onSave={(body) => void run('event', async () => {
            const out = await addEvent(planId, body)
            replacePlan(out.plan)
            setEventSheet(false)
            if (out.queued) {
              // The coach writes the weeks in the background; a notice comes when it's done.
              watchWeek()
              return t`On it: your plan updates in a moment.`
            }
            await showCard(out.preview)
          })}
        />
      )}
      {eventMenu && (
        <ActionSheet
          title={`${eventName(eventMenu)} · ${eventWhen(eventMenu)}`}
          onClose={() => setEventMenu(null)}
          actions={[
            { label: t`Fit the week around it`, onClick: () => void run('event-options', async () => { await showCard(await eventOptions(planId, eventMenu.id)) }) },
            { label: eventMenu.series ? t`Remove this week only` : t`Remove`, danger: !eventMenu.series, onClick: () => void run('event-remove', async () => {
              replacePlan(await deleteEvent(planId, eventMenu.id))
              watchWeek()
              return t`Event removed`
            }) },
            ...(eventMenu.series ? [{ label: t`Remove every week`, danger: true, onClick: () => void run('event-remove', async () => {
              replacePlan(await deleteEvent(planId, eventMenu.id, true))
              watchWeek()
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
        <WorkoutSheet
          session={detailFor}
          onClose={() => setDetailFor(null)}
          onLog={() => { const s = detailFor; setDetailFor(null); setLogFor(s) }}
          onStart={(s) => { setDetailFor(null); setLiveFor(s) }}
        />
      )}
      {liveFor && <LiveWorkout session={(plan && findSession(plan, liveFor.id)) || liveFor} onClose={() => setLiveFor(null)} />}
    </div>
  )
}

/** Why a workout ahead changed, in their life's words: the day off, trip or short day it
 *  was changed for (its name, e.g. "Travel"). None otherwise: a bare "Changed" says nothing. */
function lifeReason(s: Session, events: PlannedEvent[]): string | null {
  if (!s.change) return null
  // Only a day they named (a trip, a day off, less time) labels the workout: its name
  // says what the day is. Anything else gets no label (Thib: "Around Escalade" said nothing).
  const covers = (e: PlannedEvent, d: string) => e.date <= d && (e.end_date ?? e.date) >= d
  const from = (s.change.items ?? []).find((i) => i.kind === 'moved')?.day_from
  const hit = events.find((e) => isDayRecord(e) && [s.date, ...(from ? [from] : [])].some((d) => covers(e, d)))
  return hit ? eventName(hit) : null
}

function SessionRow({ s, from, events = [], today, expanded, onToggle, onLog, onStart, onMenu, onOpen }: {
  s: Session; from?: Activity; events?: PlannedEvent[]; today: string; expanded: boolean; onToggle: () => void; onLog: () => void; onStart: () => void; onMenu: () => void; onOpen: () => void
}) {
  const stretch = isMobility(s)
  // A stretching workout left undone is no miss: it just passes.
  const missed = s.date < today && isOpen(s) && !stretch
  const state = s.status === 'done' ? 'done' : s.status === 'skipped' ? 'skipped' : missed ? 'missed' : s.date === today ? 'today' : 'planned'
  // Today's workout, not done yet: started from here, as on Today (one Start, log after the fact under it).
  const startable = state === 'today'
  const label = { done: t`Done`, skipped: t`Skipped`, missed: t`Missed`, today: t`Today`, planned: s.status === 'synced' ? t`Sent` : '' }[state]
  const main = afterWorkout(s).main
  const setCount = main.reduce((n, p) => n + p.sets, 0)
  const ref = useRevealOnOpen<HTMLDivElement>(expanded)
  // A workout ahead that a change touched says so on its row (what changed: in its sheet).
  const tag = state === 'planned' || state === 'today' ? lifeReason(s, events) : null
  if (s.status === 'skipped' && s.date >= today) {
    // Ahead and skipped: a rest day. What they won't do isn't shown; the menu brings it back.
    return (
      <div className="srow rest">
        <button className="srow-main" onClick={onMenu}>
          <span className="srow-date">
            <span className="dow">{fmtDay(s.date, { weekday: 'short' })}</span>
            <span className="dnum num">{fmtDay(s.date, { day: 'numeric' })}</span>
          </span>
          <span className="srow-body"><span className="srow-title">{t`Rest day`}</span></span>
        </button>
      </div>
    )
  }
  return (
    <div ref={ref} className={`srow ${state}${stretch ? ' stretch' : ''}${expanded ? ' open' : ''}`} data-changed={s.change ? 'true' : undefined}>
      <button className="srow-main" onClick={onToggle} aria-expanded={expanded}>
        <span className="srow-date">
          <span className="dow">{fmtDay(s.date, { weekday: 'short' })}</span>
          <span className="dnum num">{fmtDay(s.date, { day: 'numeric' })}</span>
        </span>
        <span className="srow-body">
          <span className="srow-title">{focusLabel(s.focus)}{s.ad_hoc && <span className="pill"><Trans>Extra</Trans></span>}{tag && <span className="pill changed" data-testid="changed-pill">{tag}</span>}</span>
          <span className="srow-sub">{from
            ? viaLine(from)
            : stretch
              ? <>{plural(main.length, { one: '# stretch', other: '# stretches' })}{s.estimated_minutes ? ` · ${t`~${s.estimated_minutes} min`}` : ''}</>
              : <>{plural(main.length, { one: '# exercise', other: '# exercises' })} · {plural(setCount, { one: '# set', other: '# sets' })}</>}</span>
        </span>
        {label && <span className={`status ${state}`}>{state === 'done' && <Icon name="check" size={14} />}{label}</span>}
      </button>
      {expanded && (
        <div className="srow-detail">
          <ExerciseList session={s} onOpen={onOpen} />
          <div className={startable ? 'row-end upnext-actions' : 'row-end'}>
            <button className="icon-btn bordered" onClick={onMenu} aria-label={t`Workout actions`}><Icon name="more" /></button>
            {startable && (
              <button className="btn primary" onClick={onStart}>{savedWorkout(s.id)
                ? t({ context: 'workout card button', message: 'Resume workout' })
                : t({ context: 'workout card button', message: 'Start workout' })}</button>
            )}
            {!startable && s.status !== 'skipped' && (
              <button className={`btn ${s.status === 'done' ? 'secondary' : 'primary'}`} onClick={onLog}>
                {s.status === 'done' ? t`Edit log` : t`Log`}
              </button>
            )}
          </div>
          {startable && <button className="why-link log-after" onClick={onLog}>{alreadyDone()}</button>}
        </div>
      )}
    </div>
  )
}
