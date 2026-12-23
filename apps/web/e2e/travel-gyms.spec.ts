/** Finding a gym on a trip (src/components/TravelGyms.tsx): the days-away sheet, the town the
 *  phone's calendar names, and Today while they're there. Google itself is never asked. */
import { expect, onboard, test, type Page } from './fixtures'
import { placeOn, readingKey, toBlocks, type PhoneEvent } from '../src/lib/calendarBlocks'

const iso = (days: number) => { const d = new Date(); d.setDate(d.getDate() + days); return `${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, '0')}-${String(d.getDate()).padStart(2, '0')}` }

async function switchedOn(page: Page) {
  await page.route('**/me/features', (r) => r.fulfill({ json: { features: { travel_gyms: true, calendar_feed: true } } }))
}
async function answersWith(page: Page, gyms: { name: string; address: string; url: string }[]): Promise<string[]> {
  const asked: string[] = []
  await page.route('**/me/gyms', (r) => { asked.push((r.request().postDataJSON() as { place: string }).place); return r.fulfill({ json: { gyms } }) })
  return asked
}
async function openAway(page: Page) {
  await page.goto('/plan')
  await page.getByRole('button', { name: 'Plan actions' }).click()
  await page.getByRole('button', { name: 'Away or busy' }).click()
  return page.getByRole('dialog')
}

test('the town of a trip is found by its first day, and never sent with the blocks', () => {
  const day = (d: number, h = 0) => new Date(2026, 11, d, h).getTime()
  const trip: PhoneEvent = { title: 'Lisbon with Ana', startDate: day(19), endDate: day(22), isAllDay: true }
  const home: PhoneEvent = { title: 'LIS-GVA', startDate: day(21, 18), endDate: day(21, 21) }
  const readings = { [readingKey(trip)]: { kind: 'travel' as const, place: 'Lisbon' }, [readingKey(home)]: { kind: 'travel' as const, place: 'Geneva' } }
  expect(placeOn([trip, home], readings, '2026-12-19')).toBe('Lisbon')
  expect(placeOn([trip, home], readings, '2026-12-21')).toBe('Lisbon')
  expect(placeOn([trip, home], readings, '2026-12-22')).toBe('')
  expect(JSON.stringify(toBlocks([trip, home], readings))).not.toMatch(/Lisbon|Geneva/)
})

test('a gym on a trip: pick it, see a few in that town, open one in Google Maps', async ({ page }) => {
  await switchedOn(page)
  const asked = await answersWith(page, [
    { name: 'Clube Um', address: 'Rua A 1, Lisboa', url: 'https://maps.google.com/?cid=1' },
    { name: 'Clube Dois', address: 'Rua B 2, Lisboa', url: 'https://maps.google.com/?cid=2' }])
  await page.goto('/')
  await onboard(page)
  const sheet = await openAway(page)
  const save = sheet.getByRole('button', { name: 'Save and adjust my workouts' })
  // Nothing is chosen for them.
  await expect(save).toBeDisabled()
  await sheet.getByRole('button', { name: 'A full gym' }).click()
  await expect(sheet.getByText('Add the town above to see gyms there.')).toBeVisible()
  const where = sheet.getByLabel('Where (optional)')
  await where.fill('Lisbon')
  await where.press('Enter')
  const gyms = sheet.getByTestId('gyms')
  await expect(gyms.getByRole('link', { name: /Clube Um/ })).toHaveAttribute('href', 'https://maps.google.com/?cid=1')
  await expect(gyms.getByText('Google Maps', { exact: true })).toBeVisible()
  await expect(gyms.getByRole('link', { name: 'See more on Google Maps' })).toHaveAttribute('href', /query=gym%20Lisbon$/)
  expect(asked).toEqual(['Lisbon'])
  // Nor is how long they're away.
  await expect(save).toBeDisabled()
  await expect(sheet.getByText('Add your last day there to save.')).toBeVisible()
  await sheet.getByLabel('Last day there').fill(iso(3))
  await expect(save).toBeEnabled()
  // A small gym: everything that's there, and "A full gym" no longer stands.
  const pressed = sheet.getByRole('group', { name: 'What will you have there?' }).locator('[aria-pressed=true]')
  await sheet.getByRole('button', { name: 'Dumbbells' }).click()
  await sheet.getByRole('button', { name: 'Machines' }).click()
  await expect(pressed).toHaveText(['Dumbbells', 'Machines'])
  await expect(gyms).toHaveCount(0)
  const sent = page.waitForRequest((r) => r.method() === 'POST' && r.url().endsWith('/events'))
  await save.click()
  expect((await sent).postDataJSON().kit).toEqual(['dumbbells', 'machines'])
})

test('no list from the server: a link to Google Maps', async ({ page }) => {
  await switchedOn(page)
  await page.route('**/me/gyms', (r) => r.fulfill({ status: 404, json: {} }))
  await page.goto('/')
  await onboard(page)
  const sheet = await openAway(page)
  await sheet.getByLabel('Where (optional)').fill('Lisbon')
  await sheet.getByRole('button', { name: 'A full gym' }).click()
  await expect(sheet.getByRole('link', { name: 'See gyms in Lisbon on Google Maps' })).toBeVisible()
})

test("the calendar's town is filled in, and theirs to change", async ({ page }) => {
  await switchedOn(page)
  await answersWith(page, [])
  await page.addInitScript(() => {
    const w = window as unknown as Record<string, unknown>
    const midnight = new Date(); midnight.setHours(0, 0, 0, 0)
    const day = 24 * 3600 * 1000
    const answers: Record<string, unknown> = {
      checkPermissions: { readCalendar: 'granted' },
      listCalendars: { calendars: [{ id: '1', name: 'Home' }] },
      findEvents: { events: [{ id: 'a', title: 'Lisbon with Ana', startDate: midnight.getTime(), endDate: midnight.getTime() + 4 * day, isAllDay: true, calendarId: '1', calendarName: 'Home' }] },
    }
    localStorage.setItem('alpeak.calendarNames', 'yes')
    w.CapacitorCustomPlatform = { name: 'android' }
    w.Capacitor = {
      PluginHeaders: [{ name: 'Calendar', methods: Object.keys(answers).map((name) => ({ name, rtype: 'promise' })) }],
      nativePromise: async (_plugin: string, method: string) => answers[method] ?? {},
    }
  })
  await page.route('**/me/calendar/read', (r) => r.fulfill({ json: { readings: [{ kind: 'travel', sport: '', effort: null, place: 'Lisbon' }] } }))
  await page.goto('/')
  await onboard(page)
  await expect.poll(() => page.evaluate(() => localStorage.getItem('alpeak.calendarReadings'))).toContain('Lisbon')
  const sheet = await openAway(page)
  const where = sheet.getByLabel('Where (optional)')
  await expect(where).toHaveValue('Lisbon')
  await where.fill('Porto')
  await sheet.getByLabel('From').fill(iso(1))
  await expect(where).toHaveValue('Porto')
})

test('Today on the trip: the gyms around them', async ({ page }) => {
  await switchedOn(page)
  await page.route(/\/plans(\/[^/]+)?$/, async (r) => {
    if (r.request().method() !== 'GET') return r.fallback()
    const res = await r.fetch()
    const body = await res.json() as unknown
    for (const p of (Array.isArray(body) ? body : [body]) as { events?: unknown[] }[]) {
      p.events = [{ id: 'trip', activity: 'Lisbon', date: iso(0), end_date: iso(3), minutes: null, intensity: 'moderate', unavailable: false, muscles: [], equipment: ['barbell', 'dumbbell', 'bench', 'machine', 'cable'] }]
    }
    await r.fulfill({ response: res, json: body })
  })
  await page.goto('/')
  await onboard(page)
  await page.goto('/today')
  const near = page.getByTestId('gyms-near')
  await expect(near).toContainText('Lisbon until')
  await expect(near).toContainText('your workouts use gym equipment')
  await expect(near.getByRole('link', { name: 'Gyms near me' })).toHaveAttribute('href', 'https://www.google.com/maps/search/?api=1&query=gym')
  await near.getByRole('button').click()
  await expect(page.getByRole('dialog').getByRole('button', { name: 'Back to a normal day' })).toBeVisible()
  // The app may still be reading the plan when the test ends.
  await page.unrouteAll({ behavior: 'ignoreErrors' })
})
