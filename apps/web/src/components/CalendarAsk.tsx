import { useEffect, useState } from 'react'
import { t } from '@lingui/core/macro'
import { askCalendar, calendarAsked, calendarOffered, calendarPermission, markCalendarAsked, syncCalendar, type CalendarPermission } from '../calendar'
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

/** Settings › Training: whether the coach plans around this phone's calendar. Off until
 *  the phone allows it; once allowed it's on, and the phone's settings are the off switch,
 *  so this row only asks (or says where to turn it back on). */
export function CalendarReadRow() {
  const [perm, setPerm] = useState<CalendarPermission | null>(null)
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
  return (
    <button className="setting" disabled={busy || perm !== 'prompt'} data-testid="calendar-read"
      onClick={async () => {
        setBusy(true)
        markCalendarAsked('yes')
        if (await askCalendar()) {
          setPerm('granted')
          await syncCalendar({ force: true })
          void reloadPlan()
        } else {
          setPerm(await calendarPermission())
        }
        setBusy(false)
      }}>
      <span className="grow">{t`Plan around my calendar`}</span>
      <span className="muted">{perm === 'granted' ? t({ message: 'On', context: 'calendar planning' }) : perm === 'denied' ? t({ message: "Off in your phone's settings", context: 'calendar planning' }) : t({ message: 'Off', context: 'calendar planning' })}</span>
    </button>
  )
}
