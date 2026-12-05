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

  const weekday = new Date(`${missed.date}T12:00:00Z`).toLocaleDateString('en-GB', { weekday: 'long', timeZone: 'UTC' })
  await expect(page.getByText(`${weekday}'s workout`)).toBeVisible()
  await page.getByRole('button', { name: 'Do it today' }).click()

  await expect(page.getByText('Moved to today')).toBeVisible()
  await expect(page.getByRole('button', { name: 'Start workout' })).toBeVisible()
  const stored: PlanShape = await (await page.request.get(`${API_URL}/plans/${plan.id}`)).json()
  expect(sessionsOf(stored).find((s) => s.id === missed.id)?.date).toBe(today)
})
