/** "I feel good, a few more exercises": once the workout is done, "Add an exercise" offers a
 *  few that fit (or any found by name); the workout carries on with it, and it is saved
 *  with the workout. */
import { API_URL } from './env'
import { expect, onboard, startWorkout, tab, test } from './fixtures'

type Rx = { id: string; exercise_id: string; display_name: string; added_in_log?: boolean; actuals: unknown[] }
type PlanShape = { blocks: { weeks: { sessions: { id: string; date: string; status: string; prescriptions: Rx[] }[] }[] }[] }
const sessionsOf = (plan: PlanShape) =>
  plan.blocks.flatMap((b) => b.weeks.flatMap((w) => w.sessions)).sort((a, b) => a.date.localeCompare(b.date))

test('workout done: add an exercise, do it, saved with the workout', async ({ page }) => {
  await onboard(page)
  const plans = (await (await page.request.get(`${API_URL}/plans`)).json()) as PlanShape[]
  const first = sessionsOf(plans[0])[0]
  await page.clock.install({ time: new Date(`${first.date}T09:00:00+01:00`) })
  await page.clock.resume()
  await page.reload()
  await tab(page, 'Today').click()
  await startWorkout(page)
  const live = page.getByTestId('live-workout')
  await live.getByRole('button', { name: 'Done', exact: true }).click()
  await page.getByRole('button', { name: 'Finish' }).click()

  const summary = page.getByTestId('live-summary')
  await summary.getByTestId('live-more').click()
  const sheet = page.getByRole('dialog', { name: 'Add an exercise' })
  const option = sheet.getByTestId('more-options').getByRole('button').first()
  await expect(option).toBeVisible()
  const picked = (await option.locator('b').textContent())!
  await option.click()
  await expect(sheet).toHaveCount(0)

  // The workout carries on with it: its first set on screen.
  await expect(summary).toHaveCount(0)
  await expect(live.getByRole('heading', { level: 1 })).toHaveText(picked)
  await live.getByRole('button', { name: 'Done', exact: true }).click()
  await page.getByRole('button', { name: 'Finish' }).click()
  // How it felt: still asked for what ended the workout before, and for the added one.
  await expect(summary.getByTestId('live-feel')).toHaveCount(2)
  await expect(summary.getByRole('heading', { name: `How did ${picked} feel?` })).toBeVisible()
  await summary.getByRole('button', { name: 'Save workout' }).click()
  await expect(summary).toHaveCount(0)

  await expect.poll(async () => {
    const now = (await (await page.request.get(`${API_URL}/plans`)).json()) as PlanShape[]
    const done = sessionsOf(now[0]).find((x) => x.id === first.id)
    return done?.prescriptions.find((p) => p.added_in_log)?.display_name ?? null
  }).toBe(picked)
})
