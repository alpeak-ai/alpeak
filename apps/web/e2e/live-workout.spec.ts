/** The workout, live in the gym: "Start workout" on today's card runs it one exercise at a
 *  time, each set ticked off with its weight and reps filled in, a rest countdown after each
 *  set, one tap on how it felt, and a summary that saves it as the workout's log. */
import { API_URL } from './env'
import { expect, onboard, tab, test, type Page } from './fixtures'

type PlanDates = { blocks: { weeks: { sessions: { date: string }[] }[] }[] }
const sessionDates = (plan: PlanDates): string[] =>
  plan.blocks.flatMap((b) => b.weeks.flatMap((w) => w.sessions.map((s) => s.date))).sort()

/** Put the browser on the plan's first workout day, with time running from there. */
async function onFirstWorkoutDay(page: Page) {
  const plans = await (await page.request.get(`${API_URL}/plans`)).json()
  const first = sessionDates(plans[0])[0]
  await page.clock.install({ time: new Date(`${first}T09:00:00+01:00`) })
  await page.clock.resume()
  await page.reload()
  await tab(page, 'Today').click()
}

test.beforeEach(async ({ page }) => {
  await onboard(page)
  await onFirstWorkoutDay(page)
})

test('a workout runs live: sets ticked with numbers filled in, rest, how it felt, then saved', async ({ page }) => {
  await page.getByRole('button', { name: 'Start workout' }).click()
  const live = page.getByTestId('live-workout')
  await expect(live).toBeVisible()
  await expect(live.getByText(/^Exercise 1 of \d+/)).toBeVisible()

  // Reps are filled in from the plan, so a set is one tap.
  const reps = live.getByRole('textbox', { name: 'Set 1 reps' }).or(live.getByRole('textbox', { name: 'Set 1 seconds' }))
  await expect(reps).not.toHaveValue('')
  await live.getByRole('button', { name: 'Set 1 done' }).click()
  await expect(live.getByRole('button', { name: 'Set 1 done' })).toHaveAttribute('aria-pressed', 'true')

  // The rest countdown starts, and can be skipped.
  const rest = live.getByTestId('live-rest')
  await expect(rest).toBeVisible()
  await expect(rest).toContainText(/Rest \d+:\d\d/)
  await rest.getByRole('button', { name: 'Skip' }).click()
  await expect(rest).toHaveCount(0)

  // Leaving keeps the workout: it comes back where it was.
  await live.getByRole('button', { name: 'Close' }).click()
  await expect(live).toHaveCount(0)
  await page.getByRole('button', { name: 'Resume workout' }).click()
  await expect(live.getByRole('button', { name: 'Set 1 done' })).toHaveAttribute('aria-pressed', 'true')

  // Every set of the first exercise done: one tap on how it felt.
  const ticks = live.getByRole('button', { name: /^Set \d+ done$/ })
  for (let i = 1; i < (await ticks.count()); i++) {
    await ticks.nth(i).click()
    const skip = live.getByTestId('live-rest').getByRole('button', { name: 'Skip' })
    if (await skip.isVisible()) await skip.click()
  }
  const name = (await live.getByRole('heading', { level: 1 }).textContent())!
  await live.getByRole('radio', { name: 'Too easy' }).click()

  // Finish: a summary with the time, sets and the coach's line in plain words.
  await live.getByRole('button', { name: 'Finish' }).first().click()
  const summary = page.getByTestId('live-summary')
  await expect(summary.getByRole('heading', { name: 'Workout done' })).toBeVisible()
  await expect(summary.getByText(`Noted: ${name} felt easy.`, { exact: false })).toBeVisible()
  await expect(summary).not.toContainText(/RPE|reps in reserve|trait|model/i)
  await summary.getByRole('button', { name: 'Save workout' }).click()
  await expect(summary).toHaveCount(0)
  await expect(page.getByText('Done today')).toBeVisible()

  // Saved as the workout's log: "too easy" is kept as 4 reps left in the tank.
  await page.reload()
  await tab(page, 'Today').click()
  await page.getByRole('button', { name: 'Workout actions' }).click()
  await page.getByRole('dialog').getByRole('button', { name: 'Edit log' }).click()
  await expect(page.getByRole('dialog').getByRole('textbox', { name: `${name} reps left in the tank` })).toHaveValue('4')
})

test('a workout can be logged afterwards instead, and a started one discarded', async ({ page }) => {
  await expect(page.getByRole('button', { name: 'Log workout' })).toBeVisible()
  await page.getByRole('button', { name: 'Start workout' }).click()
  const live = page.getByTestId('live-workout')
  await live.getByRole('button', { name: 'Set 1 done' }).click()
  await live.getByRole('button', { name: 'Finish' }).first().click()
  await page.getByTestId('live-summary').getByRole('button', { name: 'Discard this workout' }).click()
  await expect(page.getByRole('button', { name: 'Start workout' })).toBeVisible()
  await expect(page.getByText('Done today')).toHaveCount(0)
})

test('the rest timer counts down and says go', async ({ page }) => {
  await page.getByRole('button', { name: 'Start workout' }).click()
  const live = page.getByTestId('live-workout')
  await live.getByRole('button', { name: 'Set 1 done' }).click()
  const rest = live.getByTestId('live-rest')
  await expect(rest).toContainText(/Rest \d+:\d\d/)
  const left = async () => {
    const [, m, s] = (await rest.textContent())!.match(/Rest (\d+):(\d\d)/)!
    return Number(m) * 60 + Number(s)
  }
  const before = await left()
  await rest.getByRole('button', { name: '15 seconds more' }).click()
  expect(await left()).toBeGreaterThan(before + 10)
  await page.clock.fastForward((await left()) * 1000 + 500)
  await expect(rest).toContainText('Go')
  // A few seconds later it gets out of the way.
  await page.clock.fastForward(6000)
  await expect(rest).toHaveCount(0)
})

test('a new member gets a first-guess weight, and the first set moves the rest up or down', async ({ page }) => {
  await page.getByRole('button', { name: 'Start workout' }).click()
  const live = page.getByTestId('live-workout')
  // Nothing known yet: the weight is filled in anyway, shown as a guess to try.
  const kg1 = live.getByRole('textbox', { name: 'Set 1 kg' })
  await expect(kg1).not.toHaveValue('')
  await expect(live.getByText(/Try \d+(\.\d+)? kg( per (dumbbell|kettlebell))? first/)).toBeVisible()
  const guess = Number(await kg1.inputValue())
  await live.getByRole('button', { name: 'Set 1 done' }).click()
  const fit = live.getByTestId('live-fit')
  await expect(fit.getByText('How was that weight?')).toBeVisible()
  await fit.getByRole('button', { name: 'Too light' }).click()
  await expect(fit).toHaveCount(0)
  // The sets still to do go up a step; the one done keeps what was lifted.
  await expect(kg1).toHaveValue(String(guess))
  expect(Number(await live.getByRole('textbox', { name: 'Set 2 kg' }).inputValue())).toBeGreaterThan(guess)
})
