import { useEffect, useState } from 'react'
import type { AdaptPreview, AwayKit, ChangedWorkout, EventIntensity, PlannedEvent, PlannedEventIn } from '../types'
import { fmtDay, focusLabel, isoDay } from '../lib/plan'
import { tripPlace } from '../calendar'
import { useFeature } from '../lib/features'
import { muscleName } from '../lib/muscles'
import { Sheet } from './ui/Sheet'
import { FEATURE as TRAVEL_GYMS, GymsThere } from './TravelGyms'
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
  const there = KITS.filter((k) => KIND[k] && has.has(KIND[k])).map(kitLabel).join(', ')
  return there ? t`Training with: ${there}` : t`Training with no equipment`
}

const KITS: AwayKit[] = ['full_gym', 'dumbbells', 'bench', 'machines', 'cables', 'bands', 'nothing']
/** The equipment each answer stands for, as a saved event keeps it. */
const KIND: Partial<Record<AwayKit, string>> = { dumbbells: 'dumbbell', bench: 'bench', machines: 'machine', cables: 'cable', bands: 'bands' }
/** Answers that say it all: picking one drops the others. */
const whole = (k: AwayKit) => k === 'full_gym' || k === 'nothing'

/** Days to open the Away sheet with (the holiday check-in's tap). */
export interface AwayRequest { from?: string; until?: string }
/** Away, training at a gym there. */
export function atAGym(e: PlannedEvent): boolean {
  return !e.unavailable && !!e.equipment?.includes('barbell')
}
/** Whether `e` is on `day` (a stretch covers every day from its first to its last). */
export function eventCovers(e: PlannedEvent, day: string): boolean {
  return e.date <= day && (e.end_date ?? e.date) >= day
}

/** A day record (can't train, other equipment, less time), as opposed to a sport. */
export function isDayRecord(e: PlannedEvent): boolean {
  return e.unavailable || e.equipment != null || !!e.max_minutes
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
const DAY_KEY = 'alpeak.openDay'
/** Today opens this day's sheet next time it shows (a coach chip: "See Monday's workout"). */
export function openDaySheet(day: string) {
  try { sessionStorage.setItem(DAY_KEY, day) } catch { /* private mode */ }
}
/** The day asked for, once (cleared when read). */
export function takeDayRequest(): string | null {
  try {
    const day = sessionStorage.getItem(DAY_KEY)
    sessionStorage.removeItem(DAY_KEY)
    return day
  } catch { return null }
}
function kitLabel(k: AwayKit): string {
  return ({ full_gym: t`A full gym`, nothing: t`No equipment`, dumbbells: t`Dumbbells`, bench: t`Bench`, machines: t`Machines`, cables: t`Cables`, bands: t`Resistance bands` } as Record<AwayKit, string>)[k]
}

/** "easy" / "moderate" / "hard", in the app's language. */
function intensityWord(i: string): string {
  return ({ easy: t`easy`, moderate: t`moderate`, hard: t`hard` } as Record<string, string>)[i] ?? i
}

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

/** The workouts a written week changes, as its card lists them (a card saved before
 *  2026-12-21 kept them on its one option). */
export function weekChanges(p: AdaptPreview): ChangedWorkout[] {
  return p.changes?.length ? p.changes : (p.options?.find((o) => o.recommended) ?? p.options?.[0])?.changes ?? []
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
  const [kit, setKit] = useState<AwayKit[]>([])
  const [maxMinutes, setMaxMinutes] = useState('30')
  const stretch = mode !== 'sport'
  const ok = !!date && (stretch || activity.trim().length > 0) && (mode !== 'short' || Number(maxMinutes) >= 10) && (mode !== 'away' || (kit.length > 0 && !!end))
  // The gyms there, asked for by town: the one their calendar names, or the one they typed
  // once they're done typing.
  const travelGyms = useFeature(TRAVEL_GYMS) && mode === 'away'
  const [typed, setTyped] = useState(false)
  const [town, setTown] = useState('')
  useEffect(() => {
    if (typed) return
    let live = true
    void (travelGyms ? tripPlace(date) : Promise.resolve('')).then((p) => { if (live) { setActivity(p); setTown(p) } })
    return () => { live = false }
  }, [travelGyms, typed, date])
  // What's still needed, one thing at a time.
  const missing = mode !== 'away' || ok ? '' : !end ? t`Add your last day there to save.` : t`Pick what you'll have there to save.`
  const pick = (k: AwayKit) => setKit((was) => was.includes(k) ? was.filter((x) => x !== k) : whole(k) ? [k] : [...was.filter((x) => !whole(x)), k])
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
      title={initial ? t`Away or busy` : t`Add an event`}
      onClose={onClose}
      footer={<>
        {missing && <p className="muted foot-hint">{missing}</p>}
        <button className="btn primary block" disabled={!ok || busy} onClick={save}>{busy ? t`Saving…` : t`Save and adjust my workouts`}</button>
      </>}
    >
      <div className="seg grid2" role="tablist" aria-label={t`Kind of event`}>
        <button role="tab" aria-selected={mode === 'sport'} className={mode === 'sport' ? 'on' : ''} onClick={() => setMode('sport')}><Trans>Sport or activity</Trans></button>
        <button role="tab" aria-selected={mode === 'away'} className={mode === 'away' ? 'on' : ''} onClick={() => setMode('away')}><Trans>Away</Trans></button>
        <button role="tab" aria-selected={mode === 'short'} className={mode === 'short' ? 'on' : ''} onClick={() => setMode('short')}><Trans>Less time</Trans></button>
        <button role="tab" aria-selected={mode === 'off'} className={mode === 'off' ? 'on' : ''} onClick={() => setMode('off')}><Trans>Can't train</Trans></button>
      </div>
      <label className="field" style={{ marginTop: 14 }}>
        <span>{mode === 'sport' ? t`What` : mode === 'away' ? t`Where (optional)` : t`Why (optional)`}</span>
        <input value={activity} placeholder={mode === 'sport' ? t`Bouldering, football, a long ride…` : travelGyms ? t`Lisbon, Chamonix…` : mode === 'away' ? t`Family, a work trip, a holiday…` : mode === 'short' ? t`A busy week at work, guests…` : t`Travel, illness, a wedding…`} onChange={(e) => { setTyped(true); setActivity(e.target.value) }}
          onBlur={() => setTown(activity.trim())} onKeyDown={(e) => { if (e.key === 'Enter') e.currentTarget.blur() }} />
      </label>
      <div className="field-row">
        <label className="field">
          <span>{stretch ? t`From` : t`Day`}</span>
          <input type="date" value={date} min={isoDay()} onChange={(e) => { setDate(e.target.value); if (end && end < e.target.value) setEnd('') }} />
        </label>
        {stretch ? (
          <label className="field">
            <span>{mode === 'away' ? t`Last day there` : t`Until`}</span>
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
        <div className="field" role="group" aria-label={t`What will you have there? Pick everything that's there.`}>
          <span><Trans>What will you have there? Pick everything that's there.</Trans></span>
          <div className="chips">
            {KITS.map((k) => (
              <button key={k} className={`chip wide${kit.includes(k) ? ' on' : ''}`} aria-pressed={kit.includes(k)} onClick={() => { pick(k); setTown(activity.trim()) }}>{kitLabel(k)}</button>
            ))}
          </div>
        </div>
      )}
      {travelGyms && kit.includes('full_gym') && <GymsThere town={town} from={date} until={end} />}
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
