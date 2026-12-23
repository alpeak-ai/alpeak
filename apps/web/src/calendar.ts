/** The coach plans around the phone's calendar (phone app only; server:
 *  app/coach/calendar_read.py, behind the "calendar_feed" switch).
 *
 *  On by default once the phone allows it: the app asks the phone's permission once, at a
 *  useful moment (CalendarAsk on Today), and from then on reads the next three weeks each
 *  time it opens or comes back on screen, and sends the events as plain blocks
 *  (lib/calendarBlocks.ts: when and what kind). What an event is, the coach's model reads
 *  from its name, once and only when the person agreed to that; the answer is kept here,
 *  on the phone, and can be corrected in Settings. Taking the
 *  permission away in the phone's settings, or the switch in Settings › Plan around my
 *  calendar, turns it off: the server is told to drop what it had. That sheet also leaves
 *  out calendars the person doesn't want counted (shared or family ones), on this phone. */
import { Calendar } from '@capacitor/calendar'
import { dropCalendarBlocks, myFeatures, readCalendarEvents, sendCalendarBlocks, type CalendarReacted } from './api'
import { DAYS_AHEAD, placeOn, readingKey, stayBetween, toBlocks, unread, upcoming, type EventReading, type PhoneEvent, type Readings } from './lib/calendarBlocks'
import { isNative } from './native'

export const FEATURE = 'calendar_feed'

export type CalendarPermission = 'granted' | 'denied' | 'prompt' | 'unavailable'

/** The person answered the in-app ask (yes or not now): it isn't shown again. */
const ASKED_KEY = 'alpeak.calendarAsked'
/** Blocks were sent from this phone (so losing the permission drops them on the server). */
const SENT_KEY = 'alpeak.calendarSent'
/** Switched off in the app (the phone still allows it). */
const OFF_KEY = 'alpeak.calendarOff'
/** Ids of the phone's calendars left out, as JSON. */
const SKIP_KEY = 'alpeak.calendarSkip'
/** Whether the coach may read what events are called: 'yes' or 'no', null until asked. */
const NAMES_KEY = 'alpeak.calendarNames'
/** What each event was read as, as JSON (lib/calendarBlocks.ts Readings). */
const READINGS_KEY = 'alpeak.calendarReadings'
/** The most events one request may ask about (server: calendar_events.MAX_EVENTS). */
const READ_AT_ONCE = 60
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

export function calendarOn(): boolean {
  return read(OFF_KEY) === null
}

export function setCalendarOn(on: boolean): void {
  write(OFF_KEY, on ? null : '1')
}

export function skippedCalendars(): string[] {
  try { return JSON.parse(read(SKIP_KEY) ?? '[]') as string[] } catch { return [] }
}

export function setSkippedCalendars(ids: string[]): void {
  write(SKIP_KEY, ids.length ? JSON.stringify(ids) : null)
}

export function calendarNames(): 'yes' | 'no' | null {
  return read(NAMES_KEY) as 'yes' | 'no' | null
}

export function setCalendarNames(answer: 'yes' | 'no'): void {
  write(NAMES_KEY, answer)
}

export function calendarReadings(): Readings {
  try { return JSON.parse(read(READINGS_KEY) ?? '{}') as Readings } catch { return {} }
}

/** The person says what an event is: kept, never read again. */
export function correctReading(e: PhoneEvent, reading: EventReading): void {
  write(READINGS_KEY, JSON.stringify({ ...calendarReadings(), [readingKey(e)]: { ...reading, mine: true } }))
}

/** Signing out or starting over on this phone: the names and the yes to reading them were
 *  that person's. */
export function forgetCalendarReadings(): void {
  write(NAMES_KEY, null)
  write(READINGS_KEY, null)
}

/** The next three weeks on the phone's calendar, in the calendars that count. */
export async function calendarEvents(now: Date = new Date()): Promise<PhoneEvent[]> {
  const { events } = await Calendar.findEvents({
    startDate: now.getTime(), endDate: now.getTime() + DAYS_AHEAD * 24 * 3600 * 1000,
  })
  return upcoming(events, now, new Set(skippedCalendars()))
}

/** The events' readings, asking about the new ones when the person agreed. An event that
 *  couldn't be read is asked about again next time; one that's over is forgotten. Without
 *  their yes, only what they said themselves counts. */
async function readNew(events: PhoneEvent[]): Promise<Readings> {
  const known = calendarReadings()
  if (calendarNames() !== 'yes') {
    const theirs = Object.fromEntries(Object.entries(known).filter(([, r]) => r.mine))
    write(READINGS_KEY, JSON.stringify(theirs))
    return theirs
  }
  const ahead = new Set(events.map(readingKey))
  const readings: Readings = Object.fromEntries(Object.entries(known).filter(([key, r]) => r.mine || ahead.has(key)))
  const all = unread(events, readings)
  try {
    for (let from = 0; from < all.length; from += READ_AT_ONCE) {
      const ask = all.slice(from, from + READ_AT_ONCE)
      const answers = await readCalendarEvents(ask.map((e) => ({
        title: e.title!.trim().slice(0, 200),
        // Android names a main calendar after its account: an email address says nothing here.
        calendar: e.calendarName?.includes('@') ? '' : (e.calendarName ?? '').slice(0, 100),
        all_day: !!e.isAllDay,
        minutes: Math.round((e.endDate - e.startDate) / 60_000),
      })))
      ask.forEach((e, i) => { const got = answers[i]; if (got) readings[readingKey(e)] = got })
    }
  } catch { /* not read this time: they count by their hours */ }
  write(READINGS_KEY, JSON.stringify(readings))
  return readings
}

/** The town their calendar says they travel to on `day`, or '' when it doesn't. */
export async function tripPlace(day: string): Promise<string> {
  if (!isNative || !calendarOn() || (await calendarPermission()) !== 'granted') return ''
  try { return placeOn(await calendarEvents(), calendarReadings(), day) } catch { return '' }
}

/** The address their calendar says they stay at on those days, or ''. */
export async function tripAddress(from: string, until: string): Promise<string> {
  if (!isNative || !calendarOn() || (await calendarPermission()) !== 'granted') return ''
  try { return stayBetween(await calendarEvents(), calendarReadings(), from, until) } catch { return '' }
}

export interface PhoneCalendar { id: string; name: string; account?: string }

/** The phone's calendars, by name. Android names a Google account's main calendar after
 *  the account (its address), and others after what they are, so `account` is shown only
 *  when it tells two apart. */
export async function phoneCalendars(): Promise<PhoneCalendar[]> {
  try {
    const { calendars } = await Calendar.listCalendars()
    return calendars
      .map((c) => {
        const name = c.displayName || c.name
        return { id: c.id, name, account: c.name.includes('@') && c.name !== name && !/calendar\.google\.com$/.test(c.name) ? c.name : undefined }
      })
      .sort((a, b) => a.name.localeCompare(b.name))
  } catch {
    return []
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
      if (permission !== 'granted' || !calendarOn()) {
        if (read(SENT_KEY) !== null) {
          await dropCalendarBlocks()
          write(READINGS_KEY, null)
          write(SENT_KEY, null)
        }
        return null
      }
      const events = await calendarEvents()
      const reacted = await sendCalendarBlocks(toBlocks(events, await readNew(events)))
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
