/** The plan's mountain: the flag at the top opens how many workouts are left to the
 *  hardest week, and takes you to that week. */
import { API_URL } from './env'
import { expect, onboard, startWorkout, tab, test, setDone } from './fixtures'

type Day = { id: string; date: string }
type PlanShape = { id: string; blocks: { weeks: { index: number; sessions: Day[] }[] }[] }

// The programme's own weeks: joining mid-week adds a lead-in week (index 0) that the climb
// leaves out.
const planWeeks = (plan: PlanShape) => plan.blocks.flatMap((b) => b.weeks).filter((w) => w.index > 0)

test('the flag at the end of the programme shows the workouts left and opens the last week', async ({ page }) => {
  await onboard(page)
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

test('the last workout of the programme is celebrated, and the flag says so after', async ({ page }) => {
  await onboard(page)
  const plans = (await (await page.request.get(`${API_URL}/plans`)).json()) as PlanShape[]
  const plan = plans[plans.length - 1]
  const days = planWeeks(plan).flatMap((w) => w.sessions).sort((a, b) => a.date.localeCompare(b.date))
  const last = days[days.length - 1]
  for (const d of days.slice(0, -1)) {
    const r = await page.request.post(`${API_URL}/plans/${plan.id}/sessions/${d.id}/status`, { data: { status: 'done' } })
    expect(r.ok()).toBeTruthy()
  }
  await page.clock.install({ time: new Date(`${last.date}T09:00:00+01:00`) })
  await page.clock.resume()
  await page.reload()
  await tab(page, 'Today').click()
  await startWorkout(page)
  await setDone(page)
  await page.getByRole('button', { name: 'Finish' }).click()
  const summary = page.getByTestId('live-summary')
  const moment = summary.getByTestId('climb-moment')
  await expect(moment).toContainText('You made it to the top!')
  await expect(moment).toContainText(new RegExp(`${days.length} workouts in \\d+ weeks`))
  await summary.getByRole('button', { name: 'Save workout' }).click()
  // Today and Plan both say what comes next, and the lighter week is behind them.
  const next = page.getByTestId('next-plan')
  await expect(next).toContainText('Your coach has your next plan ready tomorrow')
  await expect(page.getByText('fresher by next week')).toHaveCount(0)
  await tab(page, 'Plan').click()
  await expect(next).toContainText('Your coach has your next plan ready tomorrow')
  // They stand at the flag.
  const you = await page.locator('.peak-you .core').boundingBox()
  const flag = await page.getByTestId('ridge-flag').boundingBox()
  expect(Math.abs(you!.x + you!.width / 2 - (flag!.x + flag!.width / 2))).toBeLessThan(8)
  expect(Math.abs(you!.y - (flag!.y + flag!.height / 2))).toBeLessThan(24)
  await page.getByTestId('ridge-flag').click()
  await expect(page.getByTestId('summit-sheet')).toContainText('You made it to the top!')
})

test('a plan that ended with workouts missed offers the next one in one tap', async ({ page }) => {
  await onboard(page)
  const plans = (await (await page.request.get(`${API_URL}/plans`)).json()) as PlanShape[]
  const last = planWeeks(plans[plans.length - 1]).flatMap((w) => w.sessions).map((s) => s.date).sort().pop()!
  await page.clock.install({ time: new Date(new Date(`${last}T09:00:00+01:00`).getTime() + 5 * 86_400_000) })
  await page.clock.resume()
  await page.reload()
  await tab(page, 'Today').click()
  const next = page.getByTestId('next-plan')
  await expect(next).toContainText('Your plan has ended')
  // Or they pick up the one they missed; no dates left to keep.
  const back = page.getByTestId('welcome-back')
  await expect(back.getByRole('button')).toHaveText(['Continue with an easier workout'])
  if (process.env.BACK_SHOTS) await page.screenshot({ path: `${process.env.BACK_SHOTS}/ended.png`, fullPage: true })
  await next.getByRole('button', { name: 'Build my next plan' }).click()
  await expect(tab(page, 'Coach')).toHaveAttribute('aria-current', 'page')
  // No model here, so the words wait in the box (the coach sends them at once when it's up).
  await expect(page.getByRole('textbox').last()).toHaveValue('Build my next plan')
})

test('each week has a marker on the climb that shows how that week went', async ({ page }) => {
  await onboard(page)
  const plans = (await (await page.request.get(`${API_URL}/plans`)).json()) as PlanShape[]
  const plan = plans[plans.length - 1]
  const first = planWeeks(plan)[0].sessions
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
