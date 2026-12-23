/** Calendar events turned into plain blocks, on the phone (server:
 *  app/coach/calendar_read.py).
 *
 *  A block is when (local time) and what kind: `busy`, `travel` or `sport`, with the sport
 *  and how hard it is. What an event is comes from its reading: the coach's model reads
 *  the event's name once (app/coach/calendar_events.py), or the person said it themselves
 *  in Settings › Plan around my calendar. The phone keeps the readings, the server doesn't
 *  keep the names.
 *
 *  - An event without a reading (names not shared, no model, offline) counts by its hours:
 *    busy when it has some, left out when it lasts all day.
 *  - Our own workouts (the "Alpeak workouts" calendar link) are left out.
 *  - Three weeks ahead, the most the server keeps. */

export type BlockKind = 'busy' | 'travel' | 'sport'

export interface CalendarBlock {
  start: string // local time, "2026-12-19T08:00:00", no zone
  end: string
  kind: BlockKind
  all_day: boolean
  sport?: string
  effort?: Effort
}

export type Effort = 'easy' | 'moderate' | 'hard'

/** What an event means for training. `kind` null: nothing to plan around. `mine`: the
 *  person said so, so it's never read again. */
export interface EventReading {
  kind: BlockKind | null
  sport?: string
  effort?: Effort | null
  /** For travel: the town the event's name says. Stays on the phone. */
  place?: string
  /** For travel: the event is where they sleep (a hotel booking), not the way there. */
  stay?: boolean
  mine?: boolean
}

export type Readings = Record<string, EventReading>

/** What the plugin gives (only what this needs). Dates in epoch milliseconds. */
export interface PhoneEvent {
  title?: string
  location?: string
  startDate: number
  endDate: number
  isAllDay?: boolean
  calendarId?: string
  calendarName?: string
}

export const DAYS_AHEAD = 21
const MAX_BLOCKS = 300

/** Our own feed's calendar, as calendar apps name it (app/coach/calendar_feed.py). */
const OWN_CALENDARS = /^(alpeak workouts|entraînements alpeak)$/i
const OWN_TITLE = /^alpeak\s*:/i

/** Events with the same name, in the same calendar, are read once ("Football" every week). */
export function readingKey(e: PhoneEvent): string {
  return JSON.stringify([e.title?.trim() ?? '', e.calendarName ?? '', !!e.isAllDay])
}

/** The events that count: well formed, from `now` to three weeks ahead, not our own
 *  workouts, not in a calendar left out (`skip`: ids, Settings › Plan around my calendar).
 *  Earliest first. */
export function upcoming(events: PhoneEvent[], now: Date = new Date(), skip: ReadonlySet<string> = new Set()): PhoneEvent[] {
  const from = now.getTime()
  const until = from + DAYS_AHEAD * 24 * 3600 * 1000
  return events
    .filter((e) => e.endDate > e.startDate && e.endDate >= from && e.startDate <= until
      && !OWN_CALENDARS.test(e.calendarName ?? '') && !OWN_TITLE.test(e.title ?? '')
      && !(e.calendarId && skip.has(e.calendarId)))
    .sort((a, b) => a.startDate - b.startDate)
}

/** One event of each kind to read, soonest first: those with a name and no reading yet. */
export function unread(events: PhoneEvent[], readings: Readings): PhoneEvent[] {
  const seen = new Set(Object.keys(readings))
  return events.filter((e) => {
    const key = readingKey(e)
    // A trip read before `stay` was asked for is read once more.
    const old = readings[key]?.kind === 'travel' && readings[key].stay === undefined && !readings[key].mine
    if (!e.title?.trim() || (seen.has(key) && !old)) return false
    seen.add(key)
    return true
  })
}

function local(ms: number): string {
  const d = new Date(ms)
  const p = (n: number) => String(n).padStart(2, '0')
  return `${d.getFullYear()}-${p(d.getMonth() + 1)}-${p(d.getDate())}T${p(d.getHours())}:${p(d.getMinutes())}:00`
}

/** The town they travel to on `day` ("2026-12-19"), as the first trip on that day says it. */
export function placeOn(events: PhoneEvent[], readings: Readings, day: string): string {
  for (const e of events) {
    const read = readings[readingKey(e)]
    if (read?.kind === 'travel' && read.place && local(e.startDate).slice(0, 10) <= day && local(e.endDate - 1).slice(0, 10) >= day) return read.place
  }
  return ''
}

/** The address where they stay between `from` and `until`, as their calendar has it: the
 *  hotel booking's, else that of a trip lasting whole days. A flight's address is an airport,
 *  so it doesn't count. */
export function stayBetween(events: PhoneEvent[], readings: Readings, from: string, until: string): string {
  const there = events.filter((e) => readings[readingKey(e)]?.kind === 'travel' && local(e.startDate).slice(0, 10) <= until && local(e.endDate - 1).slice(0, 10) >= from)
  const stay = there.find((e) => readings[readingKey(e)].stay && address(e)) ?? there.find((e) => e.isAllDay && address(e))
  return stay ? address(stay) : ''
}

function address(e: PhoneEvent): string {
  const said = (e.location ?? '').replace(/\s+/g, ' ').trim()
  return said.includes('://') ? '' : said.slice(0, 200)
}

/** The blocks to send. */
export function toBlocks(events: PhoneEvent[], readings: Readings = {}): CalendarBlock[] {
  const out: CalendarBlock[] = []
  for (const e of events) {
    const allDay = !!e.isAllDay
    const read = readings[readingKey(e)] ?? { kind: allDay ? null : 'busy' }
    if (read.kind === null) continue
    out.push({
      start: local(e.startDate), end: local(e.endDate), kind: read.kind, all_day: allDay,
      ...(read.kind === 'sport' && read.sport ? { sport: read.sport } : {}),
      ...(read.kind === 'sport' && read.effort ? { effort: read.effort } : {}),
    })
  }
  return out.slice(0, MAX_BLOCKS)
}
