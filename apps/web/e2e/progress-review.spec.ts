/** Plan › Review my progress: a line per kind of change, the exercises one tap away, and the
 *  sets land on the workouts still to do. */
import type { APIRequestContext } from '@playwright/test'

import { expect, onboard, tab, test } from './fixtures'
import { API_URL } from './env'
import type { Plan, Session } from '../src/types'

const shots = process.env.REVIEW_SHOTS

// With progress_moment on, the review comes with that screen (progress-moment.spec.ts).
const moment = async (request: APIRequestContext, mode: 'off' | null) =>
  expect((await request.put(`${API_URL}/debug/features/progress_moment`, { data: { mode } })).ok()).toBeTruthy()
test.beforeEach(async ({ request }) => moment(request, 'off'))
test.afterEach(async ({ request }) => moment(request, null))

test('the review reads at a glance, changes the workouts ahead, and can be undone', async ({ page }) => {
  await onboard(page)
  const plan = ((await (await page.request.get(`${API_URL}/plans`)).json()) as Plan[]).at(-1)!
  const read = async () => ((await (await page.request.get(`${API_URL}/plans/${plan.id}`)).json()) as Plan)
    .blocks.flatMap((b) => b.weeks.flatMap((w) => w.sessions))
  const strength = (s: Session) => s.prescriptions.filter((p) => p.rep_high && p.sets > 1)
  // The first workouts done: every rep, with room to spare, but the last exercise of the first
  // one, which took everything each time.
  const all = (await read()).filter((s) => s.status === 'planned')
  const hard = strength(all[0]).at(-1)!.exercise_id
  const done = all.slice(0, Math.ceil(all.length / 2))
  for (const s of done) {
    const entries = strength(s).map((p) => (p.exercise_id === hard
      ? { prescription_id: p.id, sets: p.sets, reps: p.rep_low, rpe: 10, weight_kg: 20 }
      : { prescription_id: p.id, sets: p.sets, reps: p.rep_high, rpe: 7, weight_kg: 20 }))
    expect((await page.request.post(`${API_URL}/plans/${plan.id}/sessions/${s.id}/log`, { data: { entries } })).ok()).toBeTruthy()
  }
  const before = await read()
  await page.reload()
  await tab(page, 'Plan').click()
  if (shots) await page.screenshot({ path: `${shots}/1-before.png` })
  await page.getByRole('button', { name: 'Plan actions' }).click()
  if (shots) await page.screenshot({ path: `${shots}/2-menu.png` })
  await page.getByRole('button', { name: 'Review my progress' }).click()

  const card = page.getByTestId('progress-review')
  await expect(card.getByText('Plan updated')).toBeVisible()
  // The tap was at the top of the page: the card comes into view by itself.
  await expect(card.getByRole('button', { name: 'Close' })).toBeInViewport()
  await expect(card.getByRole('button', { name: 'Undo' })).toBeInViewport()
  if (shots) { await page.waitForTimeout(900); await page.screenshot({ path: `${shots}/3-review.png` }) }
  await expect(card.getByText(/^You did all your reps on/)).toBeVisible()
  // Short: a line per kind of change, the names behind a tap.
  expect((await card.locator('p').first().innerText()).split('\n').length).toBeLessThanOrEqual(2)
  await expect(card.getByRole('listitem')).toHaveCount(0)
  await card.getByRole('button', { name: 'See the exercises' }).click()
  if (shots) { await page.waitForTimeout(400); await page.screenshot({ path: `${shots}/3b-exercises.png` }) }
  const names = await card.getByRole('listitem').locator('span:first-child').allTextContents()
  expect(names.length).toBeGreaterThan(1)
  expect(new Set(names).size).toBe(names.length)

  // What the card says is what the plan has: sets moved on workouts still to do, nowhere else.
  const after = await read()
  const moved = after.filter((s) => {
    const was = before.find((x) => x.id === s.id)!
    return s.prescriptions.some((p, i) => p.sets !== was.prescriptions[i].sets)
  })
  expect(moved.length).toBeGreaterThan(0)
  expect(moved.every((s) => s.status === 'planned')).toBe(true)

  await card.getByRole('button', { name: 'Undo' }).click()
  await expect(card.getByText('Your plan is back as it was.')).toBeVisible()
  if (shots) await page.screenshot({ path: `${shots}/4-undone.png` })
  expect((await read()).map((s) => s.prescriptions.map((p) => p.sets))).toEqual(before.map((s) => s.prescriptions.map((p) => p.sets)))
})

test('text scrolled up blurs away under the phone\'s clock, also right after the mountain', async ({ page }) => {
  await page.setViewportSize({ width: 412, height: 500 }) // short, so a new plan scrolls that far
  await onboard(page)
  const phone = await page.context().newCDPSession(page)
  await phone.send('Emulation.setSafeAreaInsetsOverride', { insets: { top: 40 } })
  await page.reload()
  await tab(page, 'Plan').click()
  const strip = () => page.evaluate(() => getComputedStyle(document.querySelector('.app')!, '::before').display !== 'none')
  await expect(page.getByTestId('peak')).toBeVisible()
  await expect.poll(strip).toBe(false)
  // The sheet's top is halfway up the strip: its words are next under the clock, though the
  // mountain's foot is still on the screen behind it.
  await page.evaluate(() => window.scrollTo(0, document.querySelector('.peak-sheet')!.getBoundingClientRect().top - 20))
  expect(await page.getByTestId('peak').evaluate((el) => el.getBoundingClientRect().bottom)).toBeGreaterThan(0)
  await expect.poll(strip).toBe(true)
  await page.evaluate(() => window.scrollTo(0, 0))
  await expect.poll(strip).toBe(false)
})
