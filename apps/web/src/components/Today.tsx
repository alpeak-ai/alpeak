import { formatNumber, i18n, intlLocale } from '../i18n'
import { PushAsk } from './PushAsk'
import { CalendarAsk } from './CalendarAsk'
import { WhatsNew } from './WhatsNew'
import { Fragment, useCallback, useEffect, useRef, useState } from 'react'
import type { KeyboardEvent, ReactElement, ReactNode } from 'react'
import { deleteEvent, getHistoryNote, getStoreNotes, redoChange, setSessionStatus, getSyncedSleep, markHistoryNoteSeen, saveReadiness, undoChange } from '../api'
import { trialNudge } from '../lib/membership'
import { planOver, planProgress } from '../lib/climb'
import { useFeatureState } from '../lib/features'
import { NextPlan } from './NextPlan'
import { ComingNext } from './ComingNext'
import { Peak } from './Peak'
import { BodySpots } from './BodySpots'
import { useMembership } from './Membership'
import { syncQueue } from '../offlineQueue'
import { UpdateReady, useUpdateReady } from './UpdateReady'
import { onStoreUpdate, openStore, type StoreUpdate } from '../liveUpdate'
import { isNative, nativePlatform } from '../native'
import { useStore } from '../store'
import type { Activity, Plan, PlannedEvent, Session } from '../types'
import { WalkCard, WalkSheet, WalkWeek } from './Walks'
import { ActivitySheet, activityMeta, activityTitle, countedFrom, usePlanActivities, viaLine } from './Activities'
import {
  afterWorkout, allSessions, allWeeks, addDays, currentWeek, findSession, focusLabel, fmtDay, isMobility, isOpen, isRoutine, isRoutinePlan, isWalk, walkMinutes, walkSessions, weekMonday, isoDay, mobilitySessions,
  actualScheme, lastActual, lastLoadFor, missedToPickUp, nextSession, fmtWork, relDay, scheme, steadyTime, todaySession, weekCounts, weekStart,
} from '../lib/plan'
import { muscleName } from '../lib/muscles'
import { errMsg } from '../lib/sessionOps'
import { syncFailureReason } from '../lib/integrations'
import { LogSheet, SessionMenu, alreadyDone, WorkoutSheet, canDoToday, needsWeight, useMoveWorkout } from './SessionSheets'
import { useAsks } from '../lib/asks'
import { begun, startWords } from './LiveWorkout'
import { KnownWeightsSheet } from './KnownWeights'
import { Icon } from './ui/Icon'
import { Sheet } from './ui/Sheet'
import { atAGym, eventCovers, eventMeta, eventName, isDayRecord, openAwaySheet, takeDayRequest } from './EventCards'
import { GymsNearMe } from './TravelGyms'
import { ProgressLink } from './Progress'
import { MakeItYours } from './MakeItYours'
import { LifeCard, WelcomeBack, isSick, useLifeActions, useWelcomeBack } from './LifeCard'
import { msg, plural, t } from '@lingui/core/macro'
import { Trans } from '@lingui/react/macro'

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
        <p className="hero-label"><Trans>No plan yet</Trans></p>
        <h2 className="hero-title"><Trans>Finish setting up</Trans></h2>
        <p className="muted">{left ? t`All answered. Check it and build your plan.` : t`${answered} of ${total} answered`}</p>
        <div className="resume-progress" aria-hidden="true"><span style={{ width: `${Math.round((Math.min(answered, total) / total) * 100)}%` }} /></div>
        <button className="btn primary block" onClick={onOpen}><Trans>Continue</Trans></button>
      </section>
    )
  }
  return (
    <section className="card hero">
      <p className="hero-label"><Trans>No plan yet</Trans></p>
      <h2 className="hero-title"><Trans>Let's set up your training</Trans></h2>
      <p className="muted"><Trans>A few quick questions, mostly taps. About two minutes.</Trans></p>
      <button className="btn primary block" onClick={onOpen}><Trans>Start with the coach</Trans></button>
    </section>
  )
}

export function Today() {
  const { plan, planLoaded, trainedBefore, setTab, setCoachDraft, setCoachStarter, live, setLive } = useStore()
  // The mountain over the screen, or the plain cards; undefined until the switch is known.
  const mountain = useFeatureState('new_look')
  const today = isoDay()
  const [logFor, setLogFor] = useState<Session | null>(null)
  const [menuFor, setMenuFor] = useState<Session | null>(null)
  const [detailFor, setDetailFor] = useState<Session | null>(null)
  const [dayFor, setDayFor] = useState<string | null>(null)
  // A day asked for from elsewhere (the coach's "See Monday's workout"): opened once the plan is in.
  const [dayAsk, setDayAsk] = useState<string | null>(() => takeDayRequest())
  const [activityFor, setActivityFor] = useState<Activity | null>(null)
  const activities = usePlanActivities(plan)
  // A rough check-in just made today's workout lighter: the card says what changed, with Undo.
  const [eased, setEased] = useState<Eased | null>(null)
  const [calendarSettled, setCalendarSettled] = useState(false)
  const calendarSettledCb = useCallback(() => setCalendarSettled(true), [])
  // Sleep and recovery data ease the workout on their own and say so on its card: the raw
  // baseline numbers leave Today (they stay in Progress and Profile).
  const life = useLifeActions()
  const back = useWelcomeBack()

  const goCoach = (text?: string) => {
    if (text) setCoachDraft(text)
    setTab('coach')
  }

  const dateLine = new Date().toLocaleDateString(intlLocale(), { weekday: 'long', day: 'numeric', month: 'long' })

  if (!plan) {
    return (
      <div className="screen">
        <header className="screen-head">
          <p className="eyebrow">{dateLine}</p>
          <h1><Trans>Today</Trans></h1>
        </header>
        {!planLoaded ? (
          <div className="card skeleton" style={{ height: 180 }} />
        ) : (
          <SetupCard onOpen={() => goCoach()} />
        )}
        <Attention />
      </div>
    )
  }

  const sessions = allSessions(plan)
  // Short stretching workouts on rest days: shown and logged like workouts, never counted as one.
  const stretches = mobilitySessions(plan).filter((s) => s.status !== 'skipped' || s.date >= today)
  const stretchToday = stretches.find((s) => s.date === today && s.status !== 'skipped') ?? null
  // Brisk walks between the workouts, the same way (switch walks).
  const walks = walkSessions(plan).filter((s) => s.status !== 'skipped' || s.date >= today)
  const walkToday = walks.find((s) => s.date === today && s.status !== 'skipped') ?? null
  const onDay = (d: string) => [...sessions, ...stretches, ...walks].filter((s) => s.date === d)
  const cw = currentWeek(plan, today)
  const ts = todaySession(plan, today)
  const next = nextSession(plan, today)
  const pickUp = missedToPickUp(plan, today)
  const over = planOver(plan, today)

  // Imported workouts the plan didn't count as one of its own: a mark on their day.
  const outside = activities.filter((a) => !a.session_id || !findSession(plan, a.session_id))

  // A tapped day: its one workout opens directly; otherwise the day sheet lists what's
  // on it, or offers to plan (or log) one with the coach.
  const openDay = (d: string) => {
    const on = onDay(d)
    if (on.length === 1 && !(plan.events ?? []).some((e) => e.date === d) && !outside.some((a) => a.day === d)) setDetailFor(on[0])
    else setDayFor(d)
  }
  if (dayAsk) {
    setDayAsk(null)
    openDay(dayAsk)
  }

  const sickNow = life.on && isSick(plan)
  // Back after a week or more: picking the plan up comes first, in place of the workout.
  const away = sickNow ? null : back.away
  const paused = sickNow || !!away
  // Nothing logged or skipped yet, in this plan or an earlier one: they're new here, and
  // the plan's first workout leads the screen.
  const started = trainedBefore || sessions.some((s) => s.status === 'done' || s.status === 'skipped')
  // Telling the coach more leads a new plan's first day; from the next day the week comes
  // first and the card waits under it, until the first workout is done.
  const firstDay = sessions.map((s) => s.date).sort()[0]
  const yours = !started && !paused && !isRoutinePlan(plan) && <MakeItYours onStarter={(text) => { setCoachStarter(text); setTab('coach') }} />
  const yoursFirst = !firstDay || today <= firstDay
  const upNext = (
    <UpNext
      today={ts}
      next={next}
      pickUp={pickUp}
      first={!started}
      eased={eased}
      onPeak={mountain}
      counted={countedFrom(activities)}
      onUndone={() => setEased(null)}
      onRestored={setEased}
      onLog={(s) => setLogFor(s)}
      onStart={(s) => setLive({ session: s, shown: true })}
      onMenu={(s) => setMenuFor(s)}
      onOpen={(s) => setDetailFor(s)}
    />
  )

  const lighterWeek = !!cw?.week.is_deload && !over && !paused && <p className="sub"><Trans>Lighter week: fewer sets, fresher by next week.</Trans></p>
  // The switch isn't known yet (first time on this device): neither look flashes first.
  if (mountain === undefined) return <div className="screen" aria-busy="true" />

  const climb = planProgress(plan)
  const climbing = !paused && !over
  const onClimb = !!ts && isOpen(ts) && climb.open.includes(ts.id)
  const { done, total: planned } = climb
  const workout = done + 1
  const place = !climbing ? null : onClimb ? t`Workout ${workout} of ${planned}` : done > 0 ? t`${done} of ${planned} done` : null

  // Everything under the workout.
  const rest = (
    <>
      <Attention />

      {/* What matters today, first: the workout, then how they feel (a rough day eases it). */}

      {/* Sick: getting better comes first, in place of the workout (app/coach/life_stretch.py). */}
      {sickNow ? <LifeCard /> : away ? <WelcomeBack away={away} onKeepDates={back.keepDates} /> : !mountain && upNext}
      {over && !sickNow && <NextPlan plan={plan} />}
      {!paused && <ComingNext plan={plan} />}
      {!sickNow && <LifeCard />}

      {ts && isOpen(ts) && !paused && <GymsNearMe trip={(plan.events ?? []).find((e) => atAGym(e) && eventCovers(e, today))} onOpen={() => setDayFor(today)} />}

      <HistoryNote />

      {stretchToday && !paused && (
        <StretchCard session={stretchToday} onOpen={setDetailFor} onStart={(s) => setLive({ session: s, shown: true })} onMenu={setMenuFor} />
      )}

      {walkToday && !paused && <WalkCard session={walkToday} from={countedFrom(activities).get(walkToday.id)} onOpen={setDetailFor} />}

      {!(ts && ts.status === 'done') && !paused && !isRoutinePlan(plan) && <Readiness onEased={setEased} />}

      {/* Once, with a plan: may the coach plan around their calendar? One ask at a time,
          so the notifications one waits for this card to go. */}
      <CalendarAsk onSettled={calendarSettledCb} />

      {/* After the first workout, once: may the coach tell them when it changes their week? */}
      {started && calendarSettled && <PushAsk />}

      {/* A new feature an admin announced, once (a sheet, the next time they open the app). */}
      <WhatsNew />

      {/* A new plan: telling the coach more is what makes it theirs (it was the step
          before Build, which is gone: the plan is built when setup ends). */}
      {yoursFirst && yours}

      {/* The week, and one line into Progress: everything else (sets per muscle, watch
          numbers, every lift) is one tap away. The main exercises' targets live on Plan;
          the last workout is a tap on its day. */}
      <WeekCard sessions={sessions} stretches={[...stretches, ...walks]} events={plan.events ?? []} today={today} onDay={openDay} active={new Set(outside.map((a) => a.day))}>
        <WalkWeek plan={plan} activities={activities} monday={shownWeek(sessions, today).start}
          week={allWeeks(plan).find((w) => weekMonday(w.week) === shownWeek(sessions, today).start)?.week} />
        <ProgressLink version={plan.version} thisWeek={weekCounts(sessions, weekStart(today))}>
          {cw && <VolumeCard weekIndex={cw.week.index} upcoming={cw.week.sessions.length > 0 && weekStart(cw.week.sessions.map((s) => s.date).sort()[0]) > weekStart(today)} />}
        </ProgressLink>
      </WeekCard>

      {!yoursFirst && yours}
    </>
  )

  return (
    <div className="screen">
      {mountain ? (
        <>
          <Peak
            climbed={climb.total ? climb.done / climb.total : 0}
            label={place}
            onLabel={() => setTab('plan')}
            covered={!!live?.shown}
            head={<><p className="eyebrow">{dateLine}</p><h1 className="sr-only"><Trans>Today</Trans></h1></>}
          >
            {lighterWeek}
            {!paused && upNext}
          </Peak>
          <div className="peak-sheet">{rest}</div>
        </>
      ) : (
        <>
          <header className="screen-head">
            <p className="eyebrow">{dateLine}</p>
            <h1><Trans>Today</Trans></h1>
            {lighterWeek}
          </header>
          {rest}
        </>
      )}

      {dayFor && (
        <DaySheet
          day={dayFor}
          today={today}
          sessions={onDay(dayFor)}
          events={(plan.events ?? []).filter((e) => eventCovers(e, dayFor))}
          activities={outside.filter((a) => a.day === dayFor)}
          onActivity={(a) => { setDayFor(null); setActivityFor(a) }}
          onClose={() => setDayFor(null)}
          onOpen={(s) => { setDayFor(null); setDetailFor(s) }}
          onAsk={(text) => { setDayFor(null); goCoach(text) }}
          onAway={(d) => { setDayFor(null); openAwaySheet(d); setTab('plan') }}
        />
      )}
      {activityFor && (
        <ActivitySheet a={activityFor} sessions={sessions} onClose={() => setActivityFor(null)}
          onAsk={(text) => { setActivityFor(null); goCoach(text) }} />
      )}
      {logFor && <LogSheet session={logFor} onClose={() => setLogFor(null)} />}
      {menuFor && (
        <SessionMenu
          session={menuFor}
          from={countedFrom(activities).get(menuFor.id)}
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

const sumSets = (s: Session) => afterWorkout(s).main.reduce((n, p) => n + p.sets, 0)

function sessionMeta(s: Session): string {
  if (isWalk(s)) return t`${walkMinutes(s)} min`
  const n = afterWorkout(s).main.length
  const parts = [isMobility(s) ? plural(n, { one: '# stretch', other: '# stretches' }) : plural(n, { one: '# exercise', other: '# exercises' })]
  const minutes = s.estimated_minutes
  if (minutes) parts.push(t`~${minutes} min`)
  else parts.push(plural(sumSets(s), { one: '# set', other: '# sets' }))
  return parts.join(' · ')
}

/** The next workout in one compact card: today's (to log), else the next one coming up.
 *  The exercise list is one tap away in the workout sheet. */
/** Today's workout as a rough check-in left it (app/coach/readiness_ease.py). */
interface Eased { note: string; planId: string; version: number; at: number }

function UpNext({ today, next, pickUp = null, first = false, eased = null, onPeak = false, counted, onUndone, onRestored, onLog, onStart, onMenu, onOpen }: {
  today: Session | null; next: Session | null
  /** A workout from the last few days that didn't happen, offered for today instead. */
  pickUp?: Session | null
  /** Their first workout ever: "Your first workout: today / tomorrow / Wednesday". */
  first?: boolean
  eased?: Eased | null
  /** Drawn on the mountain (Peak.tsx): the screen already says "Today". */
  onPeak?: boolean
  /** Plan workouts counted from a watch or phone workout, by id. */
  counted?: Map<string, Activity>
  onUndone?: () => void
  /** The toast's Undo took "Do the usual workout instead" back: the changed workout is on again. */
  onRestored?: (e: Eased) => void
  onLog: (s: Session) => void; onStart: (s: Session) => void; onMenu: (s: Session) => void; onOpen: (s: Session) => void
}) {
  const { offline, replacePlan, toast, plan, live } = useStore()
  const planId = plan?.id
  const [weights, setWeights] = useState(false)
  const [moving, setMoving] = useState(false)
  const [undoing, setUndoing] = useState(false)
  const move = useMoveWorkout()
  const asks = useAsks()
  const card = useRef<HTMLElement>(null)
  // The check-in sits below this card: bring the workout into view as it changes.
  useEffect(() => {
    if (eased) card.current?.scrollIntoView?.({ behavior: 'smooth', block: 'center' })
  }, [eased])
  const s = today && today.status !== 'skipped' ? today : pickUp ?? next
  if (!s) return null  // the plan is over: NextPlan says what comes next
  const isToday = s === today
  const done = s.status === 'done'
  const weekday = fmtDay(s.date, { weekday: 'long' })
  const rel = relDay(s.date)
  const tomorrow = s.date === addDays(isoDay(), 1)
  const label = !done && begun(s) ? t({ context: 'workout started, not finished', message: 'In progress' })
    : s === pickUp ? (s.date === addDays(isoDay(), -1) ? t`Yesterday's workout` : t`${weekday}'s workout`)
    : first && !done
    ? (isToday ? t`Your first workout: today` : tomorrow ? t`Your first workout: tomorrow` : t`Your first workout: ${weekday}`)
    : isToday ? (done ? t`Done today` : t`Today`) : t`Next · ${rel}`
  const plainToday = isToday && !done && !first && !begun(s)
  const focus = focusLabel(s.focus)
  const loggedCount = s.prescriptions.filter((p) => p.actuals.length).length
  const via = loggedCount === 0 ? counted?.get(s.id) : undefined
  const logged = isRoutine(s) ? sessionMeta(s).split(' · ')[0] : via ? viaLine(via) : onPeak && loggedCount === 0 ? null
    : plural(loggedCount, { one: '# exercise logged', other: '# exercises logged' })
  // Eased on its own by last night's sleep and recovery data (app/coach/recovery_ease.py):
  // the same line and Undo as a rough check-in's.
  const fromData = isToday && !done && planId ? recoveryEased(s, planId) : null
  const lighter = eased && isToday && !done ? eased : fromData
  const undo = (e: Eased) => {
    setUndoing(true)
    undoChange(e.planId, e.version)
      .then((p) => {
        replacePlan(p)
        onUndone?.()
        toast(t`Keeping your usual workout`, 'ok', {
          label: t`Undo`,
          run: () => void redoChange(e.planId)
            .then((back) => { replacePlan(back); onRestored?.({ ...e, version: back.version, at: Date.now() }) })
            .catch((err: unknown) => toast(errMsg(err), 'error')),
        })
      })
      .catch((err) => toast(errMsg(err), 'error'))
      .finally(() => setUndoing(false))
  }
  return (
    <section ref={card} key={lighter?.at} className={`card upnext${isToday && !done ? ' live' : ''}${done ? ' done' : ''}${lighter ? ' reshaped' : ''}`}>
      <div className="upnext-row">
        <button className="upnext-main" onClick={() => onOpen(s)} aria-label={t`${focus} details`}>
          <p className="hero-label">{!(onPeak && plainToday) && label}{s === pickUp && <span className="pill"><Trans>Missed</Trans></span>}{s.status === 'synced' && <span className="pill"><Trans>Sent</Trans></span>}</p>
          <h2 className="upnext-title">{onPeak && done ? t`Nice work` : focus}</h2>
          <p className="muted upnext-meta">
            {onPeak && done ? [focus, logged].filter(Boolean).join(' · ') : done ? logged : sessionMeta(s)}
            {offline && isToday && !done ? t` · offline, logs will sync` : ''}
            {onPeak && isToday && !done && <Icon name="chevron" size={18} />}
          </p>
          {s.load_note && !done && <p className="muted small-note">{s.load_note}</p>}
          {!done && afterSport(s) && <p className="muted small-note">{afterSport(s)}</p>}
          {!done && afterSick(s) && <p className="muted small-note" data-testid="after-sick">{afterSick(s)}</p>}
        </button>
        <button className="icon-btn" onClick={() => onMenu(s)} aria-label={t`Workout actions`}><Icon name="more" /></button>
      </div>
      {lighter && (
        <p className="eased-note" data-testid="eased-note">
          <span>{lighter.note}</span>
          <button className="link" disabled={undoing} onClick={() => undo(lighter)}><Trans>Do the usual workout instead</Trans></button>
        </p>
      )}
      {/* Only when the card can't already say what to lift: a first-guess weight is in
          every row of the workout, and the first set corrects it. */}
      {first && !done && !offline && s.prescriptions.some((p) => needsWeight(p) && p.guess_kg == null) && (
        <button className="why-link" onClick={() => setWeights(true)}>{t`Set starting weights`}</button>
      )}
      {weights && <KnownWeightsSheet onClose={() => setWeights(false)} />}
      <div className="row-end upnext-actions">
        {isToday && !done ? (
          <>
            <button className="btn primary" onClick={() => onStart(s)}>{startWords(s, live)}</button>
          </>
        ) : (
          <>
            <button className="btn secondary" onClick={() => onOpen(s)}><Trans>Details</Trans></button>
            {/* Done with nothing said about how it felt (the watch recorded it, or "done as
                prescribed"): asked here, in the same review as a log after the fact. */}
            {isToday && !isRoutine(s) && (done && asks && !s.prescriptions.some((p) => p.actuals.some((x) => x.rpe != null || x.skipped_sets))
              ? <button className="btn primary" onClick={() => onLog(s)}>{t({ context: 'workout card button', message: 'How did it feel?' })}</button>
              : <button className="btn secondary" onClick={() => onLog(s)}>{t({ context: 'workout card button', message: 'Edit log' })}</button>)}
            {!isToday && (canDoToday(s, offline) || (s === pickUp && !offline)) && (
              <button className="btn primary" disabled={moving} onClick={() => { setMoving(true); void move(s, isoDay()).finally(() => setMoving(false)) }}>
                {moving ? t`Moving…` : t`Do it today`}
              </button>
            )}
          </>
        )}
      </div>
      {/* Trained already (without the app): log it after the fact. One main action on the
          card; this one is a link under it, so it never reads as a second way to start. */}
      {isToday && !done && !begun(s) && !isRoutine(s) && <button className="why-link log-after" onClick={() => onLog(s)}>{alreadyDone()}</button>}
    </section>
  )
}

/** Today's short stretching workout (rule mobility.stretches.v1), under the workout card:
 *  its own small card, so a rest day still has something to do, and never a "missed" one. */
function StretchCard({ session: s, onOpen, onStart, onMenu }: {
  session: Session; onOpen: (s: Session) => void; onStart: (s: Session) => void; onMenu: (s: Session) => void
}) {
  const done = s.status === 'done'
  const focus = focusLabel(s.focus)
  const n = s.prescriptions.length
  const meta = [s.estimated_minutes ? t`~${s.estimated_minutes} min` : null, plural(n, { one: '# stretch', other: '# stretches' })].filter(Boolean).join(' · ')
  return (
    <section className={`card upnext stretch${done ? ' done' : ''}`} data-testid="stretch-card">
      <div className="upnext-row">
        <button className="upnext-main" onClick={() => onOpen(s)} aria-label={t`${focus} details`}>
          <p className="hero-label">{done ? t`Done today` : t`Today`}</p>
          <h3 className="upnext-title">{focus}</h3>
          <p className="muted">{meta}</p>
        </button>
        <button className="icon-btn" onClick={() => onMenu(s)} aria-label={t`Workout actions`}><Icon name="more" /></button>
      </div>
      {!done && (
        <div className="row-end upnext-actions">
          <button className="btn primary" onClick={() => onStart(s)}>{begun(s)
            ? t({ context: 'workout card button', message: 'Resume' })
            : t({ context: 'workout card button', message: 'Start' })}</button>
        </div>
      )}
    </section>
  )
}

/** One day from the week strip: its workouts and events, or a way to add one. */
function DaySheet({ day, today, sessions: all, events, activities = [], onActivity, onClose, onOpen, onAsk, onAway }: {
  day: string; today: string; sessions: Session[]; events: PlannedEvent[]
  activities?: Activity[]; onActivity?: (a: Activity) => void
  onClose: () => void; onOpen: (s: Session) => void; onAsk: (text: string) => void
  /** Away or busy from this day: the Plan's sheet, on Away, starting that day. */
  onAway?: (day: string) => void
}) {
  const { plan, replacePlan, reloadPlan, toast, watchWeek } = useStore()
  const life = useLifeActions()
  const long = fmtDay(day, { weekday: 'long', day: 'numeric', month: 'long' })
  const past = day < today
  const isToday = day === today
  // What this day is (can't train, other equipment, less time), said first and plainly.
  const record = events.find((e) => isDayRecord(e))
  const sports = events.filter((e) => !isDayRecord(e))
  const off = !!record?.unavailable
  // Ahead, a skipped workout isn't shown: the day is a rest day, and it can come back.
  const sessions = past ? all : all.filter((s) => s.status !== 'skipped')
  const dropped = past || off ? [] : all.filter((s) => s.status === 'skipped')
  // Where this day's workout went, when it was moved for it.
  const movedAway = off && plan ? findMovedFrom(plan, day) : []
  // A stretch of days: its button says it removes all of them, not just this one.
  const span = record ? Math.round((Date.parse(record.end_date ?? record.date) - Date.parse(record.date)) / 86400000) + 1 : 1
  const [busy, setBusy] = useState(false)
  const bringBack = async (s: Session) => {
    if (!plan) return
    setBusy(true)
    try {
      await setSessionStatus(plan.id, s.id, 'planned')
      await reloadPlan()
      toast(t`Workout back on ${fmtDay(s.date, { weekday: 'long' })}`)
      onClose()
    } catch (e) {
      toast(errMsg(e))
    } finally {
      setBusy(false)
    }
  }
  const remove = async () => {
    if (!record || !plan) return
    setBusy(true)
    try {
      replacePlan(await deleteEvent(plan.id, record.id))
      watchWeek()
      toast(t`Back to a normal day`)
      onClose()
    } catch (e) {
      toast(errMsg(e))
    } finally {
      setBusy(false)
    }
  }
  return (
    <Sheet title={relDay(day, today) === fmtDay(day) ? long : `${relDay(day, today)} · ${fmtDay(day, { day: 'numeric', month: 'short' })}`} onClose={onClose}>
      {record && (
        <div className={`day-record${off ? ' off' : ''}`} data-testid="day-record">
          <p className="day-record-title">{eventName(record)}{record.end_date && record.end_date > record.date ? ` · ${fmtDay(record.date, { day: 'numeric', month: 'short' })} – ${fmtDay(record.end_date, { day: 'numeric', month: 'short' })}` : ''}</p>
          <p className="muted">{off ? t`No training this day.` : eventMeta(record)}</p>
          {movedAway.map((s) => (
            <button key={s.id} className="link-btn day-record-moved" onClick={() => onOpen(s)}>
              {t`Your ${focusLabel(s.focus)} moved to ${fmtDay(s.date, { weekday: 'long', day: 'numeric', month: 'long' })}.`}
            </button>
          ))}
          {!past && (
            <div className="row-end">
              <button className="btn ghost small" disabled={busy} onClick={() => void remove()}>{off ? (span > 1 ? t`I'm not away after all` : t`I can train after all`) : t`Back to a normal day`}</button>
            </div>
          )}
        </div>
      )}
      {sessions.length === 0 && events.length === 0 && activities.length === 0 && (
        <p className="muted">{past ? t`No workout logged.` : t`Rest day.`}</p>
      )}
      {dropped.length > 0 && (
        <div className="row-end">
          <button className="btn ghost small" disabled={busy} onClick={() => void bringBack(dropped[0])}><Trans>Bring the workout back</Trans></button>
        </div>
      )}
      {(sessions.length > 0 || sports.length > 0 || activities.length > 0) && (
        <div className="action-list">
          {sessions.map((s) => (
            <button key={s.id} className="action-row day-row" onClick={() => onOpen(s)}>
              <span className="grow">
                <span className="need-title">{focusLabel(s.focus)}</span>
                <span className="need-sub">{s.status === 'done' ? t`Done` : s.status === 'skipped' ? t`Skipped` : sessionMeta(s)}</span>
              </span>
              <Icon name="chevron" />
            </button>
          ))}
          {activities.map((a) => (
            <button key={a.id} className="action-row day-row" onClick={() => onActivity?.(a)}>
              <span className="grow">
                <span className="need-title">{activityTitle(a)}</span>
                <span className="need-sub">{activityMeta(a)}</span>
              </span>
              <Icon name="chevron" />
            </button>
          ))}
          {sports.map((e) => (
            <div key={e.id} className="action-row day-row static">
              <span className="grow">
                <span className="need-title">{eventName(e)}</span>
                <span className="need-sub">{eventMeta(e)}</span>
              </span>
            </div>
          ))}
        </div>
      )}
      <div className="day-actions">
        {past ? (
          <button className="btn secondary block" onClick={() => onAsk(isToday ? t`I trained today but it isn't logged. Can you help me log it?` : t`I trained on ${long} but it isn't logged. Can you help me log it?`)}>
            <Trans>Log a workout I did</Trans>
          </button>
        ) : off ? null : (
          <button className="btn secondary block" onClick={() => onAsk(isToday ? t`Can you add a workout today?` : t`Can you add a workout on ${long}?`)}>
            {sessions.length ? t`Add another workout with the coach` : t`Plan a workout with the coach`}
          </button>
        )}
        {!past && onAway && !record && (
          <button className="btn secondary block" onClick={() => onAway(day)}><Trans>Away or busy</Trans></button>
        )}
        {isToday && life.on && !life.sick && (
          <button className="btn secondary block" onClick={() => { void life.sayingSick(); onClose() }}><Trans>I'm sick</Trans></button>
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
        role: 'button', tabIndex: 0, 'aria-label': t`Workout details`, onClick: onOpen,
        onKeyDown: (e: KeyboardEvent) => { if (e.key === 'Enter' || e.key === ' ') { e.preventDefault(); onOpen() } },
      }
    : {}
  return (
    <ul className={`ex-list${onOpen ? ' tappable' : ''}`} {...open}>
      {afterWorkout(session).main.map((p) => {
        const a = lastActual(p)
        const kg = a ? null : p.start_kg ?? (plan ? lastLoadFor(plan, p.display_name, session.date) : null)
        return (
          <li key={p.id} className={p.superset_group ? 'paired' : undefined} title={p.superset_group ? t`Done back to back` : undefined}>
            <span className="ex-stack">
              <span className="ex-name">
                {p.display_name}
                {isNew(plan, p.exercise_id) && <span className="pill new"><Trans>New</Trans></span>}
              </span>
              <span className="ex-sub num">
                {a ? (
                  <span className="ok">{actualScheme(a)}</span>
                ) : (
                  <>
                    {scheme(p)}
                    {kg != null && <> · {formatNumber(kg)} kg</>}
                  </>
                )}
              </span>
            </span>
          </li>
        )
      })}
      {afterWorkout(session).after.map((p) => {
        const a = lastActual(p)
        return (
          <li key={p.id} className="after">
            <span className="ex-name">{t`After: ${p.display_name}`}</span>
            <span className="ex-scheme num">
              {a?.duration_seconds ? <span className="ok">{fmtWork(a.duration_seconds)}</span> : steadyTime(p)}
            </span>
          </li>
        )
      })}
    </ul>
  )
}

/** This week's hard sets per muscle, performed vs planned (from the plan report): a
 *  section of the Progress sheet. */
function VolumeCard({ weekIndex, upcoming = false }: { weekIndex: number; upcoming?: boolean }) {
  const { report } = useStore()
  if (!report) return null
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
    <>
      <div className="pg-h-row">
        <h3 className="pg-h">{upcoming ? t`Sets next week` : t`Sets this week`}</h3>
        <span className="muted num"><Trans>{totD} / {totP} sets</Trans></span>
      </div>
      <div className="vol">
        {rows.map((r) => (
          <div className="vol-row" key={r.muscle}>
            <span className="vol-name">{muscleName(r.muscle).charAt(0).toUpperCase() + muscleName(r.muscle).slice(1)}</span>
            <span className="vol-track">
              <span className="vol-plan" style={{ width: `${(r.planned / scale) * 100}%` }} />
              <span className="vol-done" style={{ width: `${(Math.min(r.done, r.planned) / scale) * 100}%` }} />
            </span>
            <span className="vol-num num">{r.done}<span className="dim">/{r.planned}</span></span>
          </div>
        ))}
      </div>
    </>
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

function WeekCard({ sessions, stretches = [], events = [], today, onDay, active, children }: { sessions: Session[]; stretches?: Session[]; events?: PlannedEvent[]; today: string; onDay: (d: string) => void; active?: Set<string>; children?: ReactNode }) {
  const { start, next } = shownWeek(sessions, today)
  const days = Array.from({ length: 7 }, (_, i) => addDays(start, i))
  const week = sessions.filter((s) => s.date >= start && s.date <= days[6])
  const { done, planned } = weekCounts(sessions, start)
  return (
    <section className="card flat" aria-label={next ? t`Next week` : t`This week`}>
      <div className="card-head">
        <h3>{next ? t`Next week` : t`This week`}</h3>
        <span className="muted num">
          {next ? plural(planned, { one: '# workout', other: '# workouts' }) : planned ? plural(planned, { one: `${done} of # workout`, other: `${done} of # workouts` }) : t`No workouts planned`}
        </span>
      </div>
      <div className="week-strip">
        {days.map((d) => {
          const on = week.filter((s) => s.date === d)
          // A rest day with stretching: a lighter mark, a tick once done (a missed one is no miss).
          const stretch = on.length ? undefined : stretches.find((x) => x.date === d && x.status !== 'skipped')
          const s = on.find((x) => x.status === 'done') ?? on.find((x) => isOpen(x)) ?? on[0] ?? stretch
          // A day they can't train looks off (its workout is moved or skipped for it).
          const off = s?.status !== 'done' && events.some((e) => e.unavailable && eventCovers(e, d))
          const state = off ? 'off' : !s ? 'rest' : stretch ? 'stretch' : s.status === 'done' ? 'done' : s.status === 'skipped' ? (d >= today ? 'rest' : 'skipped') : d < today && isOpen(s) ? 'missed' : 'planned'
          const stateWord = { off: t`can't train`, rest: t`rest day`, done: t`done`, skipped: t`skipped`, missed: t`missed`, planned: t`planned`, stretch: stretch?.status === 'done' ? t`done` : t`planned` }[state]
          const imported = active?.has(d) ?? false
          const what = (s && !off ? `${focusLabel(s.focus)}, ${stateWord}` : stateWord) + (imported ? `, ${t`workout from your watch or phone`}` : '')
          return (
            <button
              key={d}
              className={`day ${state}${d === today ? ' today' : ''}`}
              onClick={() => onDay(d)}
              aria-label={`${fmtDay(d, { weekday: 'long', day: 'numeric', month: 'long' })}: ${what}`}
            >
              <span className="dow">{fmtDay(d, { weekday: 'narrow' })}</span>
              <span className="dot">{state === 'done' || stretch?.status === 'done' ? <Icon name="check" size={14} /> : fmtDay(d, { day: 'numeric' })}</span>
              {imported && <span className="mark" aria-hidden="true" />}
            </button>
          )
        })}
      </div>
      {/* Why days are crossed out: what they said about them, in their words. */}
      {events.filter((e) => e.unavailable && e.date <= days[6] && (e.end_date ?? e.date) >= days[0]).map((e) => (
        <p key={e.id} className="muted week-off">
          {e.end_date && e.end_date > e.date
            ? t`${eventName(e)} · ${fmtDay(e.date, { day: 'numeric', month: 'short' })} – ${fmtDay(e.end_date, { day: 'numeric', month: 'short' })} · no training`
            : t`${eventName(e)} · ${fmtDay(e.date, { weekday: 'long' })} · no training`}
        </p>
      ))}
      {children}
    </section>
  )
}

/** A run or match made this workout lighter on arrival (rule events.ease_after_sport.v1):
 *  its Why line says so. */
/** The first sync's strength history set the weights ahead: said once, until closed. */
function HistoryNote() {
  const [sessions, setSessions] = useState<number | null>(null)
  useEffect(() => {
    let live = true
    getHistoryNote().then((n) => { if (live && n.workouts_changed) setSessions(n.sessions ?? 0) }).catch(() => {})
    return () => { live = false }
  }, [])
  if (sessions == null) return null
  const close = () => { setSessions(null); void markHistoryNoteSeen().catch(() => {}) }
  return (
    <section className="card compact" data-testid="history-note">
      <div className="readiness-done">
        <span className="grow">{sessions > 0
          ? plural(sessions, {
            one: 'Your history is in: # strength workout. The weights on your next workouts now come from your own sets.',
            other: 'Your history is in: # strength workouts. The weights on your next workouts now come from your own sets.',
          })
          : t`Your history is in. The weights on your next workouts now come from your own sets.`}</span>
        <button className="icon-btn" onClick={close} aria-label={t`Close`}><Icon name="close" /></button>
      </div>
    </section>
  )
}

/** Today's workout as last night's sleep and recovery data left it (lighter after a rough
 *  night, a little harder on a good day), with Undo. */
const FROM_DATA = ['readiness.ease_from_data.v1', 'readiness.push_from_data.v1']
function recoveryEased(s: Session, planId: string): Eased | null {
  const w = s.why?.find((x) => FROM_DATA.includes(x.rule))
  const version = Number(w?.facts?.version)
  return w && Number.isFinite(version) ? { note: w.text, planId, version, at: 0 } : null
}

/** Easing back in after being sick or away (rules ramp.after_sick.v1, ramp.after_gap.v1): the card says so. */
function afterSick(s: Session): string | null {
  return s.why?.find((w) => w.rule === 'ramp.after_sick.v1' || w.rule === 'ramp.after_gap.v1')?.text ?? null
}

function afterSport(s: Session): string | null {
  return s.why?.find((w) => w.rule === 'events.ease_after_sport.v1')?.text ?? null
}

/** The check-in, every line "more stars = better" (first outside tester, 2026-11-29: a
 *  5 on Soreness and Stress read as a good day and was stored as their worst). The stored
 *  scales are unchanged: soreness and stress are 1 = none, so those two are flipped. */
const SCALE_DEFS = [
  { key: 'sleep', label: msg`Sleep`, low: msg({ message: 'Bad', context: 'check-in scale end' }), high: msg({ message: 'Great', context: 'check-in scale end' }), flip: false },
  { key: 'energy', label: msg`Energy`, low: msg({ message: 'Low', context: 'check-in scale end' }), high: msg({ message: 'High', context: 'check-in scale end' }), flip: false },
  { key: 'soreness', label: msg`Muscles`, low: msg({ message: 'Sore', context: 'check-in scale end' }), high: msg({ message: 'Fresh', context: 'check-in scale end' }), flip: true },
  { key: 'stress', label: msg`Stress`, low: msg({ message: 'Stressed', context: 'check-in scale end' }), high: msg({ message: 'Calm', context: 'check-in scale end' }), flip: true },
] as const
const scales = () => SCALE_DEFS.map((s) => ({ ...s, label: i18n._(s.label), low: i18n._(s.low), high: i18n._(s.high) }))
/** Hours of sleep as people say them, to the nearest 5 minutes: 5.67 → "5h40". */
function sleptLabel(hours: number): string {
  const m = 5 * Math.round(hours * 12)
  return `${Math.floor(m / 60)}h${String(m % 60).padStart(2, '0')}`
}
const stars = (flip: boolean, stored: number | null | undefined) => (stored == null ? null : flip ? 6 - stored : stored)

function Readiness({ onEased }: { onEased: (e: Eased) => void }) {
  const { plan, readiness, setReadiness, offline, toast, replacePlan } = useStore()
  const [vals, setVals] = useState<Record<string, number | null>>({})
  const [busy, setBusy] = useState(false)
  const [open, setOpen] = useState(false)
  // Where it is sore, once they say it is somewhere.
  const [spots, setSpots] = useState<string[] | null>(null)
  // Last night's sleep from their health data, shown next to the Sleep row: the stars stay theirs to give.
  const [slept, setSlept] = useState<number | null>(null)
  // The coach's morning line from last night's data, in place of the question.
  const [morning, setMorning] = useState<string | null>(null)
  const SCALES = scales()
  useEffect(() => {
    if (readiness || offline) return
    let live = true
    getSyncedSleep().then((r) => {
      if (!live) return
      setMorning(r.morning ?? null)
      setSlept(r.sleep_hours)
    }).catch(() => {})
    return () => { live = false }
  }, [readiness, offline])

  // Checked in: nothing more to show (a rough day's change to the workout says so on
  // its card, with Undo).
  if (readiness) return null
  if (offline) return null
  if (!open) {
    return (
      <section className="card compact flat">
        <div className="readiness-done">
          <span className="grow">{morning ?? <Trans>How do you feel today?</Trans>}</span>
          <button className="btn small" onClick={() => setOpen(true)}><Trans>Check in</Trans></button>
        </div>
      </section>
    )
  }

  async function save() {
    setBusy(true)
    try {
      const payload = { day: isoDay(), sleep: vals.sleep ?? null, energy: vals.energy ?? null, soreness: vals.soreness ?? null, stress: vals.stress ?? null }
      const saved = await saveReadiness({ ...payload, areas: spots ?? [] })
      const { eased, message, ...entry } = saved ?? {}
      setReadiness(saved ? entry : payload)
      setOpen(false)
      // A rough day: today's workout changes in front of them, and its card says how.
      if (eased && plan) {
        replacePlan(eased.plan)
        onEased({ note: eased.note, planId: plan.id, version: eased.undo_version, at: Date.now() })
      } else {
        toast(message ?? t`Check-in saved`)
      }
    } catch (e) {
      toast(errMsg(e), 'error')
    } finally {
      setBusy(false)
    }
  }

  const any = SCALE_DEFS.some((s) => vals[s.key] != null) || !!spots?.length
  // What saving can do, said once: a rough day makes today's workout lighter (readiness_ease).
  const workoutToday = !!plan && allSessions(plan).some((s) => s.date === isoDay() && s.status === 'planned' && s.prescriptions.length > 0)
  return (
    <section className="card flat">
      <div className="card-head"><h3><Trans>How do you feel?</Trans></h3></div>
      {workoutToday && <p className="muted small-note"><Trans>Feeling rough? Today's workout gets a little lighter.</Trans></p>}
      <div className="scales">
        {SCALES.map((s) => (
          <Fragment key={s.key}>
          <div className="scale">
            <span className="scale-label">{s.label}{s.key === 'sleep' && slept != null && <span className="muted"> · {sleptLabel(slept)}</span>}</span>
            <div className="scale-input">
              <div className="stars" role="radiogroup" aria-label={s.label}>
                {[1, 2, 3, 4, 5].map((n) => {
                  const now = stars(s.flip, vals[s.key])
                  return (
                    <button
                      key={n}
                      role="radio"
                      aria-checked={now === n}
                      aria-label={plural(n, { one: '# star', other: '# stars' })}
                      className={`star${now != null && n <= now ? ' on' : ''}`}
                      onClick={() => setVals((v) => ({ ...v, [s.key]: now === n ? null : (s.flip ? 6 - n : n) }))}
                    >
                      ★
                    </button>
                  )
                })}
              </div>
              {/* Which end is which, in words: nobody guesses whether 5 means good. */}
              <div className="scale-ends" aria-hidden="true"><span>{s.low}</span><span>{s.high}</span></div>
            </div>
          </div>
          {s.key === 'soreness' && workoutToday && (
            <div className="scale">
              <span className="scale-label"><Trans>Sore in one spot?</Trans></span>
              {!spots && <button className="btn small" onClick={() => setSpots([])}><Trans>Show where</Trans></button>}
            </div>
          )}
          {s.key === 'soreness' && spots && (
            <div className="sore-where">
              <p className="muted small-note"><Trans>We swap what's hard on it, for today.</Trans></p>
              <BodySpots on={spots} onTap={(id) => setSpots(spots.includes(id) ? spots.filter((x) => x !== id) : [...spots, id])} />
            </div>
          )}
          </Fragment>
        ))}
      </div>
      <div className="row-end">
        <button className="btn ghost" onClick={() => setOpen(false)}><Trans>Cancel</Trans></button>
        <button className="btn primary" disabled={!any || busy} onClick={() => void save()}>{busy ? t`Saving…` : t`Save`}</button>
      </div>
    </section>
  )
}

/** The day (YYYY-MM-DD) they last put away the line about a newer version, on this phone. */
const UPDATE_LATER_KEY = 'alpeak.storeUpdateLater'

/** A one-line banner only when something is wrong: logs waiting to sync, a failed sync,
 *  or a member's coaching running out. Questions live in Profile (first outside tester,
 *  2026-11-29: a "Needs you" card asking about things they had just answered). */
function Attention() {
  const { pendingLogs, integrations, chatStatus, offline, reloadPlan, refreshPending, toast, openSettings } = useStore()
  const [busy, setBusy] = useState(false)
  // On Free nothing syncs (a membership feature): no sync to fix.
  const failedSyncs = integrations?.membership_needed ? [] : (integrations?.providers ?? []).filter((p) => p.state === 'needs_attention')
  const allow = chatStatus?.allowance
  // Read when the app opened: Today doesn't ask again right after.
  const [membership] = useMembership(60_000)
  const [storeUpdate, setStoreUpdate] = useState<StoreUpdate | null>(null)
  useEffect(() => (isNative ? onStoreUpdate(setStoreUpdate) : undefined), [])
  // What it brings: the release notes written in the store.
  const [storeNotes, setStoreNotes] = useState<string | null>(null)
  const storeBuild = storeUpdate?.build
  useEffect(() => {
    if (storeBuild && nativePlatform) getStoreNotes(nativePlatform, storeBuild).then(setStoreNotes).catch(() => {})
  }, [storeBuild])
  // The cross puts it away until the app is opened on another day.
  const [updateLater, setUpdateLater] = useState(() => { try { return localStorage.getItem(UPDATE_LATER_KEY) } catch { return null } })
  const updateReady = useUpdateReady()
  const dismissUpdate = (
    <button className="icon-btn" aria-label={t`Dismiss`} onClick={() => {
      setUpdateLater(isoDay())
      try { localStorage.setItem(UPDATE_LATER_KEY, isoDay()) } catch { /* storage blocked: away until the next start */ }
    }}><Icon name="close" size={18} /></button>
  )
  const items: ReactElement[] = []

  if (pendingLogs > 0) {
    items.push(
      <div className="need" key="pending">
        <Icon name="sync" />
        <span className="grow">{plural(pendingLogs, { one: '# workout waiting to sync', other: '# workouts waiting to sync' })}</span>
        {!offline && (
          <button className="btn small" disabled={busy} onClick={async () => {
            setBusy(true)
            const r = await syncQueue().catch(() => null)
            setBusy(false)
            if (r) toast(r.failed ? t`Synced ${r.synced}, ${r.failed} failed` : t`Synced ${r.synced}`, r.failed ? 'error' : 'ok')
            void refreshPending()
            void reloadPlan()
          }}><Trans>Sync</Trans></button>
        )}
      </div>,
    )
  }
  for (const p of failedSyncs) {
    items.push(
      <button className="need link-row" key={`sync-${p.id}`} onClick={() => openSettings()}>
        <Icon name="watch" />
        <span className="grow"><span className="need-title"><Trans>Sync failed</Trans></span><span className="need-sub">{p.name}: {syncFailureReason(p.last_sync_detail)}</span></span>
        <Icon name="chevron" />
      </button>,
    )
  }
  if (allow && allow.tier !== 'included' && allow.tier !== 'owner' && (allow.state === 'low' || allow.state === 'reached')) {
    items.push(
      <button className="need link-row" key="allowance" onClick={() => openSettings()}>
        <Icon name="alert" />
        <span className="grow">{allow.message}</span>
        <Icon name="chevron" />
      </button>,
    )
  }
  // The free trial's last days and just after it: when, and the way to a membership.
  const nudge = trialNudge(membership, isoDay())
  if (nudge) {
    const day = new Date(nudge.on + 'T12:00:00').toLocaleDateString(intlLocale(), { day: 'numeric', month: 'long' })
    const ending = nudge.on === isoDay() ? t`Your free trial ends today`
      : nudge.on === addDays(isoDay(), 1) ? t`Your free trial ends tomorrow` : t`Your free trial ends on ${day}`
    items.push(
      <div className="need stack" key="trial" data-testid="trial-nudge">
        <Icon name={nudge.kind === 'ending' ? 'clock' : 'info'} />
        <span className="grow">
          <span className="need-title">{nudge.kind === 'ending' ? ending : t`Your free trial ended on ${day}`}</span>
          <span className="need-sub wrap">{nudge.kind === 'ending'
            ? t`Nothing is charged. After that, your plan and logging stay free, and a membership keeps your training adapting to you.`
            : t`Your plan and logging stay. With a membership, your training keeps adapting to you.`}</span>
        </span>
        <button className="btn small" onClick={() => openSettings('membership')}><Trans>See options</Trans></button>
      </div>,
    )
  }
  // A newer store app (other native parts): this one keeps working, the store has the update.
  if (storeUpdate && updateLater !== isoDay()) {
    items.push(
      <div className="need" key="store-update" data-testid="store-update">
        <span className="grow"><span className="need-title">{nativePlatform === 'ios' ? t`A new version of Alpeak is on the App Store` : t`A new version of Alpeak is on Google Play`}</span></span>
        <button className="btn small" onClick={() => { void openStore(storeUpdate.url) }}><Trans>Update</Trans></button>
        {dismissUpdate}
        {storeNotes && <span className="need-sub notes"><Trans>What’s new:</Trans>{`\n${storeNotes}`}</span>}
      </div>,
    )
  }
  if (updateReady && updateLater !== isoDay()) {
    items.push(<div className="need" key="update-ready" data-testid="update-ready"><UpdateReady />{dismissUpdate}</div>)
  }
  if (items.length === 0) return null
  return <section className="card attention" data-testid="attention" aria-label={t`Needs attention`}><div className="needs">{items}</div></section>
}

/** The open workouts a change moved away from `day`. */
function findMovedFrom(plan: Plan, day: string): Session[] {
  return allSessions(plan).filter((s) => s.date !== day && isOpen(s)
    && (s.change?.items ?? []).some((i) => i.kind === 'moved' && i.day_from === day))
}


