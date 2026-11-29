import { useState } from 'react'
import type { AdaptPreview, EventIntensity, PlannedEvent, PlannedEventIn } from '../types'
import { fmtDay, isoDay } from '../lib/plan'
import { muscleName } from '../lib/muscles'
import { Sheet } from './ui/Sheet'
import { Icon } from './ui/Icon'
import { t } from '@lingui/core/macro'
import { Trans } from '@lingui/react/macro'

/** "Wed 3 Dec" or "Fri 5 – Sun 7 Dec". */
export function eventWhen(e: PlannedEvent): string {
  const first = fmtDay(e.date)
  return e.end_date && e.end_date > e.date ? `${first} – ${fmtDay(e.end_date)}` : first
}

/** "90 min · hard" / "Can't train". */
export function eventMeta(e: PlannedEvent): string {
  if (e.unavailable) return t`Can't train`
  const minutes = e.minutes
  return [minutes ? t`${minutes} min` : '', e.intensity ? intensityWord(e.intensity) : ''].filter(Boolean).join(' · ')
}

/** "easy" / "moderate" / "hard", in the app's language. */
function intensityWord(i: string): string {
  return ({ easy: t`easy`, moderate: t`moderate`, hard: t`hard` } as Record<string, string>)[i] ?? i
}

/** The card for a planned event: the ways to fit the week around it, best first. The
 *  athlete picks one (the recommended one by default) and applies it. */
export function OptionsCard({ preview, picked, onPick, busy, applied, conflict, onApply, onDismiss }: {
  preview: AdaptPreview
  picked: number
  onPick: (i: number) => void
  busy: boolean
  applied?: boolean
  conflict?: boolean
  onApply: () => void
  onDismiss: () => void
}) {
  const options = preview.options ?? []
  const ev = preview.event
  return (
    <div className="diff" data-testid="event-options-card">
      <div className="diff-head"><Icon name="plan" size={16} /> {ev ? t`Around ${ev.activity.toLowerCase()}` : t`Fit the week`}</div>
      {ev && <p className="diff-why">{eventWhen(ev)} · {eventMeta(ev)}{ev.series ? ' · ' + t`every week` : ''}</p>}
      {options.length === 0 ? (
        <p className="diff-why">{preview.note}</p>
      ) : (
        <ul className="options" role="radiogroup" aria-label={t`Ways to fit the week`}>
          {options.map((o, j) => (
            <li key={j}>
              <button
                role="radio"
                aria-checked={picked === j}
                className={`option${picked === j ? ' on' : ''}`}
                disabled={busy || applied}
                onClick={() => onPick(j)}
              >
                <span className="option-dot" aria-hidden />
                <span className="option-body">
                  <span className="option-title">
                    {o.label}
                    {o.recommended && <span className="pill accent"><Trans>Best</Trans></span>}
                  </span>
                  <span className="option-sub">{o.summary.join(' · ')}</span>
                </span>
              </button>
            </li>
          ))}
        </ul>
      )}
      {applied ? (
        <p className="ok-text"><Icon name="check" size={14} /> <Trans>Applied</Trans></p>
      ) : conflict ? (
        <p className="error-text"><Trans>The plan changed since this card. Ask again.</Trans></p>
      ) : options.length > 0 ? (
        <div className="row-end">
          <button className="btn ghost small" onClick={onDismiss}><Trans>Keep the plan</Trans></button>
          <button className="btn primary small" disabled={busy} onClick={onApply}><Trans>Apply</Trans></button>
        </div>
      ) : (
        <div className="row-end">
          <button className="btn ghost small" onClick={onDismiss}><Trans>Close</Trans></button>
        </div>
      )}
    </div>
  )
}

/** The preview with the picked option's ops, ready for /adapt/apply. */
export function withOption(preview: AdaptPreview, picked: number): AdaptPreview {
  const o = preview.options?.[picked]
  return o ? { ...preview, ops: o.ops } : preview
}

const INTENSITY: EventIntensity[] = ['easy', 'moderate', 'hard']

/** Add something coming up: a sport the plan works around, or days off. */
export function EventSheet({ onClose, onSave, busy }: {
  onClose: () => void
  onSave: (body: PlannedEventIn) => void
  busy: boolean
}) {
  const [away, setAway] = useState(false)
  const [activity, setActivity] = useState('')
  const [date, setDate] = useState(isoDay())
  const [end, setEnd] = useState('')
  const [minutes, setMinutes] = useState('60')
  const [intensity, setIntensity] = useState<EventIntensity>('moderate')
  const [weekly, setWeekly] = useState(false)
  const ok = !!date && (away || activity.trim().length > 0)
  const save = () => onSave({
    activity: activity.trim() || (away ? 'Away' : ''),
    date,
    end_date: away && end && end > date ? end : null,
    minutes: away ? null : Number(minutes) || null,
    intensity,
    unavailable: away,
    every_week: weekly,
  })
  return (
    <Sheet
      title={t`Add an event`}
      onClose={onClose}
      footer={<button className="btn primary block" disabled={!ok || busy} onClick={save}>{busy ? t`Saving…` : t`Save and fit the week`}</button>}
    >
      <div className="seg" role="tablist" aria-label={t`Kind of event`}>
        <button role="tab" aria-selected={!away} className={!away ? 'on' : ''} onClick={() => setAway(false)}><Trans>Sport or activity</Trans></button>
        <button role="tab" aria-selected={away} className={away ? 'on' : ''} onClick={() => setAway(true)}><Trans>Can't train</Trans></button>
      </div>
      <label className="field" style={{ marginTop: 14 }}>
        <span>{away ? t`Why (optional)` : t`What`}</span>
        <input value={activity} placeholder={away ? t`Travel, illness, a wedding…` : t`Bouldering, football, a long ride…`} onChange={(e) => setActivity(e.target.value)} />
      </label>
      <div className="field-row">
        <label className="field">
          <span>{away ? t`From` : t`Day`}</span>
          <input type="date" value={date} min={isoDay()} onChange={(e) => setDate(e.target.value)} />
        </label>
        {away ? (
          <label className="field">
            <span><Trans>Until</Trans></span>
            <input type="date" value={end} min={date} onChange={(e) => setEnd(e.target.value)} />
          </label>
        ) : (
          <label className="field">
            <span><Trans>Minutes</Trans></span>
            <input inputMode="numeric" value={minutes} onChange={(e) => setMinutes(e.target.value.replace(/\D/g, ''))} />
          </label>
        )}
      </div>
      {!away && (
        <div className="field" role="group" aria-label={t`How hard`}>
          <span><Trans>How hard</Trans></span>
          <div className="seg">
            {INTENSITY.map((i) => (
              <button key={i} className={intensity === i ? 'on' : ''} aria-pressed={intensity === i} onClick={() => setIntensity(i)}>{intensityWord(i).replace(/^./, (c) => c.toUpperCase())}</button>
            ))}
          </div>
        </div>
      )}
      <label className="check-row">
        <input type="checkbox" checked={weekly} onChange={(e) => setWeekly(e.target.checked)} />
        <span>{weekly ? t`Every week: the next block is built around it too` : t`Every week`}</span>
      </label>
    </Sheet>
  )
}

/** A planned event in the Plan list, between the sessions. */
export function EventRow({ e, onOpen }: { e: PlannedEvent; onOpen: () => void }) {
  return (
    <div className={`srow event${e.unavailable ? ' away' : ''}`}>
      <button className="srow-main" onClick={onOpen}>
        <span className="srow-date">
          <span className="dow">{fmtDay(e.date, { weekday: 'short' })}</span>
          <span className="dnum num">{fmtDay(e.date, { day: 'numeric' })}</span>
        </span>
        <span className="srow-body">
          <span className="srow-title">{e.activity}{e.series && <span className="pill"><Trans>Weekly</Trans></span>}</span>
          <span className="srow-sub">{e.end_date && e.end_date > e.date ? `${eventWhen(e)} · ` : ''}{eventMeta(e)}{!e.unavailable && e.muscles.length ? ` · ${e.muscles.map(muscleName).join(', ')}` : ''}</span>
        </span>
        <span className="status event"><Trans>Event</Trans></span>
      </button>
    </div>
  )
}
