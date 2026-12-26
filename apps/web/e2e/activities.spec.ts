/** Workouts from a watch or phone show on the plan: a run on its own day (tap for what it
 *  meant for the plan), a strength workout on the plan workout it counted as, and the
 *  sync's details list what came in. Real upload, real sync, real matching. The plan's first
 *  workout is put where each test needs it, so they pass on every day of the week. */
import { API_URL, TZ, appNow } from './env'
import type { Page } from '@playwright/test'
import { expect, onboard, tab, test } from './fixtures'

const day = (offset: number) => new Date(appNow().getTime() + offset * 86_400_000).toLocaleDateString('en-CA', { timeZone: TZ })
const workout = (id: string, d: string, hour: number, minutes: number, sport: string) => ({
  id, sport, calories: 300,
  start: `${d}T${String(hour).padStart(2, '0')}:00:00+01:00`,
  end: `${d}T${String(hour + Math.floor(minutes / 60)).padStart(2, '0')}:${String(minutes % 60).padStart(2, '0')}:00+01:00`,
})

type S = { id: string; date: string; focus: string }
type PlanShape = { id: string; blocks: { weeks: { sessions: S[] }[] }[] }
const firstSession = (plan: PlanShape) =>
  plan.blocks.flatMap((b) => b.weeks.flatMap((w) => w.sessions)).sort((a, b) => a.date.localeCompare(b.date))[0]

/** The plan's first workout on `date`: a plan made on a Sunday starts next week, so the
 *  layout around today is the same on every day of the week. */
async function firstWorkoutOn(page: Page, date: string): Promise<{ plan: PlanShape; first: S }> {
  const plan: PlanShape = (await (await page.request.get(`${API_URL}/plans`)).json())[0]
  const first = firstSession(plan)
  if (first.date !== date) {
    const res = await page.request.post(`${API_URL}/plans/${plan.id}/sessions/${first.id}/move`, { data: { new_date: date } })
    expect(res.ok()).toBe(true)
  }
  return { plan, first }
}

async function upload(page: Page, planId: string, workouts: ReturnType<typeof workout>[]) {
  await page.request.post(`${API_URL}/integrations/health_connect/connect`)
  await page.request.post(`${API_URL}/integrations/health_connect/upload`, { data: { workouts } })
  expect((await page.request.post(`${API_URL}/sync/jobs?kind=sync&plan_id=${planId}&days=14`)).status()).toBe(202)
  // The sync runs after the response: wait for it to end.
  let job = { state: 'running', activities: [] as { name: string }[] }
  await expect.poll(async () => {
    job = await (await page.request.get(`${API_URL}/sync/jobs/latest`)).json()
    return job.state
  }).not.toBe('running')
  return job
}

test('a run shows on its day and a strength workout on the plan workout it counted as', async ({ page }) => {
  await onboard(page)
  const { plan } = await firstWorkoutOn(page, day(0))
  const job = await upload(page, plan.id, [
    workout('hc-lift', day(0), 6, 50, 'traditionalStrengthTraining'),
    workout('hc-run', day(0), 4, 60, 'running'),
  ])
  expect(job.activities.map((a) => a.name).sort()).toEqual(['Running', 'Traditional strength training'])

  await page.reload()
  await tab(page, 'Plan').click()
  await expect(page.getByText('Via Health Connect · 50 min')).toBeVisible()
  const run = page.getByRole('button', { name: /Running.*60 min · Health Connect/ })
  await expect(run).toBeVisible()
  await expect(run).toHaveAttribute('title', /^Outside your plan\./)
  await run.click()
  const sheet = page.getByRole('dialog')
  await expect(sheet.getByRole('heading', { name: 'Running' })).toBeVisible()
  await expect(sheet).toContainText('Outside your plan.')
  await expect(sheet).not.toContainText(/health_connect|observation|session_id/i)
})

test('a workout the watch wrongly counted goes back on the plan, and the next sync leaves it there', async ({ page }) => {
  await onboard(page)
  const { plan, first } = await firstWorkoutOn(page, day(1))
  const lift = [workout('hc-lift', day(0), 6, 50, 'traditionalStrengthTraining')]
  await upload(page, plan.id, lift)
  const status = async () => {
    const p = await (await page.request.get(`${API_URL}/plans/${plan.id}`)).json()
    return p.blocks.flatMap((b: { weeks: { sessions: { id: string; status: string }[] }[] }) => b.weeks.flatMap((w) => w.sessions))
      .find((s: { id: string }) => s.id === first.id).status
  }
  expect(await status()).toBe('done')

  await page.reload()
  await tab(page, 'Plan').click()
  const row = page.locator('.srow').filter({ hasText: 'Via Health Connect · 50 min' })
  await expect(row).toBeVisible()
  if (!(await page.getByRole('button', { name: 'Edit log' }).isVisible())) await row.locator('.srow-main').click()
  await page.getByRole('button', { name: 'Workout actions' }).click()
  await page.getByRole('button', { name: 'Mark as not done' }).click()
  await expect(page.getByText(/^Workout back on /)).toBeVisible()
  await expect(row).toHaveCount(0)
  expect(await status()).toBe('planned')

  await upload(page, plan.id, lift)
  expect(await status()).toBe('planned')
})

test('a strength workout done the day before counts as the next one, even before the plan starts', async ({ page }) => {
  // Set up on a Sunday, the plan starts on Monday: a workout that Sunday counts as Monday's,
  // and Monday's row shows where it came from (it once showed nothing, and the raw date).
  await onboard(page)
  const { plan, first } = await firstWorkoutOn(page, day(1))
  await upload(page, plan.id, [workout('hc-lift', day(0), 6, 50, 'traditionalStrengthTraining')])

  await page.reload()
  await tab(page, 'Plan').click()
  const row = page.locator('.srow').filter({ hasText: 'Via Health Connect · 50 min' })
  await expect(row).toBeVisible()
  await expect(row).toContainText(`${Number(day(1).slice(8))}`)
  await expect(row).not.toContainText(/\(done|\d{4}-\d{2}-\d{2}/)
  const stored: PlanShape = await (await page.request.get(`${API_URL}/plans/${plan.id}`)).json()
  const counted = stored.blocks.flatMap((b) => b.weeks.flatMap((w) => w.sessions)).find((s) => s.id === first.id)
  expect(counted?.date).toBe(day(1))
})

test('a synced workout deleted in Alpeak is gone, and the next sync leaves it out', async ({ page }) => {
  await onboard(page)
  const { plan } = await firstWorkoutOn(page, day(0))
  const both = [
    workout('hc-lift', day(0), 6, 50, 'traditionalStrengthTraining'),
    workout('hc-run', day(0), 4, 60, 'running'),
  ]
  await upload(page, plan.id, both)
  await page.reload()
  await tab(page, 'Plan').click()

  // One outside the plan: from its own sheet.
  const run = page.getByRole('button', { name: /Running.*60 min · Health Connect/ })
  await run.click()
  await page.getByRole('button', { name: 'Delete workout' }).click()
  await expect(page.getByRole('dialog')).toContainText("the next sync won't bring it back")
  await page.getByRole('button', { name: 'Delete', exact: true }).click()
  await expect(page.getByText('Workout deleted')).toBeVisible()
  await expect(run).toHaveCount(0)

  // One that ticked a plan workout off: from that workout's menu, and it is open again.
  const row = page.locator('.srow').filter({ hasText: 'Via Health Connect · 50 min' })
  await expect(row).toBeVisible()
  if (!(await page.getByRole('button', { name: 'Edit log' }).isVisible())) await row.locator('.srow-main').click()
  await page.getByRole('button', { name: 'Workout actions' }).click()
  await page.getByRole('button', { name: 'Delete the recorded workout' }).click()
  await expect(page.getByRole('dialog')).toContainText('workout will go back to not done')
  await page.getByRole('button', { name: 'Delete', exact: true }).click()
  await expect(page.getByText(/^Workout deleted, .* is back on your plan$/)).toBeVisible()
  await expect(row).toHaveCount(0)

  await upload(page, plan.id, both)
  const left = await (await page.request.get(`${API_URL}/activities?plan_id=${plan.id}`)).json()
  expect(left.activities).toEqual([])
})
