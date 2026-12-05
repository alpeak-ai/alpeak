import { useEffect, useState } from 'react'
import { plural, t } from '@lingui/core/macro'
import { Trans } from '@lingui/react/macro'
import { getProgress } from '../api'
import { formatNumber } from '../i18n'
import { fmtDay } from '../lib/plan'
import type { Progress, ProgressLift, ProgressSet } from '../types'
import { Sheet } from './ui/Sheet'
import { Icon } from './ui/Icon'

/** "60 kg × 8", "12 reps". */
function setWords(s: ProgressSet): string {
  const reps = s.reps ?? 0
  if (s.weight_kg) {
    const kg = formatNumber(s.weight_kg)
    return reps ? t`${kg} kg × ${reps}` : t`${kg} kg`
  }
  return plural(reps, { one: '# rep', other: '# reps' })
}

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

/** The coach's two lines on how it's going, from what was done (no model, plain words):
 *  this week's workouts against the plan's, then the new bests or the biggest gain. */
export function coachSummary(p: Progress, plannedThisWeek: number): string {
  const done = p.weeks[p.weeks.length - 1]?.workouts ?? 0
  const week = plannedThisWeek > 0
    ? plural(done, { one: `# of ${plannedThisWeek} workouts done this week.`, other: `# of ${plannedThisWeek} workouts done this week.` })
    : plural(done, { one: '# workout done this week.', other: '# workouts done this week.' })
  const n = p.records.length
  if (n) {
    const lifts = [...new Set(p.records.map((r) => r.exercise))].slice(0, 2).join(', ')
    return `${week} ${plural(n, { one: `A new best in the last 4 weeks: ${lifts}.`, other: `# new bests in the last 4 weeks, on ${lifts}.` })}`
  }
  const gain = biggestGain(p.lifts)
  if (gain) {
    const kg = formatNumber(gain.kg)
    const since = fmtDay(gain.since, { day: 'numeric', month: 'long' })
    return `${week} ${t`${gain.name} is up ${kg} kg since ${since}.`}`
  }
  return week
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

/** A lift's days as a small line: the weight (or reps) of each day's best set. */
function Spark({ lift }: { lift: ProgressLift }) {
  const ys = lift.points.map((p) => (lift.weighted ? p.weight_kg ?? 0 : p.reps ?? 0))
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

/** Today's card: the coach's line and the weeks at a glance; opens the Progress screen. */
export function ProgressCard({ version, plannedThisWeek }: { version: number; plannedThisWeek: number }) {
  const [p, setP] = useState<Progress | null>(null)
  const [open, setOpen] = useState(false)
  useEffect(() => {
    let live = true
    getProgress().then((r) => { if (live) setP(r) }).catch(() => { if (live) setP(null) })
    return () => { live = false }
  }, [version])
  if (!p || p.workouts === 0) return null
  return (
    <>
      <section className="card tappable-card pg-card" role="button" tabIndex={0} aria-label={t`Your progress`} data-testid="progress-card"
        onClick={() => setOpen(true)} onKeyDown={(e) => { if (e.key === 'Enter' || e.key === ' ') { e.preventDefault(); setOpen(true) } }}>
        <div className="card-head">
          <h3><Trans>Your progress</Trans></h3>
          <Icon name="chevron" />
        </div>
        <p className="pg-line">{coachSummary(p, plannedThisWeek)}</p>
        <WeekBars weeks={p.weeks} />
        <WeeksInARow n={p.weeks_in_a_row} />
      </section>
      {open && <ProgressSheet p={p} plannedThisWeek={plannedThisWeek} onClose={() => setOpen(false)} />}
    </>
  )
}

/** The Progress screen: the coach's line, workouts per week, new bests, and every lift's
 *  best set with its trend. */
export function ProgressSheet({ p, plannedThisWeek, onClose }: { p: Progress; plannedThisWeek: number; onClose: () => void }) {
  return (
    <Sheet title={t`Your progress`} onClose={onClose}>
      <div data-testid="progress">
        <p className="pg-coach">
          <span className="pg-coach-ic" aria-hidden="true"><Icon name="coach" size={15} /></span>
          <span>{coachSummary(p, plannedThisWeek)}</span>
        </p>

        <h3 className="pg-h"><Trans>Workouts per week</Trans></h3>
        <WeekBars weeks={p.weeks} />
        <WeeksInARow n={p.weeks_in_a_row} />

        {p.records.length > 0 && (
          <>
            <h3 className="pg-h"><Trans>New bests</Trans></h3>
            <ul className="pg-records">
              {p.records.map((r) => (
                <li key={`${r.exercise}-${r.date}`}>
                  <Icon name="bolt" size={16} />
                  <span className="pg-name">{r.exercise}</span>
                  <span className="num">{setWords(r)}</span>
                  <span className="muted small">{fmtDay(r.date, { day: 'numeric', month: 'short' })}</span>
                </li>
              ))}
            </ul>
          </>
        )}

        <h3 className="pg-h"><Trans>Your lifts</Trans></h3>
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
