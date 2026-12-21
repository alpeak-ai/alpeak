/** "Do it today": on a rest day, the next workout can be done today instead. One tap on
 *  Today's card moves it (the rest of the plan follows on the server), and the card turns
 *  into today's workout, ready to start. */
import { API_URL } from './env'
import { expect, onboard, tab, test } from './fixtures'

type S = { id: string; date: string }
type PlanShape = { id: string; blocks: { weeks: { sessions: S[] }[] }[] }
const sessionsOf = (plan: PlanShape) =>
  plan.blocks.flatMap((b) => b.weeks.flatMap((w) => w.sessions)).sort((a, b) => a.date.localeCompare(b.date))
const dayBefore = (iso: string) => {
  const d = new Date(`${iso}T12:00:00Z`)
  d.setUTCDate(d.getUTCDate() - 1)
  return d.toISOString().slice(0, 10)
}

test('the next workout moves to today from Today\'s card, then starts', async ({ page }) => {
  await onboard(page)
  const plan: PlanShape = (await (await page.request.get(`${API_URL}/plans`)).json())[0]
  const [first, second] = sessionsOf(plan)
  // The first one was missed (skipped), and today is the rest day before the second.
  await page.request.post(`${API_URL}/plans/${plan.id}/sessions/${first.id}/status`, { data: { status: 'skipped' } })
  const today = dayBefore(second.date)
  await page.clock.install({ time: new Date(`${today}T09:00:00+01:00`) })
  await page.clock.resume()
  await page.reload()
  await tab(page, 'Today').click()

  await expect(page.getByText('Next · Tomorrow')).toBeVisible()
  await page.getByRole('button', { name: 'Do it today' }).click()

  await expect(page.getByText('Moved to today')).toBeVisible()
  await expect(page.getByRole('button', { name: 'Start workout' })).toBeVisible()
  const stored: PlanShape = await (await page.request.get(`${API_URL}/plans/${plan.id}`)).json()
  expect(sessionsOf(stored).find((s) => s.id === second.id)?.date).toBe(today)
})


const dayAfter = (iso: string) => {
  const d = new Date(`${iso}T12:00:00Z`)
  d.setUTCDate(d.getUTCDate() + 1)
  return d.toISOString().slice(0, 10)
}

test('a workout missed in the last few days is offered for today, not left behind', async ({ page }) => {
  await onboard(page)
  const plan: PlanShape = (await (await page.request.get(`${API_URL}/plans`)).json())[0]
  const all = sessionsOf(plan)
  // A workout followed by a free day: on that day it was missed (never logged or skipped).
  const i = all.findIndex((s, k) => k + 1 < all.length && all[k + 1].date > dayAfter(s.date))
  expect(i).toBeGreaterThanOrEqual(0)
  const missed = all[i]
  const today = dayAfter(missed.date)
  await page.clock.install({ time: new Date(`${today}T09:00:00+01:00`) })
  await page.clock.resume()
  await page.reload()
  await tab(page, 'Today').click()

  // Missed the day before: it says so, not the weekday, and that it was missed.
  const label = page.locator('.upnext .hero-label')
  await expect(label).toContainText("Yesterday's workout")
  await expect(label.locator('.pill')).toHaveText('Missed')
  await page.getByRole('button', { name: 'Do it today' }).click()

  await expect(page.getByText('Moved to today')).toBeVisible()
  await expect(page.getByRole('button', { name: 'Start workout' })).toBeVisible()
  const stored: PlanShape = await (await page.request.get(`${API_URL}/plans/${plan.id}`)).json()
  expect(sessionsOf(stored).find((s) => s.id === missed.id)?.date).toBe(today)
})

test('a day that strains the week is still the athlete\'s pick: it moves, with a heads-up', async ({ page }) => {
  await onboard(page)
  const plan: PlanShape = (await (await page.request.get(`${API_URL}/plans`)).json())[0]
  const all = sessionsOf(plan)
  // A workout done, then a free day, then the next: doing the next one on the free day
  // trains the same muscles two days running.
  const i = all.findIndex((s, k) => k + 1 < all.length && all[k + 1].date > dayAfter(s.date))
  expect(i).toBeGreaterThanOrEqual(0)
  const [done, next] = [all[i], all[i + 1]]
  for (const s of all.slice(0, i + 1)) {
    await page.request.post(`${API_URL}/plans/${plan.id}/sessions/${s.id}/status`, { data: { status: 'done' } })
  }
  const today = dayAfter(done.date)
  await page.clock.install({ time: new Date(`${today}T09:00:00+01:00`) })
  await page.clock.resume()
  await page.reload()
  await tab(page, 'Today').click()

  await page.getByRole('button', { name: 'Do it today' }).click()

  // No question first: it moves, and the toast says what it strains.
  await expect(page.getByText(/^Moved to today.*Heads-up: this means training the same muscles two days in a row/)).toBeVisible()
  await expect(page.getByRole('button', { name: 'Undo' })).toBeVisible()
  const stored: PlanShape = await (await page.request.get(`${API_URL}/plans/${plan.id}`)).json()
  expect(sessionsOf(stored).find((s) => s.id === next.id)?.date).toBe(today)
  expect(sessionsOf(stored)).toHaveLength(all.length)
})
