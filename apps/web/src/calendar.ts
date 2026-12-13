/** The coach plans around the phone's calendar (phone app only; server:
 *  app/coach/calendar_read.py, behind the "calendar_feed" switch).
 *
 *  On by default once the phone allows it: the app asks the phone's permission once, at a
 *  useful moment (CalendarAsk on Today), and from then on reads the next three weeks each
 *  time it opens or comes back on screen, turns the events into plain blocks on the phone
 *  (lib/calendarBlocks.ts: when and what kind, never titles) and sends those. Taking the
 *  permission away in the phone's settings turns it off: the next time the app opens, the
 *  server is told to drop what it had. There's no other switch. */
import { Calendar } from '@capacitor/calendar'
import { dropCalendarBlocks, myFeatures, sendCalendarBlocks, type CalendarReacted } from './api'
import { DAYS_AHEAD, toBlocks } from './lib/calendarBlocks'
import { isNative } from './native'

export const FEATURE = 'calendar_feed'

export type CalendarPermission = 'granted' | 'denied' | 'prompt' | 'unavailable'

/** The person answered the in-app ask (yes or not now): it isn't shown again. */
const ASKED_KEY = 'alpeak.calendarAsked'
/** Blocks were sent from this phone (so losing the permission drops them on the server). */
const SENT_KEY = 'alpeak.calendarSent'
/** Not more often than this: opening the app twice in a minute reads the calendar once. */
const MIN_GAP_MS = 10 * 60 * 1000

let lastSync = 0
let syncing: Promise<CalendarReacted | null> | null = null

function read(key: string): string | null {
  try { return localStorage.getItem(key) } catch { return null }
}
function write(key: string, value: string | null): void {
  try { if (value === null) localStorage.removeItem(key); else localStorage.setItem(key, value) } catch { /* private mode */ }
}

/** The phone app, with the feature switched on for this person. */
export async function calendarOffered(): Promise<boolean> {
  if (!isNative) return false
  try { return !!(await myFeatures())[FEATURE] } catch { return false }
}

export async function calendarPermission(): Promise<CalendarPermission> {
  if (!isNative) return 'unavailable'
  try {
    const { readCalendar } = await Calendar.checkPermissions()
    if (readCalendar === 'granted') return 'granted'
    if (readCalendar === 'denied') return 'denied'
    return 'prompt'
  } catch {
    return 'unavailable'
  }
}

export function calendarAsked(): boolean {
  return read(ASKED_KEY) !== null
}

export function markCalendarAsked(answer: 'yes' | 'later'): void {
  write(ASKED_KEY, answer)
}

/** The phone's own prompt (read only). True when allowed. */
export async function askCalendar(): Promise<boolean> {
  try {
    const { readCalendar } = await Calendar.requestPermissions({ permissions: ['readCalendar'] })
    return readCalendar === 'granted'
  } catch {
    return false
  }
}

/** Read the next three weeks and send them as blocks; what the coach did, or null when
 *  nothing was sent (not offered, no permission, too soon, offline). Losing the
 *  permission after blocks were sent drops them on the server. */
export function syncCalendar({ force = false }: { force?: boolean } = {}): Promise<CalendarReacted | null> {
  if (syncing) return syncing
  if (!force && Date.now() - lastSync < MIN_GAP_MS) return Promise.resolve(null)
  syncing = (async () => {
    try {
      if (!(await calendarOffered())) return null
      const permission = await calendarPermission()
      if (permission !== 'granted') {
        if (read(SENT_KEY) !== null) {
          await dropCalendarBlocks()
          write(SENT_KEY, null)
        }
        return null
      }
      const now = new Date()
      const { events } = await Calendar.findEvents({
        startDate: now.getTime(), endDate: now.getTime() + DAYS_AHEAD * 24 * 3600 * 1000,
      })
      const reacted = await sendCalendarBlocks(toBlocks(events, now))
      write(SENT_KEY, '1')
      lastSync = Date.now()
      return reacted
    } catch {
      return null
    } finally {
      syncing = null
    }
  })()
  return syncing
}
