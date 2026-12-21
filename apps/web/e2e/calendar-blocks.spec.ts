/** The phone's calendar becomes plain blocks before anything leaves the phone
 *  (src/lib/calendarBlocks.ts; server: app/coach/calendar_read.py). No browser needed:
 *  this is the pure step, the plugin only hands it the events. */
import { expect, test } from '@playwright/test'
import { toBlocks, type PhoneEvent } from '../src/lib/calendarBlocks'

const NOW = new Date(2026, 11, 14, 8, 0) // Monday 14 Dec 2026, 08:00 local
const at = (day: number, h: number, m = 0) => new Date(2026, 11, day, h, m).getTime()
const ev = (title: string, start: number, end: number, extra: Partial<PhoneEvent> = {}): PhoneEvent =>
  ({ title, startDate: start, endDate: end, ...extra })

test('blocks carry times and a kind, never the title', () => {
  const blocks = toBlocks([
    ev('Dentist with Dr Martin', at(15, 18), at(15, 19)),
    ev('Flight LX 1820 to Lisbon', at(19, 7), at(19, 9, 30)),
    ev('Match de foot', at(20, 10), at(20, 12)),
  ], NOW)
  expect(blocks).toEqual([
    { start: '2026-12-15T18:00:00', end: '2026-12-15T19:00:00', kind: 'busy', all_day: false },
    { start: '2026-12-19T07:00:00', end: '2026-12-19T09:30:00', kind: 'travel', all_day: false },
    { start: '2026-12-20T10:00:00', end: '2026-12-20T12:00:00', kind: 'sport', all_day: false },
  ])
  expect(JSON.stringify(blocks)).not.toMatch(/Dentist|Martin|Lisbon|foot/i)
})

test('all-day events count only when they are a trip or holidays away', () => {
  const blocks = toBlocks([
    ev("Mum's birthday", at(16, 0), at(17, 0), { isAllDay: true }),
    ev('Vacances à Lisbonne', at(21, 0), at(24, 0), { isAllDay: true }),
    ev('Urlaub', at(28, 0), at(30, 0), { isAllDay: true }),
  ], NOW)
  expect(blocks.map((b) => [b.kind, b.all_day, b.start.slice(0, 10)])).toEqual([
    ['travel', true, '2026-12-21'],
    ['travel', true, '2026-12-28'],
  ])
})

test('our own workouts, the past and beyond three weeks are left out', () => {
  const blocks = toBlocks([
    ev('Alpeak: Full body', at(15, 18), at(15, 19)),
    ev('Lunch', at(15, 12), at(15, 13), { calendarName: 'Entraînements Alpeak' }),
    ev('Yesterday', at(13, 9), at(13, 10)),
    ev('Far away', new Date(2027, 0, 20, 9).getTime(), new Date(2027, 0, 20, 10).getTime()),
    ev('Broken', at(15, 10), at(15, 9)),
    ev('Team meeting', at(16, 9), at(16, 10)),
  ], NOW)
  expect(blocks).toEqual([
    { start: '2026-12-16T09:00:00', end: '2026-12-16T10:00:00', kind: 'busy', all_day: false },
  ])
})

test('calendars left out in Settings send nothing', () => {
  const blocks = toBlocks([
    ev('Dentist', at(15, 18), at(15, 19), { calendarId: '1' }),
    ev('Family dinner', at(16, 18), at(16, 21), { calendarId: '7' }),
  ], NOW, new Set(['7']))
  expect(blocks.map((b) => b.start.slice(0, 10))).toEqual(['2026-12-15'])
})
