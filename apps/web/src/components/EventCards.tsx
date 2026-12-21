import { useState } from 'react'
import type { AdaptPreview, AwayKit, ChangedWorkout, EventIntensity, PlannedEvent, PlannedEventIn } from '../types'
import { fmtDay, focusLabel, isoDay } from '../lib/plan'
import { muscleName } from '../lib/muscles'
import { Sheet } from './ui/Sheet'
import { Icon } from './ui/Icon'
import { t } from '@lingui/core/macro'
import { Trans } from '@lingui/react/macro'

/** The event as the athlete named it, with a capital ("escalade" → "Escalade"). */
export function eventName(e: PlannedEvent): string {
  // The app's own default names are stored in English: shown in the reader's language.
  const own = ({ away: t`Away`, 'short on time': t`Short on time`, busy: t`Busy` } as Record<string, string>)[e.activity.trim().toLowerCase()]
  if (own) return own
  return e.activity.charAt(0).toUpperCase() + e.activity.slice(1)
}

/** "Wed 3 Dec" or "Fri 5 – Sun 7 Dec". */
export function eventWhen(e: PlannedEvent): string {
  const first = fmtDay(e.date)
  return e.end_date && e.end_date > e.date ? `${first} – ${fmtDay(e.end_date)}` : first
}

/** "90 min · hard" / "Can't train". */
export function eventMeta(e: PlannedEvent): string {
  if (e.unavailable) return t`Can't train`
  if (e.equipment) return awayMeta(e.equipment)
  if (e.max_minutes) return t`Workouts up to ${e.max_minutes} min`
  const minutes = e.minutes
  return [minutes ? t`${minutes} min` : '', e.intensity ? intensityWord(e.intensity) : ''].filter(Boolean).join(' · ')
}

/** "Training with no equipment" / "Training with dumbbells". */
function awayMeta(equipment: string[]): string {
  const has = new Set(equipment)
  if (has.has('barbell')) return t`Training at a gym`
  if (has.has('bench') && has.has('dumbbell')) return t`Training at a hotel gym`
  if (has.has('dumbbell')) return t`Training with dumbbells`
  if (has.has('bands')) return t`Training with resistance bands`
  return t`Training with no equipment`
}

const KITS: AwayKit[] = ['nothing', 'dumbbells', 'hotel_gym', 'bands']

/** Days to open the Away sheet with (the holiday check-in's tap). */
export interface AwayRequest { from?: string; until?: string }
/** Whether `e` is on `day` (a stretch covers every day from its first to its last). */
export function eventCovers(e: PlannedEvent, day: string): boolean {
  return e.date <= day && (e.end_date ?? e.date) >= day
}

/** A day record (can't train, other equipment, less time), as opposed to a sport. */
export function isDayRecord(e: PlannedEvent): boolean {
  return e.unavailable || e.equipment != null || !!e.max_minutes
}

const CARD_KEY = 'alpeak.openEventCard'
/** Open the Plan on an event's "Fit the week around it" card (from Today's day sheet). */
export function openEventCard(eventId: string) {
  try { sessionStorage.setItem(CARD_KEY, eventId) } catch { /* private mode */ }
}

export function takeEventCardRequest(): string | null {
  try {
    const id = sessionStorage.getItem(CARD_KEY)
    sessionStorage.removeItem(CARD_KEY)
    return id
  } catch { return null }
}

const AWAY_KEY = 'alpeak.openAway'
export function openAwaySheet(from?: string, until?: string) {
  try { sessionStorage.setItem(AWAY_KEY, JSON.stringify({ from, until })) } catch { /* private mode */ }
}
/** The Away sheet asked for, once (cleared when read). */
export function takeAwayRequest(): AwayRequest | null {
  try {
    const raw = sessionStorage.getItem(AWAY_KEY)
    if (!raw) return null
    sessionStorage.removeItem(AWAY_KEY)
    return JSON.parse(raw) as AwayRequest
  } catch { return null }
}
function kitLabel(k: AwayKit): string {
  return ({ nothing: t`No equipment`, dumbbells: t`Dumbbells`, hotel_gym: t`Hotel gym`, bands: t`Resistance bands` } as Record<AwayKit, string>)[k]
}

/** "easy" / "moderate" / "hard", in the app's language. */
function intensityWord(i: string): string {
  return ({ easy: t`easy`, moderate: t`moderate`, hard: t`hard` } as Record<string, string>)[i] ?? i
}

/** The card for a planned event: the ways to fit the week around it, best first. The way
 *  that is in the plan (`picked`: the best one, saved straight away) is lit; tapping
 *  another one switches to it, and Undo puts the week back as it was. */
/** What a change did, workout by workout: "Tue 8 Dec · Full body" then one line per
 *  exercise ("Seated cable row: 2 sets instead of 3, a bit easier"). */
export function ChangeList({ changes }: { changes: ChangedWorkout[] }) {
  return (
    <ul className="change-list" data-testid="change-list">
      {changes.map((c) => (
        <li key={c.session_id}>
          <span className="change-day">{fmtDay(c.date)} · {focusLabel(c.focus)}</span>
          {c.lines.map((l) => <span key={l} className="change-line">{l}</span>)}
        </li>
      ))}
    </ul>
  )
}

export function OptionsCard({ preview, picked, onPick, busy, conflict, onUndo, onClose, onApply, done, undone }: {
  preview: AdaptPreview
  /** The option in the plan now; null when none is (undone, or nothing saved yet). */
  picked: number | null
  onPick: (i: number) => void
  busy: boolean
  conflict?: boolean
  onUndo?: () => void
  onClose?: () => void
  /** Done with the card: the picked way stays in the plan (shown as "Apply"). */
  onApply?: () => void
  /** After Apply: the card says it's done and what changed, workout by workout. */
  done?: boolean
  /** After Apply, then Undo. */
  undone?: boolean
}) {
  const options = preview.options ?? []
  const ev = preview.event
  const inPlan = picked !== null && (options[picked]?.ops.length ?? 0) > 0
  if (done && picked !== null && options[picked]) {
    const o = options[picked]
    const kept = !undone
    return (
      <div className="diff" data-testid="event-done-card">
        <div className="diff-head">
          <Icon name={kept ? 'check' : 'sync'} size={16} /> {kept ? t`Plan updated` : t`Undone`}
          {onUndo && kept && (
            <button className="btn ghost small diff-undo" disabled={busy} onClick={onUndo}><Trans>Undo</Trans></button>
          )}
        </div>
        {/* A label that only repeats the reply above (a week written as a whole) is left out. */}
        <p className="diff-why">{o.label !== preview.rationale && <strong>{o.label}</strong>}{ev ? `${o.label !== preview.rationale ? ' · ' : ''}${eventName(ev)}, ${eventWhen(ev)}` : ''}</p>
        {kept && o.changes?.length ? <ChangeList changes={o.changes} /> : null}
        {onClose && (
          <div className="row-end">
            <button className="btn ghost small" onClick={onClose}><Trans>Close</Trans></button>
          </div>
        )}
      </div>
    )
  }
  return (
    <div className="diff" data-testid="event-options-card">
      <div className="diff-head">
        <Icon name="plan" size={16} /> {ev?.equipment ? (ev.activity && ev.activity !== 'Away' ? t`Away: ${ev.activity}` : t`Away`) : ev ? eventName(ev) : t`Fit the week`}
        {onUndo && picked !== null && options[picked]?.ops.length > 0 && (
          <button className="btn ghost small diff-undo" disabled={busy} onClick={onUndo}><Trans>Undo</Trans></button>
        )}
      </div>
      {ev && <p className="diff-why">{eventWhen(ev)}{ev.equipment ? '' : ` · ${eventMeta(ev)}`}{ev.series ? ' · ' + t`every week` : ''}</p>}
      {ev?.equipment ? (
        <>
          <p className="diff-why">{preview.note}</p>
          {options[0]?.summary.length ? (
            <ul className="away-days">{options[0].summary.map((line) => <li key={line}>{line}</li>)}</ul>
          ) : null}
        </>
      ) : options.length === 0 ? (
        <p className="diff-why">{preview.note}</p>
      ) : (
        <ul className="options" role="radiogroup" aria-label={t`Ways to fit the week`}>
          {options.map((o, j) => (
            <li key={j}>
              <button
                role="radio"
                aria-checked={picked === j}
                className={`option${picked === j ? ' on' : ''}`}
                disabled={busy}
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
      {conflict && <p className="error-text"><Trans>The plan changed since this card. Ask again.</Trans></p>}
      {inPlan && onApply ? (
        <div className="row-end">
          <button className="btn primary small" disabled={busy} onClick={onApply} data-testid="event-apply"><Trans>Apply</Trans></button>
        </div>
      ) : onClose && (
        <div className="row-end">
          <button className="btn ghost small" onClick={onClose}><Trans>Close</Trans></button>
        </div>
      )}
    </div>
  )
}

/** The preview with the picked option's ops, ready for /adapt/apply. */
export function withOption(preview: AdaptPreview, picked: number): AdaptPreview {
  const o = preview.options?.[picked]
  return o ? { ...preview, ops: o.ops, accepted: o.accepted ?? [] } : preview
}

const INTENSITY: EventIntensity[] = ['easy', 'moderate', 'hard']

/** Add something coming up: a sport the plan works around, days off, days away still
 *  training with other equipment, or days with less time for each workout. */
export function EventSheet({ onClose, onSave, busy, initial }: {
  onClose: () => void
  onSave: (body: PlannedEventIn) => void
  busy: boolean
  initial?: AwayRequest
}) {
  const [mode, setMode] = useState<'sport' | 'off' | 'away' | 'short'>(initial ? 'away' : 'sport')
  const [activity, setActivity] = useState('')
  const [date, setDate] = useState(initial?.from && initial.from > isoDay() ? initial.from : isoDay())
  const [end, setEnd] = useState(initial?.until ?? '')
  const [minutes, setMinutes] = useState('60')
  const [intensity, setIntensity] = useState<EventIntensity>('moderate')
  const [weekly, setWeekly] = useState(false)
  const [kit, setKit] = useState<AwayKit>('nothing')
  const [maxMinutes, setMaxMinutes] = useState('30')
  const stretch = mode !== 'sport'
  const ok = !!date && (stretch || activity.trim().length > 0) && (mode !== 'short' || Number(maxMinutes) >= 10)
  const save = () => onSave({
    activity: activity.trim() || (mode === 'short' ? 'short on time' : stretch ? 'Away' : ''),
    date,
    end_date: stretch && end && end > date ? end : null,
    minutes: stretch ? null : Number(minutes) || null,
    intensity,
    unavailable: mode === 'off',
    every_week: mode === 'away' || mode === 'short' ? false : weekly,
    kit: mode === 'away' ? kit : null,
    max_minutes: mode === 'short' ? Math.min(240, Number(maxMinutes)) : null,
  })
  return (
    <Sheet
      title={t`Add an event`}
      onClose={onClose}
      footer={<button className="btn primary block" disabled={!ok || busy} onClick={save}>{busy ? t`Saving…` : t`Save and fit the week`}</button>}
    >
      <div className="seg grid2" role="tablist" aria-label={t`Kind of event`}>
        <button role="tab" aria-selected={mode === 'sport'} className={mode === 'sport' ? 'on' : ''} onClick={() => setMode('sport')}><Trans>Sport or activity</Trans></button>
        <button role="tab" aria-selected={mode === 'away'} className={mode === 'away' ? 'on' : ''} onClick={() => setMode('away')}><Trans>Away</Trans></button>
        <button role="tab" aria-selected={mode === 'short'} className={mode === 'short' ? 'on' : ''} onClick={() => setMode('short')}><Trans>Less time</Trans></button>
        <button role="tab" aria-selected={mode === 'off'} className={mode === 'off' ? 'on' : ''} onClick={() => setMode('off')}><Trans>Can't train</Trans></button>
      </div>
      <label className="field" style={{ marginTop: 14 }}>
        <span>{mode === 'sport' ? t`What` : mode === 'away' ? t`Where (optional)` : t`Why (optional)`}</span>
        <input value={activity} placeholder={mode === 'sport' ? t`Bouldering, football, a long ride…` : mode === 'away' ? t`Family, a work trip, a holiday…` : mode === 'short' ? t`A busy week at work, guests…` : t`Travel, illness, a wedding…`} onChange={(e) => setActivity(e.target.value)} />
      </label>
      <div className="field-row">
        <label className="field">
          <span>{stretch ? t`From` : t`Day`}</span>
          <input type="date" value={date} min={isoDay()} onChange={(e) => setDate(e.target.value)} />
        </label>
        {stretch ? (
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
      {mode === 'away' && (
        <div className="field" role="group" aria-label={t`What you'll have there`}>
          <span><Trans>What you'll have there</Trans></span>
          <div className="chips">
            {KITS.map((k) => (
              <button key={k} className={`chip wide${kit === k ? ' on' : ''}`} aria-pressed={kit === k} onClick={() => setKit(k)}>{kitLabel(k)}</button>
            ))}
          </div>
        </div>
      )}
      {mode === 'short' && (
        <label className="field">
          <span><Trans>Minutes per workout</Trans></span>
          <input inputMode="numeric" value={maxMinutes} data-testid="event-max-minutes" onChange={(e) => setMaxMinutes(e.target.value.replace(/\D/g, ''))} />
        </label>
      )}
      {mode === 'sport' && (
        <div className="field" role="group" aria-label={t`How hard`}>
          <span><Trans>How hard</Trans></span>
          <div className="seg">
            {INTENSITY.map((i) => (
              <button key={i} className={intensity === i ? 'on' : ''} aria-pressed={intensity === i} onClick={() => setIntensity(i)}>{intensityWord(i).replace(/^./, (c) => c.toUpperCase())}</button>
            ))}
          </div>
        </div>
      )}
      {(mode === 'sport' || mode === 'off') && (
        <label className="check-row">
          <input type="checkbox" checked={weekly} onChange={(e) => setWeekly(e.target.checked)} />
          <span>{weekly ? t`Every week: the next plan is built around it too` : t`Every week`}</span>
        </label>
      )}
    </Sheet>
  )
}

/** A planned event in the Plan list, between the sessions. */
/** `sameDay`: the workout under it is on that one day, so the day isn't said twice. */
export function EventRow({ e, onOpen, sameDay = false }: { e: PlannedEvent; onOpen: () => void; sameDay?: boolean }) {
  return (
    <div className={`srow event${e.unavailable ? ' away' : ''}`}>
      <button className="srow-main" onClick={onOpen}>
        <span className="srow-date">{!sameDay && <>
          <span className="dow">{fmtDay(e.date, { weekday: 'short' })}</span>
          <span className="dnum num">{fmtDay(e.date, { day: 'numeric' })}</span>
        </>}</span>
        <span className="srow-body">
          <span className="srow-title">{eventName(e)}{e.series && <span className="pill"><Trans>Weekly</Trans></span>}</span>
          <span className="srow-sub">{e.end_date && e.end_date > e.date ? `${eventWhen(e)} · ` : ''}{eventMeta(e)}{/* A long list (a sport counted as whole-body) says nothing: left off. */}{!e.unavailable && e.muscles.length && e.muscles.length <= 3 ? ` · ${e.muscles.map(muscleName).join(', ')}` : ''}</span>
        </span>
        <span className="status event">{e.unavailable ? t`Day off` : e.equipment != null ? t`Away` : e.max_minutes ? t`Less time` : t`Sport`}</span>
      </button>
    </div>
  )
}
