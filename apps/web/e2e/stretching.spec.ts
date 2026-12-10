/** Short stretching workouts built into the programme for older athletes (rule
 *  mobility.sessions.v1): on a rest day Today shows one under the workout card, it starts
 *  like a workout, the week strip marks the day lightly, and the Plan tab lists it without
 *  counting it as a workout. */
import { API_URL } from './env'
import { expect, onboard, tab, test } from './fixtures'

type S = { id: string; date: string; focus: string }
type PlanShape = { id: string; blocks: { weeks: { sessions: S[]; mobility?: S[] }[] }[] }

test('an older athlete gets stretching on rest days, shown apart from workouts', async ({ page }) => {
  await onboard(page, {
    about: async (flow) => { await flow.getByRole('radio', { name: /60/ }).first().click() },
  })
  const plan: PlanShape = (await (await page.request.get(`${API_URL}/plans`)).json())[0]
  const stretches = plan.blocks.flatMap((b) => b.weeks.flatMap((w) => w.mobility ?? [])).sort((a, b) => a.date.localeCompare(b.date))
  const workouts = plan.blocks.flatMap((b) => b.weeks.flatMap((w) => w.sessions))
  expect(stretches.length).toBeGreaterThan(0)
  const day = stretches[0].date
  expect(workouts.some((w) => w.date === day)).toBe(false)
  await page.clock.install({ time: new Date(`${day}T09:00:00+01:00`) })
  await page.clock.resume()
  await page.reload()
  await tab(page, 'Today').click()

  const card = page.getByTestId('stretch-card')
  await expect(card).toBeVisible()
  await expect(card.getByRole('heading', { name: 'Stretching' })).toBeVisible()
  await expect(card.getByText(/stretches/)).toBeVisible()
  if (process.env.SHOTS) await page.screenshot({ path: `${process.env.SHOTS}/today-en.png`, fullPage: true })
  await card.getByRole('button', { name: 'Stretching details' }).click()
  await expect(page.getByRole('dialog').getByText(/stretches/).first()).toBeVisible()
  if (process.env.SHOTS) await page.screenshot({ path: `${process.env.SHOTS}/details-en.png` })
  await page.keyboard.press('Escape')

  // Done through the menu: it is logged, and no workout counts as done.
  await card.getByRole('button', { name: 'Workout actions' }).click()
  await page.getByRole('button', { name: 'Done as prescribed' }).click()
  await expect(card.getByText('Done today')).toBeVisible()
  const stored: PlanShape = await (await page.request.get(`${API_URL}/plans/${plan.id}`)).json()
  const all = stored.blocks.flatMap((b) => b.weeks.flatMap((w) => [...w.sessions, ...(w.mobility ?? [])]))
  expect(all.find((s) => s.id === stretches[0].id)).toMatchObject({ status: 'done' })
  expect(stored.blocks.flatMap((b) => b.weeks.flatMap((w) => w.sessions)).every((s) => (s as S & { status: string }).status !== 'done')).toBe(true)

  await tab(page, 'Plan').click()
  await expect(page.getByText(`0/${workouts.length}`)).toBeVisible()
  if (process.env.SHOTS) await page.screenshot({ path: `${process.env.SHOTS}/plan-en.png`, fullPage: true })
})
