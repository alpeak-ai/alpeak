/** "I feel good, a few more exercises": once the workout is done, "Add an exercise" offers a
 *  few that fit (or any found by name); the workout carries on with it, and it is saved
 *  with the workout. */
import { API_URL } from './env'
import { coachShowsUp, expect, onboard, startWorkout, tab, test, setDone } from './fixtures'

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
  await setDone(page)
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
  await setDone(page)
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

test('a message to the coach mid-workout says what is done and what was added', async ({ page }) => {
  await coachShowsUp(page)
  await onboard(page)
  const plans = (await (await page.request.get(`${API_URL}/plans`)).json()) as PlanShape[]
  const first = sessionsOf(plans[0])[0]
  await page.clock.install({ time: new Date(`${first.date}T09:00:00+01:00`) })
  await page.clock.resume()
  await page.reload()
  await tab(page, 'Today').click()
  await startWorkout(page)
  await setDone(page)
  await page.getByRole('button', { name: 'Finish' }).click()
  await page.getByTestId('live-summary').getByTestId('live-more').click()
  await page.getByRole('dialog', { name: 'Add an exercise' }).getByTestId('more-options').getByRole('button').first().click()
  await setDone(page)

  await page.getByTestId('live-rest').getByRole('button', { name: 'Talk to your coach' }).click()
  const sent = page.waitForRequest((r) => r.url().endsWith('/chat') && r.method() === 'POST')
  await page.getByRole('textbox', { name: 'Message' }).fill('Add some core work')
  await page.getByRole('button', { name: 'Send' }).click()
  const { live } = (await sent).postDataJSON() as { live: { session_id: string; exercises: { prescription_id: string; added?: boolean; done: number }[] } }
  expect(live.session_id).toBe(first.id)
  expect(live.exercises.find((x) => x.prescription_id === first.prescriptions[0].id)).toMatchObject({ done: 1 })
  expect(live.exercises.filter((x) => x.added)).toMatchObject([{ done: 1 }])
})

test('the coach adds an exercise once an extra one is under way: it comes after it', async ({ page }) => {
  await onboard(page)
  const plans = (await (await page.request.get(`${API_URL}/plans`)).json()) as PlanShape[]
  const first = sessionsOf(plans[0])[0]
  await page.clock.install({ time: new Date(`${first.date}T09:00:00+01:00`) })
  await page.clock.resume()
  await page.reload()
  await tab(page, 'Today').click()
  await startWorkout(page)
  const live = page.getByTestId('live-workout')
  const exercises = live.getByRole('group', { name: 'Exercises' }).getByRole('button')
  // Every planned exercise done or skipped, then one more, its first set done.
  await setDone(page)
  await page.getByTestId('live-rest').getByRole('button', { name: 'Start next set' }).click()
  const summary = page.getByTestId('live-summary')
  for (let i = 0; i < first.prescriptions.length && !(await summary.isVisible()); i++) {
    await live.getByRole('button', { name: 'Skip exercise' }).click()
  }
  await summary.getByTestId('live-more').click()
  const option = page.getByRole('dialog', { name: 'Add an exercise' }).getByTestId('more-options').getByRole('button').first()
  const extra = (await option.locator('b').textContent())!
  await option.click()
  await setDone(page)

  // The coach needs a model, so its change is put in the plan the app reads: one more
  // exercise at the end of today's planned ones, as its edit writes it.
  await page.route(`${API_URL}/plans`, async (route) => {
    const res = await route.fetch()
    const all = (await res.json()) as PlanShape[]
    const today = sessionsOf(all[0]).find((x) => x.id === first.id)!
    today.prescriptions.push({ ...today.prescriptions[0], id: 'from-coach', display_name: 'Pallof Press' })
    await route.fulfill({ response: res, json: all })
  })
  await page.reload()
  await tab(page, 'Today').click()
  await page.getByRole('button', { name: 'Back to workout', exact: true }).click()

  // Still on the extra one, its second set next, and the coach's comes after it.
  await page.getByTestId('live-rest').getByRole('button', { name: 'Start next set' }).click()
  await expect(live.getByRole('heading', { level: 1 })).toHaveText(extra)
  await expect(live.getByText(/^Set 2 of/)).toBeVisible()
  await expect(exercises.last()).toHaveAccessibleName('Pallof Press')
  await live.getByRole('button', { name: 'Skip exercise' }).click()
  await expect(live.getByRole('heading', { level: 1 })).toHaveText('Pallof Press')
  await page.unrouteAll({ behavior: 'ignoreErrors' })
})
