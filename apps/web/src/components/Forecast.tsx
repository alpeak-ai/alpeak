import { useEffect, useState } from 'react'
import { useRevealOnOpen } from '../lib/reveal'
import { getForecast } from '../api'
import type { ForecastReport, LiftForecast, LiftStatus } from '../types'
import { Icon } from './ui/Icon'
import './forecast.css'
import type { MessageDescriptor } from '@lingui/core'
import { msg, t } from '@lingui/core/macro'
import { Trans } from '@lingui/react/macro'
import { i18n } from '../i18n'

/** A status worth a tag: before a lift is first done there's nothing to say about it yet
 *  (four "Starts soon" tags on day one said nothing). */
export const showsStatus = (st?: LiftStatus): st is LiftStatus => !!st && st.status !== 'not_started' && st.status !== 'no_data'

export const LIFT_LABEL: Record<LiftStatus['status'], MessageDescriptor> = {
  ahead: msg`Ahead`,
  inside: msg`On track`,
  below: msg`Behind`,
  no_data: msg`No logs yet`,
  not_started: msg`Starts soon`,
}

/** Plan › Forecast: what each key lift should reach this week, and where it stands
 * (DESIGN.md §9 forecasts). Numbers come from the server; nothing is computed here. */
export function ForecastCard({ planId, version, week }: { planId: string; version: number; week: number | null }) {
  const [report, setReport] = useState<ForecastReport | null>(null)
  const [open, setOpen] = useState<string | null>(null)

  useEffect(() => {
    let live = true
    getForecast(planId).then((r) => { if (live) setReport(r) }).catch(() => { if (live) setReport(null) })
    return () => { live = false }
  }, [planId, version])

  if (!report || report.forecasts.length === 0) return null
  const status = new Map(report.status.map((s) => [s.exercise_id, s]))

  return (
    <section className="card forecast">
      <div className="card-head">
        <h3><Trans>Where you're heading</Trans></h3>
      </div>
      {report.review && report.review.some((r) => r.verdict !== 'no_data') && (
        <div className="fc-review">
          <p className="fc-review-title"><Trans>How the last plan went</Trans></p>
          <ul>{report.review.filter((r) => r.verdict !== 'no_data').map((r) => <li key={r.exercise_id}>{r.text}</li>)}</ul>
        </div>
      )}
      <div className="fc-list">
        {report.forecasts.map((f) => (
          <LiftRow
            key={f.exercise_id}
            f={f}
            st={status.get(f.exercise_id)}
            week={week}
            open={open === f.exercise_id}
            onToggle={() => setOpen((o) => (o === f.exercise_id ? null : f.exercise_id))}
          />
        ))}
      </div>
    </section>
  )
}

function LiftRow({ f, st, week, open, onToggle }: {
  f: LiftForecast; st?: LiftStatus; week: number | null; open: boolean; onToggle: () => void
}) {
  const w = f.weeks.find((x) => x.index === week) ?? f.weeks[0]
  const tone = st?.status === 'ahead' ? 'accent' : st?.status === 'below' ? 'warn' : st?.status === 'inside' ? 'ok' : ''
  const ref = useRevealOnOpen<HTMLDivElement>(open)
  return (
    <div ref={ref} className={`fc-row${open ? ' open' : ''}`}>
      <button className="fc-main" onClick={onToggle} aria-expanded={open}>
        <span className="fc-body">
          <span className="fc-name">{f.display_name}</span>
          <span className="fc-target num">
            {w.deload ? t`Lighter week` : `${w.weight_mid} kg × ${f.reps}`}
            {!w.deload && <span className="dim"> · <Trans>likely {w.weight_low}-{w.weight_high}</Trans></span>}
          </span>
        </span>
        {showsStatus(st) && <span className={`pill ${tone}`}>{i18n._(LIFT_LABEL[st.status])}</span>}
        <Icon name="down" className={`caret${open ? ' up' : ''}`} />
      </button>
      {open && (
        <div className="fc-detail">
          {st && <p>{st.text}{st.actual_set && !st.actual_set.endsWith(`× ${f.reps}`) ? ' ' + t`Best set: ${st.actual_set}.` : ''}</p>}
          <div className="fc-weeks">
            {f.weeks.map((x) => (
              <span key={x.index} className={`fc-week${x.index === week ? ' now' : ''}`}>
                <span className="fc-week-label">W{x.index}</span>
                <span className="num">{x.deload ? t`lighter` : `${x.weight_mid}`}</span>
              </span>
            ))}
          </div>
          <p className="hint">
            kg × {f.reps}{f.rir ? ' ' + t`stopping when you could do ${f.rir} more` : ''}.{' '}
            {f.why.filter((y) => y.rule === 'forecast.rate.v1' || (y.rule === 'forecast.band.v1' && (y as { facts?: Record<string, unknown> }).facts?.weeks_off != null)).map((y) => y.text).join(' ')}
          </p>
        </div>
      )}
    </div>
  )
}
