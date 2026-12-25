/** Walks on the plan (switch walks, rule cardio.walks.v1): on the week beside the workouts,
 *  done with a tap and the minutes really walked, moved, and filled in by a walk the phone
 *  recorded. */
import { API_URL, TODAY, appDay } from './env'
import { expect, onboard, tab, test } from './fixtures'

type S = { id: string; date: string; status: string }
type W = { index: number; walk_minutes?: number | null; walks?: S[] }
type P = { id: string; blocks: { weeks: W[] }[] }

test('walks sit on the week, get ticked off, moved, and filled in from the phone', async ({ page, request }) => {
  await onboard(page, { goal: async (flow) => { await flow.getByRole('radio', { name: /Get fit and healthy/ }).click() } })
  const plan = async () => (await (await request.get(`${API_URL}/plans`)).json() as P[]).at(-1)!
  const walks = async () => (await plan()).blocks[0].weeks.flatMap((w) => w.walks ?? [])
  const all = await walks()
  expect(all.length).toBeGreaterThan(4)

  // One brought to today: its card, done with one tap, and the week adds it up.
  if (!all.some((w) => w.date === TODAY)) {
    expect((await request.post(`${API_URL}/plans/${(await plan()).id}/sessions/${all[0].id}/move`, { data: { new_date: TODAY } })).ok()).toBeTruthy()
  }
  await page.goto('/today')
  const card = page.getByTestId('walk-card')
  await expect(card).toContainText('Brisk walk')
  await card.getByRole('button', { name: 'I did it' }).click()
  await expect(card).toContainText('Done today')
  await expect(page.getByTestId('walk-week')).toContainText(/^Walks[1-9]\d* of \d+ min$/)

  // The minutes really walked.
  await card.getByRole('button', { name: 'Walk details' }).click()
  const sheet = page.getByRole('dialog')
  await sheet.getByLabel('How many minutes did you walk?').fill('50')
  await sheet.getByRole('button', { name: 'Save' }).click()
  await expect(card).toContainText('50 min')
  await expect(page.getByTestId('walk-week')).toContainText('50 of')

  // Another one, from the plan: its day changes.
  const next = (await walks()).filter((w) => w.date > TODAY && w.status === 'planned').sort((a, b) => a.date.localeCompare(b.date))[0]
  await tab(page, 'Plan').click()
  await page.locator('.week-head[aria-expanded="false"]').first().click()
  await page.locator('.srow', { hasText: 'Walk' }).filter({ hasNotText: 'Done' }).first().getByRole('button').click()
  await sheet.getByRole('button', { name: 'Move to another day' }).click()
  await sheet.getByLabel('New date').fill(appDay(1))
  if (next.date !== appDay(1)) {
    await sheet.getByRole('button', { name: 'Move', exact: true }).click()
    await expect.poll(async () => (await walks()).some((w) => w.date === appDay(1))).toBe(true)
  }

  // One the phone recorded: ticked on its own, saying where it came from.
  await page.request.post(`${API_URL}/integrations/health_connect/connect`)
  const at = (h: string) => `${TODAY}T${h}:00+01:00`
  await page.request.post(`${API_URL}/integrations/health_connect/upload`,
    { data: { workouts: [{ id: 'hc-walk', sport: 'walking', calories: 150, start: at('05:00'), end: at('05:38') }] } })
  await page.request.post(`${API_URL}/sync/jobs?kind=sync&plan_id=${(await plan()).id}&days=14`)
  await expect.poll(async () => (await (await page.request.get(`${API_URL}/sync/jobs/latest`)).json()).state).not.toBe('running')
  await page.goto('/today')
  await expect(card).toContainText('Via Health Connect · 38 min')
  await expect(page.getByTestId('walk-week')).toContainText('38 of')
})
