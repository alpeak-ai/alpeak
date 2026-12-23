import { useEffect, useState } from 'react'
import { plural, t } from '@lingui/core/macro'
import {
  askCalendar, calendarAsked, calendarEvents, calendarNames, calendarOffered, calendarOn, calendarPermission, calendarReadings,
  correctReading, markCalendarAsked, phoneCalendars, setCalendarNames, setCalendarOn, setSkippedCalendars, skippedCalendars,
  syncCalendar, type CalendarPermission, type PhoneCalendar,
} from '../calendar'
import { readingKey, type BlockKind, type Effort, type EventReading, type PhoneEvent } from '../lib/calendarBlocks'
import { fmtDay, isoDay } from '../lib/plan'
import { intlLocale } from '../i18n'
import { Icon } from './ui/Icon'
import { Sheet } from './ui/Sheet'
import { useStore } from '../store'

/** One card on Today, once (phone app only, feature on): may the coach plan around their
 *  calendar? "Allow" brings the phone's own prompt (iOS shows it only once), and once
 *  allowed it's on: there's no other switch, taking the permission away in the phone's
 *  settings turns it off. "Not now" hides the card for good (Settings › Calendar stays).
 *  Someone who allowed the calendar before the coach read what events are called is asked
 *  about that once, the same way; until they say yes only the hours are sent.
 *  `onSettled` tells Today the card is gone, so the next ask can come. */
export function CalendarAsk({ onSettled }: { onSettled?: () => void }) {
  const [show, setShow] = useState<'calendar' | 'names' | null>(null)
  const { reloadPlan } = useStore()
  useEffect(() => {
    let live = true
    void (async () => {
      const perm = await calendarOffered() ? await calendarPermission() : 'unavailable'
      const ask = perm === 'prompt' && !calendarAsked() ? 'calendar'
        : perm === 'granted' && calendarOn() && calendarNames() === null ? 'names' : null
      if (!live) return
      setShow(ask)
      if (!ask) onSettled?.()
    })()
    return () => { live = false }
  }, [onSettled])
  if (!show) return null
  const names = show === 'names'
  const done = () => { setShow(null); onSettled?.() }
  return (
    <section className="card compact" data-testid="calendar-ask">
      <p><strong>{names ? t`Let your coach read your calendar event names too?` : t`Plan your workouts around your calendar?`}</strong></p>
      <p className="detail">{names
        ? t`It already sees when you're busy. With the names, it can plan around your trips and other sports. AI reads each name once, and we don't keep it.`
        : t`Your coach will move workouts around your busy times, trips and other sports. AI reads each event's name once, and we don't keep it.`}</p>
      <div className="row-end">
        <button className="btn secondary" onClick={() => { if (names) setCalendarNames('no'); else markCalendarAsked('later'); done() }}>{t`Not now`}</button>
        <button className="btn primary" onClick={async () => {
          setCalendarNames('yes')
          markCalendarAsked('yes')
          done()
          if (names || await askCalendar()) {
            await syncCalendar({ force: true })
            void reloadPlan()
          }
        }}>{t`Allow`}</button>
      </div>
    </section>
  )
}

/** Settings › Training: whether the coach plans around this phone's calendar. Until the
 *  phone allows it the row asks; once allowed it opens CalendarSheet (the in-app switch and
 *  which calendars count). Refused in the phone's settings: the row says where to change it. */
export function CalendarReadRow() {
  const [perm, setPerm] = useState<CalendarPermission | null>(null)
  const [on, setOn] = useState(calendarOn)
  const [open, setOpen] = useState(false)
  const [busy, setBusy] = useState(false)
  const { backOnScreen, reloadPlan } = useStore()
  useEffect(() => {
    let live = true
    void (async () => {
      const p = await calendarOffered() ? await calendarPermission() : 'unavailable'
      if (live) setPerm(p)
    })()
    return () => { live = false }
  }, [backOnScreen])
  if (perm === null || perm === 'unavailable') return null
  const granted = perm === 'granted'
  return (
    <>
      <button className="setting" disabled={busy || perm === 'denied'} data-testid="calendar-read"
        onClick={async () => {
          if (granted) { setOpen(true); return }
          setBusy(true)
          markCalendarAsked('yes')
          if (await askCalendar()) {
            setPerm('granted')
            setCalendarOn(true)
            setOn(true)
            setOpen(true)
            await syncCalendar({ force: true })
            void reloadPlan()
          } else {
            setPerm(await calendarPermission())
          }
          setBusy(false)
        }}>
        <span className="grow">{t`Plan around my calendar`}</span>
        <span className="muted">{granted && on ? t({ message: 'On', context: 'calendar planning' }) : perm === 'denied' ? t({ message: "Off in your phone's settings", context: 'calendar planning' }) : t({ message: 'Off', context: 'calendar planning' })}</span>
        {granted && <Icon name="chevron" size={16} />}
      </button>
      {open && <CalendarSheet onSwitch={setOn} onClose={(changed) => {
        setOpen(false)
        if (changed) void syncCalendar({ force: true }).then(() => reloadPlan())
      }} />}
    </>
  )
}

/** What an event counts as, in the list below. "nothing" = a reading with no kind. */
type Counts = BlockKind | 'nothing'
const effortLabel = (e: Effort) => e === 'easy' ? t({ message: 'easy', context: 'sport effort' })
  : e === 'hard' ? t({ message: 'hard', context: 'sport effort' }) : t({ message: 'moderate', context: 'sport effort' })
/** The list opens on this many trips and sports. */
const FIRST_EVENTS = 6

/** The in-app switches (the calendar at all, and what its events are called), the phone's
 *  calendars to leave out (shared or family ones, a second account's), and what the events
 *  ahead were taken for, to put right: trips and sports, with a calendar's many meetings
 *  behind one row. Kept on this phone; the calendar is read again once,
 *  on close. */
function CalendarSheet({ onSwitch, onClose }: { onSwitch: (on: boolean) => void; onClose: (changed: boolean) => void }) {
  const [on, setOn] = useState(calendarOn)
  const [skip, setSkip] = useState(() => new Set(skippedCalendars()))
  const [calendars, setCalendars] = useState<PhoneCalendar[] | null>(null)
  const [changed, setChanged] = useState(false)
  const [names, setNames] = useState(calendarNames)
  const [events, setEvents] = useState<PhoneEvent[]>([])
  const [readings, setReadings] = useState(calendarReadings)
  // Which events open the list: set when it opens, so one being put right stays in place.
  const [listed, setListed] = useState(readings)
  const [all, setAll] = useState(false)
  const [q, setQ] = useState('')
  useEffect(() => { void phoneCalendars().then(setCalendars) }, [])
  useEffect(() => { void calendarEvents().then(setEvents).catch(() => {}) }, [skip])
  // The same event every week is one line, on its next day.
  const lines = [...new Map([...events].reverse().map((e) => [readingKey(e), e])).values()].reverse().filter((e) => e.title?.trim())
  const first = lines.filter((e) => ['travel', 'sport'].includes(listed[readingKey(e)]?.kind ?? '')).slice(0, FIRST_EVENTS)
  const others = lines.filter((e) => !first.includes(e))
  const find = q.trim().toLowerCase()
  const shown = all ? lines.filter((e) => e.title!.toLowerCase().includes(find)) : first
  const countsAs = (e: PhoneEvent): Counts => {
    const r = readings[readingKey(e)]
    return r ? r.kind ?? 'nothing' : e.isAllDay ? 'nothing' : 'busy'
  }
  const about = (e: PhoneEvent) => {
    const r: EventReading | undefined = readings[readingKey(e)]
    const start = new Date(e.startDate)
    const time = e.isAllDay ? t({ message: 'all day', context: 'calendar event' }) : start.toLocaleTimeString(intlLocale(), { hour: 'numeric', minute: '2-digit' })
    // An all-day event ends at the midnight after its last day.
    const days = [...new Set([start, new Date(e.endDate - 1)].map((d) => fmtDay(isoDay(d))))].join(' – ')
    return [days, time, ...(r?.kind === 'sport' ? [r.sport, r.effort && effortLabel(r.effort)] : [])].filter(Boolean).join(' · ')
  }
  const close = () => onClose(changed)
  return (
    <Sheet title={t`Your calendar`} onClose={close}>
      <div className="card settings-card">
        <button className="setting" role="switch" aria-checked={on} data-testid="calendar-on"
          onClick={() => { setCalendarOn(!on); setOn(!on); onSwitch(!on); setChanged(true) }}>
          <span className="grow">{t`Plan around my calendar`}</span>
        </button>
        {on && (
          <button className="setting" role="switch" aria-checked={names === 'yes'} data-testid="calendar-names"
            onClick={() => {
              const next = names === 'yes' ? 'no' : 'yes'
              setCalendarNames(next)
              setNames(next)
              setChanged(true)
              void syncCalendar({ force: true }).then(() => { setReadings(calendarReadings()); setListed(calendarReadings()) })
            }}>
            <span className="grow">{t`Let my coach read event names`}</span>
          </button>
        )}
      </div>
      <p className="detail">{!on
        ? t`Off. Your coach doesn't look at your calendar.`
        : names === 'yes'
          ? t`Your coach will move workouts around your busy times, trips and other sports. AI reads each event's name once, and we don't keep it.`
          : t`Your coach only sees when you're busy, not your trips or other sports. It ignores all-day events unless you change them below.`}</p>
      {on && calendars && calendars.length > 1 && (
        <section className="settings-group">
          <h3 className="settings-group-title">{t`Use these calendars`}</h3>
          <div className="card settings-card">
            {calendars.map((c) => (
              <button key={c.id} className="setting" role="switch" aria-checked={!skip.has(c.id)}
                onClick={() => {
                  const next = new Set(skip)
                  if (next.has(c.id)) next.delete(c.id); else next.add(c.id)
                  setSkip(next)
                  setSkippedCalendars([...next])
                  setChanged(true)
                }}>
                <span className="grow">{c.name}{c.account && <span className="muted small-note"><br />{c.account}</span>}</span>
              </button>
            ))}
          </div>
        </section>
      )}
      {on && lines.length > 0 && (
        <section className="settings-group" data-testid="calendar-events">
          <h3 className="settings-group-title">{t`What your coach plans around`}</h3>
          {all && lines.length > FIRST_EVENTS && (
            <div className="field">
              <input type="search" aria-label={t`Search events`} value={q} onChange={(e) => setQ(e.target.value)} placeholder={t`Search events`} />
            </div>
          )}
          <div className="card settings-card">
            {shown.map((e) => (
              <label key={readingKey(e)} className="setting calendar-event">
                <span className="grow">{e.title}<span className="muted small-note"><br />{about(e)}</span></span>
                <select value={countsAs(e)} onChange={(ev) => {
                  const kind = ev.target.value as Counts
                  correctReading(e, { kind: kind === 'nothing' ? null : kind })
                  setReadings(calendarReadings())
                  setChanged(true)
                }}>
                  <option value="busy">{t({ message: 'Busy', context: 'calendar event' })}</option>
                  <option value="travel">{t({ message: 'Away', context: 'calendar event' })}</option>
                  <option value="sport">{t({ message: 'Sport', context: 'calendar event' })}</option>
                  <option value="nothing">{t({ message: 'Ignore', context: 'calendar event' })}</option>
                </select>
              </label>
            ))}
            {!all && others.length > 0 && (
              <button className="setting" onClick={() => setAll(true)}><span className="grow">{first.length
                ? plural(others.length, { one: '# other event', other: '# other events' })
                : plural(others.length, { one: '# event', other: '# events' })}</span><Icon name="chevron" size={16} /></button>
            )}
          </div>
          <p className="detail">{t`Only you see this list. It comes from your phone's calendar. Change anything that's wrong.`}</p>
        </section>
      )}
    </Sheet>
  )
}
