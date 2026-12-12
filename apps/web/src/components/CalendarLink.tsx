import { useEffect, useState } from 'react'
import { t } from '@lingui/core/macro'
import { Trans } from '@lingui/react/macro'
import { calendarFeedUrl, getCalendarLink, newCalendarLink, stopCalendarLink, type CalendarLink } from '../api'
import { useStore } from '../store'
import { errMsg } from '../lib/sessionOps'
import { Sheet } from './ui/Sheet'
import { Icon } from './ui/Icon'

/** Workouts in their own calendar (app/coach/calendar_feed.py): a private link their
 *  calendar app subscribes to once. Nothing is read from their calendar. */
export function useCalendarLink(): [CalendarLink | null, (next: CalendarLink) => void] {
  const [link, setLink] = useState<CalendarLink | null>(null)
  const { backOnScreen } = useStore()
  useEffect(() => {
    getCalendarLink().then(setLink).catch(() => setLink(null))
  }, [backOnScreen])
  return [link, setLink]
}

export function CalendarRow({ link, onOpen }: { link: CalendarLink | null; onOpen: () => void }) {
  if (!link?.available) return null
  return (
    <button className="setting" onClick={onOpen}>
      <span className="grow"><Trans>Workouts in your calendar</Trans></span>
      {link.token && <span className="muted"><Trans>On</Trans></span>}
      <Icon name="chevron" size={16} />
    </button>
  )
}

export function CalendarSheet({ link, onChange, onClose }: {
  link: CalendarLink; onChange: (next: CalendarLink) => void; onClose: () => void
}) {
  const { offline, toast } = useStore()
  const [busy, setBusy] = useState(false)

  /** The link, made the first time they pick a way to add it. */
  async function url(): Promise<string | null> {
    if (link.token) return calendarFeedUrl(link.token)
    setBusy(true)
    try {
      const next = await newCalendarLink()
      onChange(next)
      return next.token ? calendarFeedUrl(next.token) : null
    } catch (e) {
      toast(errMsg(e), 'error')
      return null
    } finally {
      setBusy(false)
    }
  }
  const webcal = (u: string) => u.replace(/^https?:/, 'webcal:')

  return (
    <Sheet title={t`Workouts in your calendar`} onClose={onClose}>
      <p className="detail"><Trans>Your workouts show up in your calendar, and follow when the coach moves them.</Trans></p>
      <div className="calendar-actions">
        <button className="btn secondary" disabled={busy || offline} onClick={async () => {
          // Google fetches a webcal:// link over plain http, gets the redirect to https and
          // gives up: an empty calendar named after the link. Its "From URL" page with the
          // https link pasted in is the way that works.
          const u = await url()
          if (!u) return
          let copied = true
          try { await navigator.clipboard.writeText(u) } catch { copied = false }
          window.open('https://calendar.google.com/calendar/u/0/r/settings/addbyurl', '_blank', 'noopener')
          toast(copied ? t`Link copied: paste it in Google Calendar` : u)
        }}><Trans>Google Calendar</Trans></button>
        <button className="btn secondary" disabled={busy || offline} onClick={async () => {
          const u = await url()
          if (u) window.location.href = webcal(u)
        }}><Trans>Apple Calendar or Outlook</Trans></button>
        <button className="btn ghost" disabled={busy || offline} onClick={async () => {
          const u = await url()
          if (!u) return
          try { await navigator.clipboard.writeText(u); toast(t`Link copied`) } catch { toast(u) }
        }}><Trans>Copy the link</Trans></button>
      </div>
      {link.token && (
        <>
          <p className="detail muted"><Trans>Anyone with this link can see your workouts.</Trans></p>
          <button className="btn ghost" disabled={busy || offline} onClick={async () => {
            setBusy(true)
            try { onChange(await stopCalendarLink()); toast(t`Stopped`) } catch (e) { toast(errMsg(e), 'error') }
            setBusy(false)
          }}><Trans>Stop sharing</Trans></button>
        </>
      )}
    </Sheet>
  )
}
