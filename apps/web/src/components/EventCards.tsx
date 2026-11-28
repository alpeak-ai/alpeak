import { useState } from 'react'
import type { AdaptPreview, EventIntensity, PlannedEvent, PlannedEventIn } from '../types'
import { fmtDay, isoDay } from '../lib/plan'
import { Sheet } from './ui/Sheet'
import { Icon } from './ui/Icon'

/** "Wed 3 Dec" or "Fri 5 – Sun 7 Dec". */
export function eventWhen(e: PlannedEvent): string {
  const first = fmtDay(e.date)
  return e.end_date && e.end_date > e.date ? `${first} – ${fmtDay(e.end_date)}` : first
}

/** "90 min · hard" / "Can't train". */
export function eventMeta(e: PlannedEvent): string {
  if (e.unavailable) return "Can't train"
  return [e.minutes ? `${e.minutes} min` : '', e.intensity].filter(Boolean).join(' · ')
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
      <div className="diff-head"><Icon name="plan" size={16} /> {ev ? `Around ${ev.activity.toLowerCase()}` : 'Fit the week'}</div>
      {ev && <p className="diff-why">{eventWhen(ev)} · {eventMeta(ev)}{ev.series ? ' · every week' : ''}</p>}
      {options.length === 0 ? (
        <p className="diff-why">{preview.note}</p>
      ) : (
        <ul className="options" role="radiogroup" aria-label="Ways to fit the week">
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
                    {o.recommended && <span className="pill accent">Best</span>}
                  </span>
                  <span className="option-sub">{o.summary.join(' · ')}</span>
                </span>
              </button>
            </li>
          ))}
        </ul>
      )}
      {applied ? (
        <p className="ok-text"><Icon name="check" size={14} /> Applied</p>
      ) : conflict ? (
        <p className="error-text">The plan changed since this card. Ask again.</p>
      ) : options.length > 0 ? (
        <div className="row-end">
          <button className="btn ghost small" onClick={onDismiss}>Keep the plan</button>
          <button className="btn primary small" disabled={busy} onClick={onApply}>Apply</button>
        </div>
      ) : (
        <div className="row-end">
          <button className="btn ghost small" onClick={onDismiss}>Close</button>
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
      title="Add an event"
      onClose={onClose}
      footer={<button className="btn primary block" disabled={!ok || busy} onClick={save}>{busy ? 'Saving…' : 'Save and fit the week'}</button>}
    >
      <div className="seg" role="tablist" aria-label="Kind of event">
        <button role="tab" aria-selected={!away} className={!away ? 'on' : ''} onClick={() => setAway(false)}>Sport or activity</button>
        <button role="tab" aria-selected={away} className={away ? 'on' : ''} onClick={() => setAway(true)}>Can't train</button>
      </div>
      <label className="field" style={{ marginTop: 14 }}>
        <span>{away ? 'Why (optional)' : 'What'}</span>
        <input value={activity} placeholder={away ? 'Travel, illness, a wedding…' : 'Bouldering, football, a long ride…'} onChange={(e) => setActivity(e.target.value)} />
      </label>
      <div className="field-row">
        <label className="field">
          <span>{away ? 'From' : 'Day'}</span>
          <input type="date" value={date} min={isoDay()} onChange={(e) => setDate(e.target.value)} />
        </label>
        {away ? (
          <label className="field">
            <span>Until</span>
            <input type="date" value={end} min={date} onChange={(e) => setEnd(e.target.value)} />
          </label>
        ) : (
          <label className="field">
            <span>Minutes</span>
            <input inputMode="numeric" value={minutes} onChange={(e) => setMinutes(e.target.value.replace(/\D/g, ''))} />
          </label>
        )}
      </div>
      {!away && (
        <div className="field" role="group" aria-label="How hard">
          <span>How hard</span>
          <div className="seg">
            {INTENSITY.map((i) => (
              <button key={i} className={intensity === i ? 'on' : ''} aria-pressed={intensity === i} onClick={() => setIntensity(i)}>{i[0].toUpperCase() + i.slice(1)}</button>
            ))}
          </div>
        </div>
      )}
      <label className="check-row">
        <input type="checkbox" checked={weekly} onChange={(e) => setWeekly(e.target.checked)} />
        <span>Every week{weekly ? `: the next block is built around it too` : ''}</span>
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
          <span className="srow-title">{e.activity}{e.series && <span className="pill">Weekly</span>}</span>
          <span className="srow-sub">{e.end_date && e.end_date > e.date ? `${eventWhen(e)} · ` : ''}{eventMeta(e)}{!e.unavailable && e.muscles.length ? ` · ${e.muscles.join(', ')}` : ''}</span>
        </span>
        <span className="status event">Event</span>
      </button>
    </div>
  )
}
