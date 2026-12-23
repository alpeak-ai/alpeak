/** The phone's calendar becomes plain blocks before anything leaves the phone
 *  (src/lib/calendarBlocks.ts; server: app/coach/calendar_read.py). The first tests need no
 *  browser: that's the pure step, the plugin only hands it the events. */
import { expect, onboard, test, type Page } from './fixtures'
import { readingKey, toBlocks, unread, upcoming, type PhoneEvent } from '../src/lib/calendarBlocks'

const NOW = new Date(2026, 11, 14, 8, 0) // Monday 14 Dec 2026, 08:00 local
const at = (day: number, h: number, m = 0) => new Date(2026, 11, day, h, m).getTime()
const ev = (title: string, start: number, end: number, extra: Partial<PhoneEvent> = {}): PhoneEvent =>
  ({ title, startDate: start, endDate: end, ...extra })

/** The phone shell as the app sees it (Capacitor's bridge), with two events in its calendar. */
async function phoneWithCalendar(page: Page) {
  await page.addInitScript(() => {
    const w = window as unknown as Record<string, unknown>
    const midnight = new Date(); midnight.setHours(24, 0, 0, 0)
    const hour = 3600 * 1000
    const day = midnight.getTime()
    const answers: Record<string, unknown> = {
      checkPermissions: { readCalendar: 'granted' },
      listCalendars: { calendars: [{ id: '1', name: 'me@example.com' }, { id: '2', name: 'Runna' }] },
      findEvents: { events: [
        { id: 'a', title: 'Budget review', startDate: day + 9 * hour, endDate: day + 10 * hour, calendarId: '1', calendarName: 'me@example.com' },
        { id: 'b', title: 'Tempo 8 km', startDate: day + 24 * hour, endDate: day + 48 * hour, isAllDay: true, calendarId: '2', calendarName: 'Runna' },
      ] },
    }
    w.CapacitorCustomPlatform = { name: 'android' }
    w.Capacitor = {
      PluginHeaders: [{ name: 'Calendar', methods: Object.keys(answers).map((name) => ({ name, rtype: 'promise' })) }],
      nativePromise: async (_plugin: string, method: string) => answers[method] ?? {},
    }
  })
}

test('blocks carry times and what the event means, never its name', () => {
  const events = [
    ev('Dentist with Dr Martin', at(15, 18), at(15, 19)),
    ev('LX 1820', at(19, 7), at(19, 9, 30)),
    ev('Tempo 8 km', at(20, 0), at(21, 0), { isAllDay: true }),
    ev("Mum's birthday", at(22, 0), at(23, 0), { isAllDay: true }),
  ]
  const blocks = toBlocks(events, {
    [readingKey(events[0])]: { kind: 'busy' },
    [readingKey(events[1])]: { kind: 'travel' },
    [readingKey(events[2])]: { kind: 'sport', sport: 'run', effort: 'hard' },
    [readingKey(events[3])]: { kind: null },
  })
  expect(blocks).toEqual([
    { start: '2026-12-15T18:00:00', end: '2026-12-15T19:00:00', kind: 'busy', all_day: false },
    { start: '2026-12-19T07:00:00', end: '2026-12-19T09:30:00', kind: 'travel', all_day: false },
    { start: '2026-12-20T00:00:00', end: '2026-12-21T00:00:00', kind: 'sport', all_day: true, sport: 'run', effort: 'hard' },
  ])
  expect(JSON.stringify(blocks)).not.toMatch(/Dentist|Martin|1820|Tempo/i)
})

test('an event nobody read counts by its hours: busy, or left out when it lasts all day', () => {
  expect(toBlocks([
    ev('Flight to Lisbon', at(19, 7), at(19, 9)),
    ev('Holiday in Lisbon', at(21, 0), at(24, 0), { isAllDay: true }),
  ]).map((b) => b.kind)).toEqual(['busy'])
})

test('the same event every week is read once, and a known or unnamed one never again', () => {
  const football = [ev('Football', at(15, 19), at(15, 21)), ev('Football', at(22, 19), at(22, 21))]
  const known = ev('Standup', at(16, 9), at(16, 10))
  expect(unread([...football, known, ev(' ', at(17, 9), at(17, 10))], { [readingKey(known)]: { kind: 'busy' } }))
    .toEqual([football[0]])
})

test('our own workouts, the past and beyond three weeks are left out', () => {
  const blocks = toBlocks(upcoming([
    ev('Alpeak: Full body', at(15, 18), at(15, 19)),
    ev('Lunch', at(15, 12), at(15, 13), { calendarName: 'Entraînements Alpeak' }),
    ev('Yesterday', at(13, 9), at(13, 10)),
    ev('Far away', new Date(2027, 0, 20, 9).getTime(), new Date(2027, 0, 20, 10).getTime()),
    ev('Broken', at(15, 10), at(15, 9)),
    ev('Team meeting', at(16, 9), at(16, 10)),
  ], NOW))
  expect(blocks).toEqual([
    { start: '2026-12-16T09:00:00', end: '2026-12-16T10:00:00', kind: 'busy', all_day: false },
  ])
})

test('calendars left out in Settings send nothing', () => {
  const blocks = toBlocks(upcoming([
    ev('Dentist', at(15, 18), at(15, 19), { calendarId: '1' }),
    ev('Family dinner', at(16, 18), at(16, 21), { calendarId: '7' }),
  ], NOW, new Set(['7'])))
  expect(blocks.map((b) => b.start.slice(0, 10))).toEqual(['2026-12-15'])
})

// --- On the phone: asked, read, put right -------------------------------------------------

test('the coach reads event names only after a yes, and the person can put one right', async ({ page }) => {
  await onboard(page)
  const asked: { title: string; calendar: string }[][] = []
  let sent: { kind: string; sport?: string }[] = []
  await page.route('**/me/features', async (route) => {
    const { features } = await (await route.fetch()).json()
    await route.fulfill({ json: { features: { ...features, calendar_feed: true } } })
  })
  await page.route('**/me/calendar/read', async (route) => {
    const { events } = route.request().postDataJSON() as { events: { title: string; calendar: string }[] }
    asked.push(events)
    await route.fulfill({ json: { readings: events.map((e) => e.title === 'Tempo 8 km' ? { kind: 'sport', sport: 'run', effort: 'hard' } : { kind: 'busy', sport: '', effort: null }) } })
  })
  await page.route('**/me/calendar/blocks', async (route) => {
    if (route.request().method() === 'PUT') sent = route.request().postDataJSON().blocks
    await route.fallback()
  })
  await phoneWithCalendar(page)
  await page.reload()
  const card = page.getByTestId('calendar-ask')
  await expect(card).toContainText('read your calendar event names too')
  await expect.poll(() => sent.length).toBe(1) // the timed one, as busy hours
  expect(asked).toEqual([])
  await card.getByRole('button', { name: 'Allow' }).click()
  await expect.poll(() => sent.map((b) => b.sport ?? b.kind).sort()).toEqual(['busy', 'run'])
  // The main calendar on Android is named after its account: the address stays here.
  expect(asked).toHaveLength(1)
  expect(asked[0].map((e) => [e.title, e.calendar])).toEqual([['Budget review', ''], ['Tempo 8 km', 'Runna']])

  await page.goto('/settings')
  await page.getByTestId('calendar-read').click()
  const events = page.getByTestId('calendar-events')
  await expect(events).toContainText('run · hard')
  // Meetings wait behind one row, however many there are.
  await expect(events).not.toContainText('Budget review')
  await events.getByRole('button', { name: '1 other event' }).click()
  await events.getByLabel(/Budget review/).selectOption('Ignore')
  await page.getByRole('dialog').getByRole('button', { name: 'Close' }).click()
  await expect.poll(() => sent.map((b) => b.kind)).toEqual(['sport'])
  expect(asked).toHaveLength(1)
})
