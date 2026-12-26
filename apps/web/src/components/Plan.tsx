import { useEffect, useRef, useState } from 'react'
import { revealSoon, useRevealOnOpen } from '../lib/reveal'
import { adaptApply, adaptPreview, addEvent, deleteEvent, undoChange } from '../api'
import { Peak, type Camp } from './Peak'
import { Ridge } from './Ridge'
import { SummitSheet, WeekMarkSheet } from './SummitSheet'
import { NextPlan } from './NextPlan'
import { planOver, planProgress, toTheTop } from '../lib/climb'
import { useFeature, useFeatureState } from '../lib/features'
import { useStore } from '../store'
import type { Activity, AdaptPreview, Plan as PlanDoc, PlannedEvent, Session } from '../types'
import { addDays, afterWorkout, allSessions, allWeeks, currentWeek, findSession, focusLabel, fmtDay, isMobility, isOpen, isRoutine, isWalk, isoDay, planWeeks, weekLabel, walkMinutes, weekMonday, weekStart } from '../lib/plan'
import { EventRow, EventSheet, eventName, isDayRecord, eventWhen, takeAwayRequest } from './EventCards'
import type { AwayRequest } from './EventCards'
import { errMsg } from '../lib/sessionOps'
import { ForecastCard } from './Forecast'
import { ExerciseList } from './Today'
import { alreadyDone, LogSheet, SessionMenu, WorkoutSheet } from './SessionSheets'
import { begun } from './LiveWorkout'
import { ActionSheet } from './ui/Sheet'
import { Icon } from './ui/Icon'
import { WhySheet } from './WhySheet'
import { KeepSheet, LifeCard, useLifeActions } from './LifeCard'
import { NoveltyCard } from './NoveltyCard'
import { WalkSheet, WalkWeek } from './Walks'
import { ActivityRow, ActivitySheet, countedFrom, usePlanActivities, viaLine } from './Activities'
import { plural, t } from '@lingui/core/macro'
import { Trans } from '@lingui/react/macro'

/** What a progress review changed: one line per kind of change, and the exercises' names (each
 *  once, however many workouts have it) one tap away. */
function ReviewChanges({ plan, preview, undone, saved }: { plan: PlanDoc; preview: AdaptPreview; undone: boolean; saved: boolean }) {
  const [open, setOpen] = useState(false)
  if (undone) return <p><Trans>Your plan is back as it was.</Trans></p>
  const ops = preview.ops as { prescription_id?: string; sets_delta?: number }[]
  const workouts = allSessions(plan).filter((s) => s.prescriptions.some((p) => ops.some((op) => op.prescription_id === p.id)))
  // Each exercise with its new number of sets, when it's the same in every workout.
  const exercises = (more: boolean) => {
    const ids = new Set(ops.filter((op) => ((op.sets_delta ?? 0) > 0) === more).map((op) => op.prescription_id))
    const sets = new Map<string, Set<number>>()
    for (const p of workouts.flatMap((s) => s.prescriptions)) if (ids.has(p.id)) sets.set(p.display_name, (sets.get(p.display_name) ?? new Set()).add(p.sets))
    return [...sets].map(([name, n]) => ({ name, sets: n.size === 1 ? [...n][0] : null }))
  }
  const from = workouts.length ? fmtDay(workouts.map((s) => s.date).sort()[0]) : ''
  const groups = [{ title: t`One more set`, list: exercises(true) }, { title: t`One set fewer`, list: exercises(false) }].filter((g) => g.list.length)
  return (
    <>
      <p className="review-lines">{preview.rationale}</p>
      {preview.adjusted && <p className="sub" data-testid="adapt-adjusted">{preview.adjusted}</p>}
      {/* A change to one exercise names it in its line. */}
      {groups.some((g) => g.list.length > 1) && (
        <button type="button" className="diff-more" aria-expanded={open} onClick={(e) => { if (!open) revealSoon(e.currentTarget.closest('.card')); setOpen(!open) }}>
          {open ? t`Hide the exercises` : t`See the exercises`}
          <Icon name="down" size={14} className={open ? 'flip' : undefined} />
        </button>
      )}
      {open && groups.map(({ title, list }) => (
        <div key={title} className="review-group">
          <h4>{title}</h4>
          <ul>
            {list.map(({ name, sets }) => (
              <li key={name}><span>{name}</span>{sets !== null && <span className="num">{plural(sets, { one: 'now # set', other: 'now # sets' })}</span>}</li>
            ))}
          </ul>
        </div>
      ))}
      {saved && <p className="ok-text"><Icon name="check" size={14} /> <Trans>Plan updated from {from}</Trans></p>}
    </>
  )
}

export function Plan() {
  const { plan, planLoaded, offline, replacePlan, toast, setTab, setCoachDraft, syncJob, startSync, integrations, watchWeek, live, setLive } = useStore()
  const mountain = useFeatureState('new_look')
  // The review comes by itself, with how far they've come (ProgressMoment.tsx).
  const reviewsItself = useFeature('progress_moment')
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
  const [planMenu, setPlanMenu] = useState(false)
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
    const w = allWeeks(plan).find((x) => [...x.week.sessions, ...(x.week.mobility ?? []), ...(x.week.walks ?? [])].some((y) => y.id === s.id))
    if (w) setOpen((o) => new Set(o).add(w.ordinal))
    setDetailFor(s)
  }, [linked, plan])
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
  const over = planOver(plan, today)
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
  const outside = activities.filter((a) => !a.session_id || !findSession(plan, a.session_id))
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

  // The switch isn't known yet (first time on this device): neither look flashes first.
  if (mountain === undefined) return <div className="screen" aria-busy="true"><header className="screen-head"><h1><Trans>Plan</Trans></h1></header></div>

  // Each week a camp on the way up, as high as its last workout; the last week's is the top.
  const climb = planProgress(plan)
  const climbDone = climb.done
  const ownWeeks = planWeeks(plan)
  const camps: Camp[] = ownWeeks.map(({ week, ordinal }, i) => {
    const monday = weekMonday(week)
    const near = monday && Math.abs(new Date(monday).getTime() - new Date(thisMonday).getTime()) < 8 * 86_400_000
    const last = i === ownWeeks.length - 1
    return {
      at: climb.total ? climb.byWeek[i] / climb.total : 0,
      // The flag's date is the day of the last workout.
      name: !monday ? t`Week ${i + 1}` : near ? weekLabel(monday, today)
        : fmtDay((last && toTheTop(plan).lastDay) || monday, { day: 'numeric', month: 'short' }),
      passed: week.sessions.some((x) => x.status === 'done') && week.sessions.every((x) => !isOpen(x)),
      now: cw?.ordinal === ordinal,
      onOpen: () => (last ? setSummit(true) : setWeekMark(i)),
    }
  })

  const why = blockWhy.length > 0 && <button className="why-link" onClick={() => setPlanWhy(true)}><Trans>Why this plan?</Trans></button>
  const more = !offline && (
    <button className="icon-btn bordered" onClick={() => setPlanMenu(true)} aria-label={t`Plan actions`} disabled={!!busy}>
      {busy ? <span className="spinner" /> : <Icon name="more" />}
    </button>
  )

  // Everything under the climb.
  const rest = (
    <>
      {over && <NextPlan plan={plan} />}
      {summit && <SummitSheet plan={plan} onClose={() => setSummit(false)} onWeek={goToWeek} />}
      {weekMark !== null && <WeekMarkSheet plan={plan} index={weekMark} onClose={() => setWeekMark(null)} onWeek={goToWeek} />}

      {offline && <div className="notice"><Trans>Offline. Showing the saved plan; logs are queued.</Trans></div>}

      <LifeCard />

      <NoveltyCard plan={plan} />

      {adapt && (
        <section className="card" ref={revealSoon} data-testid="progress-review">
          <div className="card-head">
            <h3><Trans>Progress review</Trans></h3>
            {adapt.version !== null && !adapt.undone && plan.version === adapt.version && (
              <button className="btn ghost small" disabled={busy === 'undo'} onClick={() => void run('undo', async () => {
                replacePlan(await undoChange(planId, adapt.version))
                setAdapt({ ...adapt, undone: true })
              })}><Trans>Undo</Trans></button>
            )}
          </div>
          {adapt.preview.blocked_why ? <p data-testid="adapt-blocked">{adapt.preview.blocked_why}</p> : (
            <ReviewChanges plan={plan} preview={adapt.preview} undone={!!adapt.undone} saved={adapt.version !== null} />
          )}
          <div className="row-end">
            <button className="btn ghost" onClick={() => setAdapt(null)}><Trans>Close</Trans></button>
          </div>
        </section>
      )}

      <ForecastCard planId={planId} version={plan.version} week={cw && !cw.extra ? cw.week.index : null} />

      {weeks.map(({ week, ordinal, extra }) => {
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
                {isCur && !over && monday !== thisMonday && <span className="pill accent"><Trans>Now</Trans></span>}
                {week.is_deload && <span className="pill"><Trans>Lighter week</Trans></span>}
                {/* Before the plan's own weeks: not one of the workouts counted at the top. */}
                {mountain && extra && <span className="pill"><Trans>Before week 1</Trans></span>}
              </span>
              <span className="week-meta num">{plural(week.sessions.filter((x) => x.status !== 'skipped').length, { one: `${wDone} of # workout`, other: `${wDone} of # workouts` })}</span>
              <Icon name="down" className={`caret${isOpenW ? ' up' : ''}`} />
            </button>
            {isOpenW && (
              <div className="sessions">
                {monday && <WalkWeek plan={plan} week={week} activities={activities} monday={monday} />}
                {[
                  ...[...week.sessions, ...(week.mobility ?? []), ...(week.walks ?? [])].map((s) => ({ date: s.date, s, e: null as PlannedEvent | null, a: null as Activity | null })),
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
                    onToggle={() => (isWalk(s) ? setDetailFor(s) : setExpanded((x) => (x === s.id ? null : s.id)))}
                    onLog={() => setLogFor(s)}
                    onStart={() => setLive({ session: s, shown: true })}
                    onMenu={() => setMenuFor(s)}
                    onOpen={() => setDetailFor(s)}
                  />
                ))}
              </div>
            )}
          </section>
        )
      })}
    </>
  )

  return (
    <div className="screen">
      {mountain ? (
        <>
          <Peak
            climbed={climb.total ? climb.done / climb.total : 0}
            camps={camps}
            label={over ? null : t`You are here`}
            onFlag={() => setSummit(true)}
            covered={!!live?.shown}
            head={<><h1 className="eyebrow"><Trans>Plan</Trans></h1>{more}</>}
          >
            <h2 className="peak-title">{plan.title}</h2>
            <div className="peak-line"><p>{over ? plural(done, { one: '# workout done', other: '# workouts done' }) : plural(climb.total, { one: `${climbDone} of # workout done`, other: `${climbDone} of # workouts done` })}</p>{why}</div>
          </Peak>
          <div className="peak-sheet">{rest}</div>
        </>
      ) : (
        <>
          <header className="screen-head row">
            <div className="grow">
              <h1><Trans>Plan</Trans></h1>
              <p className="sub">{plan.title} · {over ? plural(done, { one: '# workout done', other: '# workouts done' })
                : <><span className="num">{done}/{sessions.filter((s) => s.status !== 'skipped').length}</span> <Trans>workouts</Trans></>}</p>
              {why}
            </div>
            {more}
          </header>
          <Ridge plan={plan} today={today} onWeek={goToWeek} onSummit={() => setSummit(true)} onWeekMark={setWeekMark} />
          {rest}
        </>
      )}

      {planMenu && (
        <ActionSheet
          title={t`Plan`}
          onClose={() => setPlanMenu(false)}
          actions={[
            { label: t`Away or busy`, keepOpen: true, onClick: () => { setPlanMenu(false); setFromMenu(true); setEventSheet(true) } },
            ...(life.on && !life.keeping ? [{ label: t`Busy for a few weeks`, keepOpen: true, onClick: () => { setPlanMenu(false); life.openKeep() } }] : []),
            ...(life.on && !life.sick ? [{ label: t`I'm sick`, onClick: () => void life.sayingSick() }] : []),
            ...(reviewsItself ? [] : [{ label: t`Review my progress`, onClick: review }]),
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
            // The coach writes the weeks in the background; a notice comes when it's done.
            watchWeek()
            return t`On it: your plan updates in a moment.`
          })}
        />
      )}
      {eventMenu && (
        <ActionSheet
          title={`${eventName(eventMenu)} · ${eventWhen(eventMenu)}`}
          onClose={() => setEventMenu(null)}
          actions={[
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
          from={counted.get(menuFor.id)}
          onClose={() => setMenuFor(null)}
          onLog={() => { const s = menuFor; setMenuFor(null); setLogFor(s) }}
          onDetails={() => { const s = menuFor; setMenuFor(null); setDetailFor(s) }}
        />
      )}
      {detailFor && isWalk(detailFor) && <WalkSheet session={findSession(plan, detailFor.id) ?? detailFor} from={countedFrom(activities).get(detailFor.id)} onClose={() => setDetailFor(null)} />}
      {detailFor && !isWalk(detailFor) && (
        <WorkoutSheet
          session={detailFor}
          onClose={() => setDetailFor(null)}
          onLog={() => { const s = detailFor; setDetailFor(null); setLogFor(s) }}
          onStart={(s) => { setDetailFor(null); setLive({ session: s, shown: true }) }}
        />
      )}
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
  const walk = isWalk(s)
  const stretch = isMobility(s) || walk
  // A stretching workout or a walk left undone is no miss: it just passes.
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
  if (s.status === 'skipped' && s.date >= today && !walk) {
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
      <button className="srow-main" onClick={onToggle} aria-expanded={walk ? undefined : expanded}>
        <span className="srow-date">
          <span className="dow">{fmtDay(s.date, { weekday: 'short' })}</span>
          <span className="dnum num">{fmtDay(s.date, { day: 'numeric' })}</span>
        </span>
        <span className="srow-body">
          <span className="srow-title">{focusLabel(s.focus)}{s.ad_hoc && <span className="pill"><Trans>Before week 1</Trans></span>}{tag && <span className="pill changed" data-testid="changed-pill">{tag}</span>}</span>
          <span className="srow-sub">{from
            ? viaLine(from)
            : walk
              ? t`${walkMinutes(s)} min`
            : stretch
              ? <>{plural(main.length, { one: '# stretch', other: '# stretches' })}{s.estimated_minutes ? ` · ${t`~${s.estimated_minutes} min`}` : ''}</>
              : <>{plural(main.length, { one: '# exercise', other: '# exercises' })} · {isRoutine(s) ? t`~${s.estimated_minutes ?? 0} min` : plural(setCount, { one: '# set', other: '# sets' })}</>}</span>
        </span>
        {label && <span className={`status ${state}`}>{state === 'done' && <Icon name="check" size={14} />}{label}</span>}
      </button>
      {expanded && (
        <div className="srow-detail">
          <ExerciseList session={s} onOpen={onOpen} />
          <div className={startable ? 'row-end upnext-actions' : 'row-end'}>
            <button className="icon-btn bordered" onClick={onMenu} aria-label={t`Workout actions`}><Icon name="more" /></button>
            {startable && (
              <button className="btn primary" onClick={onStart}>{begun(s)
                ? t({ context: 'workout card button', message: 'Resume workout' })
                : t({ context: 'workout card button', message: 'Start workout' })}</button>
            )}
            {!startable && s.status !== 'skipped' && !isRoutine(s) && (
              <button className={`btn ${s.status === 'done' ? 'secondary' : 'primary'}`} onClick={onLog}>
                {s.status === 'done' ? t`Edit log` : t`Log`}
              </button>
            )}
          </div>
          {startable && !begun(s) && !isRoutine(s) && <button className="why-link log-after" onClick={onLog}>{alreadyDone()}</button>}
        </div>
      )}
    </div>
  )
}
