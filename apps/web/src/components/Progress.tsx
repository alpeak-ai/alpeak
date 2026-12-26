import { useEffect, useState } from 'react'
import type { ReactNode } from 'react'
import { plural, t } from '@lingui/core/macro'
import { Trans } from '@lingui/react/macro'
import { getProgress, openMoment, undoChange } from '../api'
import { formatNumber } from '../i18n'
import { useFeature } from '../lib/features'
import { fmtDay, fmtWork } from '../lib/plan'
import { errMsg } from '../lib/sessionOps'
import { useStore } from '../store'
import type { MomentResult, Progress, ProgressLift, ProgressSet } from '../types'
import { MomentScreen } from './ProgressMoment'
import { Sheet } from './ui/Sheet'
import { Icon } from './ui/Icon'

/** "60 kg × 8", "12 reps", "45 s". */
function setWords(s: ProgressSet): string {
  const reps = s.reps ?? 0
  if (s.weight_kg) {
    const kg = formatNumber(s.weight_kg)
    return reps ? t`${kg} kg × ${reps}` : t`${kg} kg`
  }
  return amountWords(s, amount(s))
}

/** What a set without a weight is counted in: its reps, or how long it lasted. */
const amount = (s: ProgressSet): number => s.reps || s.seconds || 0
const amountWords = (s: ProgressSet, n: number): string =>
  !s.reps && s.seconds ? fmtWork(n) : plural(Math.round(n), { one: '# rep', other: '# reps' })

/** The lift that went up the most since it was first done: name and kilos. */
function biggestGain(lifts: ProgressLift[]): { name: string; kg: number; since: string } | null {
  let top: { name: string; kg: number; since: string } | null = null
  for (const l of lifts) {
    if (!l.weighted || l.sessions < 2 || !l.best.weight_kg || !l.first.weight_kg) continue
    const kg = Math.round((l.best.weight_kg - l.first.weight_kg) * 10) / 10
    if (kg > 0 && (!top || kg > top.kg)) top = { name: l.exercise, kg, since: l.first.date }
  }
  return top
}

/** The new bests or the biggest gain, in one plain line; null when there's none yet. */
export function progressHighlight(p: Progress): string | null {
  const n = p.records.length
  if (n) {
    const lifts = [...new Set(p.records.map((r) => r.exercise))].slice(0, 2).join(', ')
    return plural(n, { one: `A new best in the last 4 weeks: ${lifts}.`, other: `# new bests in the last 4 weeks, including ${lifts}.` })
  }
  const gain = biggestGain(p.lifts)
  if (gain) {
    const kg = formatNumber(gain.kg)
    const since = fmtDay(gain.since, { day: 'numeric', month: 'long' })
    return t`${gain.name} is up ${kg} kg since ${since}.`
  }
  return null
}

/** This week's workouts done and planned, counted from the plan as Today's week card
 *  counts them (`weekCounts`), so the two screens always say the same. */
export type WeekCount = { done: number; planned: number }

/** The coach's two lines on how it's going, from what was done (no model, plain words):
 *  this week's workouts against the plan's, then the new bests or the biggest gain. */
export function coachSummary(p: Progress, thisWeek: WeekCount): string {
  const { done, planned: plannedThisWeek } = thisWeek
  const week = plannedThisWeek > 0
    ? plural(done, { one: `# of ${plannedThisWeek} workouts done this week.`, other: `# of ${plannedThisWeek} workouts done this week.` })
    : plural(done, { one: '# workout done this week.', other: '# workouts done this week.' })
  const more = progressHighlight(p)
  return more ? `${week} ${more}` : week
}

/** A number rolling up from day one's to today's, once, as the screen opens. */
function RollUp({ from, to, render }: { from: number; to: number; render: (n: number) => string }) {
  const still = typeof window !== 'undefined' && window.matchMedia?.('(prefers-reduced-motion: reduce)').matches
  const [n, setN] = useState(still ? to : from)
  useEffect(() => {
    if (still || from === to) { setN(to); return }
    let raf = 0
    const start = performance.now() + 350
    const tick = (now: number) => {
      const k = Math.min(1, Math.max(0, (now - start) / 1100))
      const eased = 1 - (1 - k) ** 3
      setN(from + (to - from) * eased)
      if (k < 1) raf = requestAnimationFrame(tick)
    }
    raf = requestAnimationFrame(tick)
    return () => cancelAnimationFrame(raf)
  }, [from, to, still])
  return <>{render(n)}</>
}

/** Lifts done on at least three days that went up since the first: day one's best set
 *  against the best now, biggest gain first. */
function dayOneVsNow(lifts: ProgressLift[]): { lift: ProgressLift; gain: number }[] {
  return lifts
    .filter((l) => l.sessions >= 3)
    .map((l) => {
      const gain = l.weighted
        ? (l.best.weight_kg ?? 0) - (l.first.weight_kg ?? 0)
        : amount(l.best) - amount(l.first)
      // Relative, so 5 kg on a curl ranks with 20 kg on a squat.
      const base = l.weighted ? l.first.weight_kg || 1 : amount(l.first) || 1
      return { lift: l, gain, rel: gain / base }
    })
    .filter((x) => x.gain > 0)
    .sort((a, b) => b.rel - a.rel)
    .slice(0, 4)
}

function DayOne({ lifts }: { lifts: ProgressLift[] }) {
  const rows = dayOneVsNow(lifts)
  if (!rows.length) return null
  return (
    <section className="pg-dayone" data-testid="day-one">
      <h3 className="pg-h"><Trans>Day one vs now</Trans></h3>
      <ul>
        {rows.map(({ lift: l, gain }) => {
          const kg = (n: number) => formatNumber(Math.round(n * 2) / 2)
          const more = l.best.seconds && !l.best.reps ? `+${fmtWork(gain)}` : plural(gain, { one: '+# rep', other: '+# reps' })
          return (
            <li key={l.exercise}>
              <span className="pg-name">{l.exercise}</span>
              <span className="pg-gain">{l.weighted ? t`+${kg(gain)} kg` : more}</span>
              <span className="pg-then num">
                <span className="muted small">{fmtDay(l.first.date, { day: 'numeric', month: 'short' })}</span>
                {setWords(l.first)}
              </span>
              <span className="pg-now num">
                <span className="muted small"><Trans>Now</Trans></span>
                <b>
                  {l.weighted && l.best.weight_kg
                    ? <RollUp from={l.first.weight_kg ?? 0} to={l.best.weight_kg} render={(n) => t`${kg(n)} kg`} />
                    : <RollUp from={amount(l.first)} to={amount(l.best)} render={(n) => amountWords(l.best, n)} />}
                  {l.weighted && l.best.weight_kg && l.best.reps ? <span className="pg-reps"> × {l.best.reps}</span> : null}
                </b>
              </span>
            </li>
          )
        })}
      </ul>
    </section>
  )
}

/** "5 weeks in a row": a plain fact under the bars, from two weeks on. */
function WeeksInARow({ n }: { n?: number }) {
  if (!n || n < 2) return null
  return (
    <p className="pg-streak" data-testid="weeks-in-a-row">
      <Icon name="flame" size={16} />
      <span>{plural(n, { one: '# week in a row', other: '# weeks in a row' })}</span>
    </p>
  )
}

/** Each exercise's latest new best, once (the list comes newest first). */
function latestBests(records: Progress['records']): Progress['records'] {
  const seen = new Set<string>()
  return records.filter((r) => !seen.has(r.exercise) && seen.add(r.exercise))
}

/** Workouts per week as small bars: the last 8 weeks, this week last. */
function WeekBars({ weeks }: { weeks: Progress['weeks'] }) {
  const max = Math.max(1, ...weeks.map((w) => w.workouts))
  return (
    <div className="pg-bars" role="img" aria-label={t`Workouts per week, last ${weeks.length} weeks: ${weeks.map((w) => w.workouts).join(', ')}`}>
      {weeks.map((w, i) => (
        <div key={w.start} className={`pg-bar${i === weeks.length - 1 ? ' now' : ''}`}>
          <span className="pg-bar-n num">{w.workouts || ''}</span>
          <i style={{ height: `${Math.max(4, (w.workouts / max) * 100)}%` }} />
        </div>
      ))}
    </div>
  )
}

/** A lift's days as a small line: the weight (or reps, or time) of each day's best set. */
function Spark({ lift }: { lift: ProgressLift }) {
  const ys = lift.points.map((p) => (lift.weighted ? p.weight_kg ?? 0 : amount(p)))
  if (ys.length < 2) return null
  const lo = Math.min(...ys)
  const hi = Math.max(...ys)
  const span = hi - lo || 1
  const pts = ys.map((y, i) => `${(i / (ys.length - 1)) * 64 + 2},${22 - ((y - lo) / span) * 18}`).join(' ')
  const last = pts.split(' ').pop()!.split(',')
  return (
    <svg className="pg-spark" viewBox="0 0 68 26" aria-hidden="true">
      <polyline points={pts} fill="none" />
      <circle cx={last[0]} cy={last[1]} r="2.6" />
    </svg>
  )
}

/** The last line of Today's week card: a new best or gain when there is one, else "Your
 *  progress"; opens the Progress screen, which also holds what Today passes in (sets per
 *  muscle, watch numbers). Nothing before the first workout. */
export function ProgressLink({ version, thisWeek, children }: { version: number; thisWeek: WeekCount; children?: ReactNode }) {
  const [p, setP] = useState<Progress | null>(null)
  const [open, setOpen] = useState<'moment' | 'lifts' | null>(null)
  // What the screen put in the plan when it opened by itself.
  const [next, setNext] = useState<MomentResult | null>(null)
  const { live, replacePlan, toast } = useStore()
  const training = !!live?.shown
  const moment = useFeature('progress_moment') && p?.moment
  useEffect(() => {
    let current = true
    getProgress().then((r) => { if (current) setP(r) }).catch(() => { if (current) setP(null) })
    return () => { current = false }
  }, [version])
  // About once a month, after a workout, wherever it was logged: it opens by itself.
  const due = !!moment && !!p?.moment_due && !training
  useEffect(() => {
    if (!due) return
    setOpen('moment')
    setP((x) => x && { ...x, moment_due: false })
    openMoment().then((r) => {
      if (r.plan) replacePlan(r.plan)
      setNext(r)
    }).catch(() => {}) // the plan stays as it is; what they did still shows
  }, [due, replacePlan])
  if (!p || p.workouts === 0) return null
  const highlight = progressHighlight(p)
  return (
    <>
      <button className="pg-link" data-testid="progress-card" aria-label={t`Your progress`} onClick={() => setOpen(moment ? 'moment' : 'lifts')}>
        <Icon name={highlight ? 'bolt' : 'bars'} size={18} />
        <span className="grow">{highlight ?? t`Your progress`}</span>
        <Icon name="chevron" />
      </button>
      {open === 'moment' && moment && (
        <MomentScreen p={p} moment={moment} next={next} onClose={() => { setOpen(null); setNext(null) }} onLifts={() => setOpen('lifts')}
          onUndo={async (plan) => {
            try {
              replacePlan(await undoChange(plan.id, plan.version))
              setNext({ plan: null, changes: next?.changes ?? [] })
            } catch (e) { toast(errMsg(e), 'error') }
          }} />
      )}
      {open === 'lifts' && (
        <ProgressSheet p={p} thisWeek={thisWeek} onClose={() => { setOpen(null); setNext(null) }} onBack={moment ? () => setOpen('moment') : undefined}>{children}</ProgressSheet>
      )}
    </>
  )
}

/** The Progress screen: the coach's line, workouts per week, new bests, and every lift's
 *  best set with its trend. */
export function ProgressSheet({ p, thisWeek, onClose, onBack, children }: { p: Progress; thisWeek: WeekCount; onClose: () => void; onBack?: () => void; children?: ReactNode }) {
  return (
    <Sheet title={t`Your progress`} onClose={onClose} onBack={onBack}>
      <div data-testid="progress">
        <p className="pg-coach">
          <span className="pg-coach-ic" aria-hidden="true"><Icon name="coach" size={15} /></span>
          <span>{coachSummary(p, thisWeek)}</span>
        </p>

        <DayOne lifts={p.lifts} />

        <h3 className="pg-h"><Trans>Workouts per week</Trans></h3>
        <WeekBars weeks={p.weeks} />
        <WeeksInARow n={p.weeks_in_a_row} />

        {children}

        {p.records.length > 0 && (
          <>
            <h3 className="pg-h"><Trans>New bests</Trans></h3>
            <ul className="pg-records">
              {latestBests(p.records).map((r) => (
                <li key={r.exercise}>
                  <Icon name="bolt" size={16} />
                  <span className="pg-name">{r.exercise}</span>
                  <span className="num">{setWords(r)}</span>
                  <span className="muted small">{fmtDay(r.date, { day: 'numeric', month: 'short' })}</span>
                </li>
              ))}
            </ul>
          </>
        )}

        <h3 className="pg-h"><Trans>Your exercises</Trans></h3>
        <ul className="pg-lifts">
          {p.lifts.map((l) => {
            const up = l.weighted && l.sessions > 1 && l.best.weight_kg && l.first.weight_kg ? l.best.weight_kg - l.first.weight_kg : 0
            const kg = formatNumber(Math.round(up * 10) / 10)
            return (
              <li key={l.exercise} data-testid="progress-lift">
                <div className="pg-lift-main">
                  <span className="pg-name">{l.exercise}</span>
                  <span className="muted small">
                    {t`Best ${setWords(l.best)}`}
                    {up > 0 ? ` · ${t`+${kg} kg`}` : ''}
                    {' · '}
                    {plural(l.sessions, { one: '# workout', other: '# workouts' })}
                  </span>
                </div>
                <Spark lift={l} />
              </li>
            )
          })}
        </ul>
      </div>
    </Sheet>
  )
}
