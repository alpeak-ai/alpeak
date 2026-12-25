/** Back after a week or more away (switch welcome_back): Today offers to pick the plan up
 *  where they stopped; one tap puts a short, easier workout on today, with Undo. */
import type { APIRequestContext, Page } from '@playwright/test'
import { API_URL } from './env'
import { expect, onboard, tab, test } from './fixtures'

async function welcomeBack(request: APIRequestContext, mode: 'on' | null) {
  const r = await request.put(`${API_URL}/debug/features/welcome_back`, { data: { mode } })
  expect(r.ok()).toBeTruthy()
}

/** The plan started three weeks ago and nothing was done since its first workout. */
async function threeWeeksOn(page: Page, request: APIRequestContext) {
  const [plan] = await (await request.get(`${API_URL}/plans`)).json()
  const slid = await request.post(`${API_URL}/plans/${plan.id}/slide`, { data: { from_week: 1, days: -21 } })
  expect(slid.ok()).toBeTruthy()
  type Workout = { id: string; date: string }
  const weeks: { index: number; sessions: Workout[] }[] = (await slid.json()).blocks[0].weeks
  const mark = async (w: Workout, status: string) => expect((await request.post(
    `${API_URL}/plans/${plan.id}/sessions/${w.id}/status`, { data: { status } })).ok()).toBeTruthy()
  // Days before week 1 don't slide: out of the way.
  for (const w of weeks.filter((x) => x.index < 1).flatMap((x) => x.sessions)) await mark(w, 'skipped')
  const [first] = weeks.filter((x) => x.index >= 1).flatMap((x) => x.sessions).sort((x, y) => x.date.localeCompare(y.date))
  await mark(first, 'done')
  await page.reload()
}

const shot = (name: string) => process.env.BACK_SHOTS ? { path: `${process.env.BACK_SHOTS}/${name}.png`, animations: 'disabled' as const } : {}

test('back after three weeks: the plan picks up with a short workout, and Undo', async ({ page, request }) => {
  await welcomeBack(request, 'on')
  try {
    await onboard(page)
    await threeWeeksOn(page, request)
    const card = page.getByTestId('welcome-back')
    await expect(card.getByRole('heading', { name: 'Welcome back' })).toBeVisible()
    await expect(card).toContainText(/Last workout \d+ days ago/)
    await expect(page.getByText('Missed', { exact: true })).toHaveCount(0)
    await page.screenshot(shot('1-back'))
    await card.getByRole('button', { name: 'Continue with an easier workout' }).click()
    await expect(page.getByText(/^Your plan continues today and now ends on /)).toBeVisible()
    await expect(card).toHaveCount(0)
    await expect(page.getByTestId('after-sick')).toContainText('First workout back: only the main exercises')
    await page.screenshot(shot('2-picked-up'))
    await page.getByRole('button', { name: 'Undo' }).click()
    await expect(card).toBeVisible()
    await card.getByRole('button', { name: 'Keep my plan as it is' }).click()
    await expect(card).toHaveCount(0)
    await page.reload()
    await expect(tab(page, 'Today')).toBeVisible()
    await expect(card).toHaveCount(0)
    await page.screenshot(shot('3-kept'))
  } finally {
    await welcomeBack(request, null)
  }
})
