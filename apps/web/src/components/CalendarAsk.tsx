import { useEffect, useState } from 'react'
import { t } from '@lingui/core/macro'
import { askCalendar, calendarAsked, calendarOffered, calendarOn, calendarPermission, markCalendarAsked, phoneCalendars, setCalendarOn, setSkippedCalendars, skippedCalendars, syncCalendar, type CalendarPermission, type PhoneCalendar } from '../calendar'
import { Icon } from './ui/Icon'
import { Sheet } from './ui/Sheet'
import { useStore } from '../store'

/** One card on Today, once (phone app only, feature on): may the coach plan around their
 *  calendar? "Allow" brings the phone's own prompt (iOS shows it only once), and once
 *  allowed it's on: there's no other switch, taking the permission away in the phone's
 *  settings turns it off. "Not now" hides the card for good (Settings › Calendar stays).
 *  `onSettled` tells Today the card is gone, so the next ask can come. */
export function CalendarAsk({ onSettled }: { onSettled?: () => void }) {
  const [show, setShow] = useState(false)
  const { reloadPlan } = useStore()
  useEffect(() => {
    let live = true
    if (calendarAsked()) { onSettled?.(); return }
    void (async () => {
      const ok = await calendarOffered() && (await calendarPermission()) === 'prompt'
      if (!live) return
      setShow(ok)
      if (!ok) onSettled?.()
    })()
    return () => { live = false }
  }, [onSettled])
  if (!show) return null
  const done = () => { setShow(false); onSettled?.() }
  return (
    <section className="card compact" data-testid="calendar-ask">
      <p><strong>{t`Plan your workouts around your calendar?`}</strong></p>
      <p className="detail">{t`Your coach will move workouts around busy evenings and trips. The app only sees when you're busy, never what your events are.`}</p>
      <div className="row-end">
        <button className="btn secondary" onClick={() => { markCalendarAsked('later'); done() }}>{t`Not now`}</button>
        <button className="btn primary" onClick={async () => {
          markCalendarAsked('yes')
          done()
          if (await askCalendar()) {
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

/** The in-app switch, and the phone's calendars to leave out (shared or family ones, a
 *  second account's). Kept on this phone; the calendar is read again once, on close. */
function CalendarSheet({ onSwitch, onClose }: { onSwitch: (on: boolean) => void; onClose: (changed: boolean) => void }) {
  const [on, setOn] = useState(calendarOn)
  const [skip, setSkip] = useState(() => new Set(skippedCalendars()))
  const [calendars, setCalendars] = useState<PhoneCalendar[] | null>(null)
  const [changed, setChanged] = useState(false)
  useEffect(() => { void phoneCalendars().then(setCalendars) }, [])
  const close = () => onClose(changed)
  return (
    <Sheet title={t`Your calendar`} onClose={close}>
      <div className="card settings-card">
        <button className="setting" role="switch" aria-checked={on} data-testid="calendar-on"
          onClick={() => { setCalendarOn(!on); setOn(!on); onSwitch(!on); setChanged(true) }}>
          <span className="grow">{t`Plan around my calendar`}</span>
        </button>
      </div>
      <p className="detail">{on
        ? t`Your coach will move workouts around busy evenings and trips. The app only sees when you're busy, never what your events are.`
        : t`Off. Your coach doesn't look at your calendar.`}</p>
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
    </Sheet>
  )
}
