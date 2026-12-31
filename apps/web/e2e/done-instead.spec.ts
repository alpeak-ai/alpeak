/** "I did another exercise": one tap on the exercise's name, on the log screen or in the live
 *  workout, picks what was really done (the swap choices first, any exercise by name), and
 *  the log keeps it under that exercise. */
import { API_URL } from './env'
import { expect, onboard, startWorkout, tab, test, type Page, setDone } from './fixtures'

type Rx = { id: string; exercise_id: string; display_name: string; planned_exercise_id?: string | null; actuals: unknown[] }
type PlanShape = { blocks: { weeks: { sessions: { id: string; date: string; status: string; prescriptions: Rx[] }[] }[] }[] }
const sessionsOf = (plan: PlanShape) =>
  plan.blocks.flatMap((b) => b.weeks.flatMap((w) => w.sessions)).sort((a, b) => a.date.localeCompare(b.date))

async function doneSlots(page: Page): Promise<Rx[]> {
  const plans = (await (await page.request.get(`${API_URL}/plans`)).json()) as PlanShape[]
  return sessionsOf(plans[0]).filter((x) => x.status === 'done').flatMap((x) => x.prescriptions)
}

test('on the log screen: tap the name, find the exercise done, saved under it', async ({ page }) => {
  await onboard(page)
  await tab(page, 'Plan').click()
  await page.getByRole('button', { name: /\d+ exercises · \d+ sets/ }).first().click()
  await page.getByRole('button', { name: /^(Log|Already did it\? Log it)$/ }).first().click()
  const review = page.getByTestId('log-review')
  const heading = review.getByRole('heading', { level: 1 })
  const planned = (await heading.textContent())!

  await review.getByTestId('log-exercise-name').click()
  const sheet = page.getByRole('dialog', { name: 'Which exercise did you do?' })
  await expect(sheet.getByTestId('done-instead-options').getByRole('button').first()).toBeVisible()
  await sheet.getByTestId('done-instead-search').fill('decline barbell bench')
  await sheet.getByRole('button', { name: 'Decline Barbell Bench Press', exact: true }).click()
  await expect(sheet).toHaveCount(0)

  await expect(heading).toHaveText('Decline Barbell Bench Press')
  await expect(review.getByText(`Instead of ${planned}`)).toBeVisible()
  // A barbell is one load, not "kg each"; its weight is typed in, not the planned one's.
  const kg = review.getByRole('textbox', { name: 'Decline Barbell Bench Press kg' })
  await expect(review.getByText('kg', { exact: true })).toBeVisible()
  await kg.fill('60')
  await review.getByRole('button', { name: 'Save', exact: true }).click()
  await expect(review).toHaveCount(0)

  const slot = (await doneSlots(page)).find((p) => p.exercise_id === 'decline_barbell_bench_press')
  expect(slot?.planned_exercise_id).toBeTruthy()
  expect(slot?.actuals).toEqual([expect.objectContaining({ weight_kg: 60 })])

  // Reopened, it says what was done; going back to the plan's exercise is in the same list.
  await page.getByRole('button', { name: 'Workout actions' }).first().click()
  await page.getByRole('dialog').getByRole('button', { name: 'Edit log' }).click()
  await expect(heading).toHaveText('Decline Barbell Bench Press')
  await review.getByTestId('log-exercise-name').click()
  await page.getByRole('dialog', { name: 'Which exercise did you do?' }).getByRole('button', { name: `As planned: ${planned}` }).click()
  await expect(heading).toHaveText(planned)
  await expect(review.getByText(/^Instead of /)).toHaveCount(0)
})

test('in the live workout: tap the name, pick another one, logged as it', async ({ page }) => {
  await onboard(page)
  const plans = (await (await page.request.get(`${API_URL}/plans`)).json()) as PlanShape[]
  const first = sessionsOf(plans[0])[0]
  await page.clock.install({ time: new Date(`${first.date}T09:00:00+01:00`) })
  await page.clock.resume()
  await page.reload()
  await tab(page, 'Today').click()
  await startWorkout(page)
  const live = page.getByTestId('live-workout')
  const heading = live.getByRole('heading', { level: 1 })
  const planned = (await heading.textContent())!

  await live.getByTestId('live-exercise-name').click()
  const sheet = page.getByRole('dialog', { name: 'Which exercise did you do?' })
  const option = sheet.getByTestId('done-instead-options').getByRole('button').first()
  const picked = (await option.textContent())!
  await option.click()
  await expect(heading).toHaveText(picked)
  await expect(live.getByText(`Instead of ${planned}`)).toBeVisible()

  await setDone(page)
  await page.getByRole('button', { name: 'Finish' }).click()
  await page.getByTestId('live-summary').getByRole('button', { name: 'Save workout' }).click()
  await expect(page.getByTestId('live-summary')).toHaveCount(0)
  await expect.poll(async () => (await doneSlots(page)).find((p) => p.display_name === picked)?.planned_exercise_id ?? null)
    .toBeTruthy()
})

test('a Russian twist with a weight: added in one tap, saved, and filled in next time', async ({ page }) => {
  await onboard(page)
  const plans = (await (await page.request.get(`${API_URL}/plans`)).json()) as PlanShape[]
  const first = sessionsOf(plans[0])[0]
  await page.clock.install({ time: new Date(`${first.date}T09:00:00+01:00`) })
  await page.clock.resume()
  await page.reload()
  await tab(page, 'Today').click()
  await startWorkout(page)
  const live = page.getByTestId('live-workout')
  const kg = live.getByRole('textbox', { name: 'kg', exact: true })
  const twist = async (name: string) => {
    await page.getByTestId(name).click()
    const sheet = page.getByRole('dialog', { name: 'Which exercise did you do?' })
    await sheet.getByTestId('done-instead-search').fill('russian twist')
    await sheet.getByRole('button', { name: 'Russian Twist', exact: true }).click()
    await expect(sheet).toHaveCount(0)
  }
  await twist('live-exercise-name')
  await expect(live.getByRole('heading', { level: 1 })).toHaveText('Russian Twist')
  await expect(kg).toHaveCount(0)
  await expect(live.getByText(/^Bodyweight/)).toBeVisible()
  await live.getByRole('button', { name: 'Add weight' }).click()
  await kg.fill('10')
  // Cleared to type another number, the box stays.
  await kg.fill('')
  await expect(kg).toBeVisible()
  await kg.fill('8')
  await expect(live.getByRole('button', { name: 'Add weight' })).toHaveCount(0)
  await expect(live.getByText(/Bodyweight/)).toHaveCount(0)
  await expect(live.getByTestId('live-done-sets')).toContainText('Set 2: 8 kg')
  await setDone(page)
  await expect(page.getByTestId('live-next')).toContainText('8 kg')
  await page.getByRole('button', { name: 'Finish' }).click()
  await page.getByTestId('live-summary').getByRole('button', { name: 'Save workout' }).click()
  await expect.poll(async () => (await doneSlots(page)).find((p) => p.exercise_id === 'russian_twist')?.actuals)
    .toEqual([expect.objectContaining({ weight_kg: 8 })])

  // The next workout's log starts from it.
  await tab(page, 'Plan').click()
  await page.getByRole('button', { name: /^Next week .*workouts/ }).click()
  await page.getByRole('button', { name: /\d+ exercises · \d+ sets(?!.*Done)/ }).first().click()
  await page.getByRole('button', { name: /^(Log|Already did it\? Log it)$/ }).first().click()
  await twist('log-exercise-name')
  await expect(page.getByRole('textbox', { name: 'Russian Twist kg' })).toHaveValue('8')
})

test('a machine where each arm pulls its own stack: the weight is per side', async ({ page }) => {
  await onboard(page)
  const plans = (await (await page.request.get(`${API_URL}/plans`)).json()) as PlanShape[]
  const first = sessionsOf(plans[0])[0]
  await page.clock.install({ time: new Date(`${first.date}T09:00:00+01:00`) })
  await page.clock.resume()
  await page.reload()
  await tab(page, 'Today').click()
  await startWorkout(page)
  const live = page.getByTestId('live-workout')
  await live.getByTestId('live-exercise-name').click()
  const sheet = page.getByRole('dialog', { name: 'Which exercise did you do?' })
  await sheet.getByTestId('done-instead-search').fill('dual pulley')
  await sheet.getByRole('button', { name: 'Dual Pulley Row', exact: true }).click()
  await expect(live.getByRole('heading', { level: 1 })).toHaveText('Dual Pulley Row')
  const kg = live.getByRole('textbox', { name: 'kg per side', exact: true })
  await kg.fill('20')
  await setDone(page)
  await page.getByRole('button', { name: 'Finish' }).click()
  await page.getByTestId('live-summary').getByRole('button', { name: 'Save workout' }).click()
  await expect.poll(async () => (await doneSlots(page)).find((p) => p.exercise_id === 'dual_pulley_row')?.actuals)
    .toEqual([expect.objectContaining({ weight_kg: 20 })])
})
