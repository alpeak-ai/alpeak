/** Calendar events turned into plain blocks, on the phone, before anything is sent
 *  (server: app/coach/calendar_read.py).
 *
 *  A block is only when (local time) and what kind: `busy`, `travel` or `sport`. Titles,
 *  places, notes and guests never leave the phone: the title is read here, once, to pick
 *  the kind, then dropped.
 *
 *  - Our own workouts (the "Alpeak workouts" calendar link) are left out.
 *  - An all-day event counts only as travel (a trip, a holiday away): birthdays, reminders
 *    and bank holidays don't fill a day.
 *  - Travel and sport are told by words in the title, in the languages the app speaks and
 *    the neighbours' (EN, FR, DE, IT, ES); everything else timed is just busy.
 *  - Three weeks ahead, the most the server keeps. */

export type BlockKind = 'busy' | 'travel' | 'sport'

export interface CalendarBlock {
  start: string // local time, "2026-12-19T08:00:00", no zone
  end: string
  kind: BlockKind
  all_day: boolean
}

/** What the plugin gives (only what this needs). Dates in epoch milliseconds. */
export interface PhoneEvent {
  title?: string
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

const TRAVEL = new RegExp(
  '\\b(' + [
    'flight', 'airport', 'train to', 'trip', 'travel', 'travelling', 'traveling',
    'holiday', 'holidays', 'vacation', 'away', 'hotel', 'boarding',
    'vol', 'avion', 'aéroport', 'aeroport', 'tgv', 'voyage', 'vacances', 'congés', 'conges',
    'déplacement', 'deplacement', 'séjour', 'sejour',
    'flug', 'flughafen', 'reise', 'urlaub', 'ferien',
    'volo', 'aeroporto', 'viaggio', 'vacanze',
    'vuelo', 'aeropuerto', 'viaje', 'vacaciones',
  ].join('|') + ')\\b',
  'iu',
)

const SPORT = new RegExp(
  '\\b(' + [
    'football', 'soccer', 'match', 'running', 'jogging', 'race', 'marathon', 'tennis',
    'padel', 'squash', 'badminton', 'ski', 'skiing', 'climbing', 'bouldering', 'swim',
    'swimming', 'cycling', 'bike', 'hike', 'hiking', 'yoga', 'pilates', 'basketball',
    'volleyball', 'rugby', 'hockey', 'golf', 'triathlon',
    'course à pied', 'courir', 'escalade', 'grimpe', 'natation', 'nage', 'piscine', 'vélo',
    'velo', 'randonnée', 'randonnee', 'rando', 'trail',
    'fussball', 'laufen', 'lauf', 'klettern', 'schwimmen', 'radfahren', 'wandern',
    'calcio', 'corsa', 'nuoto', 'arrampicata', 'escursione',
    'fútbol', 'futbol', 'carrera', 'natación', 'natacion', 'escalada', 'senderismo',
  ].join('|') + ')\\b',
  'iu',
)

export function kindOf(title: string, allDay: boolean): BlockKind | null {
  const words = title.trim()
  if (TRAVEL.test(words)) return 'travel'
  if (allDay) return null
  if (SPORT.test(words)) return 'sport'
  return 'busy'
}

function local(ms: number): string {
  const d = new Date(ms)
  const p = (n: number) => String(n).padStart(2, '0')
  return `${d.getFullYear()}-${p(d.getMonth() + 1)}-${p(d.getDate())}T${p(d.getHours())}:${p(d.getMinutes())}:00`
}

/** The blocks to send, from `now` to three weeks ahead, earliest first. */
/** `skip`: ids of the phone's calendars the person left out (Settings › Plan around my calendar). */
export function toBlocks(events: PhoneEvent[], now: Date = new Date(), skip: ReadonlySet<string> = new Set()): CalendarBlock[] {
  const from = now.getTime()
  const until = from + DAYS_AHEAD * 24 * 3600 * 1000
  const out: CalendarBlock[] = []
  for (const e of events) {
    if (!(e.endDate > e.startDate) || e.endDate < from || e.startDate > until) continue
    if (OWN_CALENDARS.test(e.calendarName ?? '') || OWN_TITLE.test(e.title ?? '')) continue
    if (e.calendarId && skip.has(e.calendarId)) continue
    const allDay = !!e.isAllDay
    const kind = kindOf(e.title ?? '', allDay)
    if (kind === null) continue
    out.push({ start: local(e.startDate), end: local(e.endDate), kind, all_day: allDay })
  }
  out.sort((a, b) => a.start.localeCompare(b.start))
  return out.slice(0, MAX_BLOCKS)
}
