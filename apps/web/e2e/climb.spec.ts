/** The plan's mountain: with the climb switch on, the flag at the top opens how many
 *  workouts are left to the hardest week, and takes you to that week. Off, it's a picture. */
import type { APIRequestContext } from '@playwright/test'
import { API_URL } from './env'
import { expect, onboard, startWorkout, tab, test } from './fixtures'

type Day = { id: string; date: string }
type PlanShape = { id: string; blocks: { weeks: { index: number; sessions: Day[] }[] }[] }

async function climb(request: APIRequestContext, mode: 'on' | 'off' | null) {
  const r = await request.put(`${API_URL}/debug/features/climb`, { data: { mode } })
  expect(r.ok()).toBeTruthy()
}

test.afterEach(async ({ page }) => { await climb(page.request, null) })

test('the flag at the end of the programme shows the workouts left and opens the last week', async ({ page }) => {
  await onboard(page)
  await climb(page.request, 'on')
  await page.reload()
  await tab(page, 'Plan').click()
  await page.getByTestId('ridge-flag').click()
  const sheet = page.getByTestId('summit-sheet')
  await expect(sheet).toContainText(/\d+ workouts? to the top/)
  await expect(sheet).toContainText('Your last workout of this programme')
  // Nothing about weights: the top is the same for every goal.
  await expect(sheet).not.toContainText('kg')
  await sheet.getByRole('button', { name: 'See the last week' }).click()
  await expect(sheet).toHaveCount(0)
  await expect(page.locator('.week-card .week-head').last()).toHaveAttribute('aria-expanded', 'true')
})

test('with the switch off, the flag is only a picture', async ({ page }) => {
  await onboard(page)
  await climb(page.request, 'off')
  await page.reload()
  await tab(page, 'Plan').click()
  await expect(page.getByTestId('ridge')).toBeVisible()
  await expect(page.getByTestId('ridge-flag')).toHaveCount(0)
})

test('the last workout of the programme is celebrated, and the flag says so after', async ({ page }) => {
  await onboard(page)
  await climb(page.request, 'on')
  const plans = (await (await page.request.get(`${API_URL}/plans`)).json()) as PlanShape[]
  const plan = plans[plans.length - 1]
  const days = plan.blocks.flatMap((b) => b.weeks.flatMap((w) => w.sessions)).sort((a, b) => a.date.localeCompare(b.date))
  const last = days[days.length - 1]
  for (const d of days.slice(0, -1)) {
    const r = await page.request.post(`${API_URL}/plans/${plan.id}/sessions/${d.id}/status`, { data: { status: 'done' } })
    expect(r.ok()).toBeTruthy()
  }
  await page.clock.install({ time: new Date(`${last.date}T09:00:00+01:00`) })
  await page.clock.resume()
  await page.reload()
  await tab(page, 'Plan').click()
  // The last week has started: the next climb shows behind the flag.
  await expect(page.getByTestId('ridge-next')).toBeVisible()
  await tab(page, 'Today').click()
  await startWorkout(page)
  await page.getByTestId('live-workout').getByRole('button', { name: 'Done', exact: true }).click()
  await page.getByRole('button', { name: 'Finish' }).click()
  const summary = page.getByTestId('live-summary')
  const moment = summary.getByTestId('climb-moment')
  await expect(moment).toContainText('You made it to the top!')
  // A plan made mid-week starts with a lead-in week (index 0): the climb counts the
  // programme's own weeks.
  const counted = plan.blocks.flatMap((b) => b.weeks).filter((w) => w.index >= 1).flatMap((w) => w.sessions).length
  await expect(moment).toContainText(`${counted} workouts, from the first to the last`)
  await expect(moment).toContainText('Your next climb starts higher')
  await summary.getByRole('button', { name: 'Save workout' }).click()
  await tab(page, 'Plan').click()
  await page.getByTestId('ridge-flag').click()
  await expect(page.getByTestId('summit-sheet')).toContainText('You made it to the top!')
})

test('each week has a marker on the climb that shows how that week went', async ({ page }) => {
  await onboard(page)
  await climb(page.request, 'on')
  const plans = (await (await page.request.get(`${API_URL}/plans`)).json()) as PlanShape[]
  const plan = plans[plans.length - 1]
  // The plan's first week (a plan made mid-week starts with a lead-in week before it).
  const first = plan.blocks.flatMap((b) => b.weeks).find((w) => w.index >= 1)!.sessions
  for (const d of first) await page.request.post(`${API_URL}/plans/${plan.id}/sessions/${d.id}/status`, { data: { status: 'done' } })
  await page.reload()
  await tab(page, 'Plan').click()
  const marks = page.getByTestId('ridge-week-mark')
  await expect(marks.first()).toHaveClass(/passed/)
  await expect(marks.nth(1)).not.toHaveClass(/passed/)
  await marks.first().click()
  const sheet = page.getByTestId('week-mark-sheet')
  await expect(sheet).toContainText('Week 1 done!')
  await expect(sheet).toContainText(/of the way up/)
  await sheet.getByRole('button', { name: 'See the week' }).click()
  await expect(sheet).toHaveCount(0)
})
