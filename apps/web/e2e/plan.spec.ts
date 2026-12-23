/** Plan: weeks named by date, sessions that open to their exercises, the "why". */
import { expect, onboard, tab, test, workoutToday } from './fixtures'
import { API_URL } from './env'
import type { Plan } from '../src/types'

test.beforeEach(async ({ page }) => {
  await onboard(page)
  await tab(page, 'Plan').click()
  await expect(page).toHaveURL(/\/plan$/)
})

test('weeks are named by date and a session opens to its exercises', async ({ page }) => {
  await expect(page.getByRole('heading', { name: 'Plan', level: 1 })).toBeVisible()
  // No "Week 2 of 4": later weeks read "Week of <date>".
  await expect(page.getByRole('button', { name: /^Week of / }).first()).toBeVisible()
  const session = page.getByRole('button', { name: /\d+ exercises · \d+ sets/ }).first()
  await session.click()
  await expect(session).toHaveAttribute('aria-expanded', 'true')
  await expect(page.getByRole('button', { name: 'Workout details' }).getByRole('listitem').first()).toContainText(/\d+ sets? · \d+(–\d+)? reps?/)
})

test('a later week expands to show its sessions', async ({ page }) => {
  const sessions = page.getByRole('button', { name: /\d+ exercises · \d+ sets/ })
  const before = await sessions.count()
  // The week's own row in the list (the climb above names weeks the same way).
  const week = page.locator('.week-head', { hasText: /Week of / }).first()
  await expect(week).toHaveAttribute('aria-expanded', 'false')
  await week.click()
  await expect(week).toHaveAttribute('aria-expanded', 'true')
  await expect.poll(() => sessions.count()).toBeGreaterThan(before)
})

test('a week opened at the bottom of the screen scrolls into view', async ({ page }) => {
  // Thib, 2026-12-08: a week near the bottom opened below the fold and the page stayed put.
  const card = page.locator('.week-card').last()
  const head = card.locator('.week-head')
  await expect(head).toHaveAttribute('aria-expanded', 'false')
  const bar = page.locator('.tabbar')
  // Park the week's header just above the tab bar, where Thib tapped it.
  const barTop = (await bar.boundingBox())!.y
  await page.evaluate(() => window.scrollTo(0, 0))
  const headBox = (await head.boundingBox())!
  await page.evaluate((y) => window.scrollTo(0, y), headBox.y + headBox.height - barTop + 8)
  const parked = (await head.boundingBox())!
  expect(parked.y + parked.height).toBeLessThanOrEqual(barTop)
  expect(parked.y + parked.height).toBeGreaterThan(barTop - 120)
  const scrolled = await page.evaluate(() => window.scrollY)

  await head.click()
  await expect(head).toHaveAttribute('aria-expanded', 'true')
  // The page scrolls by itself: the whole week shows above the tab bar, or, if it is taller
  // than the screen, its header sits at the top.
  await expect.poll(async () => {
    const b = (await card.boundingBox())!
    return b.y + b.height <= barTop + 1 || Math.abs(b.y) <= 16
  }).toBe(true)
  expect(await page.evaluate(() => window.scrollY)).toBeGreaterThan(scrolled)
  expect((await head.boundingBox())!.y).toBeGreaterThanOrEqual(0)
})

test('a week that opens in full view does not move the page', async ({ page }) => {
  await page.setViewportSize({ width: 412, height: 2400 })
  await page.evaluate(() => window.scrollTo(0, 0))
  const head = page.locator('.week-card .week-head').first()
  await expect(head).toHaveAttribute('aria-expanded', 'true')
  await head.click()
  await expect(head).toHaveAttribute('aria-expanded', 'false')
  await head.click()
  await expect(head).toHaveAttribute('aria-expanded', 'true')
  await page.waitForTimeout(500)
  expect(await page.evaluate(() => window.scrollY)).toBe(0)
})

test('"Why this plan?" explains it in plain words', async ({ page }) => {
  await page.getByRole('button', { name: 'Why this plan?' }).click()
  const sheet = page.getByRole('dialog')
  await expect(sheet).toBeVisible()
  await expect(sheet.getByRole('heading').first()).toBeVisible()
  await sheet.getByRole('button', { name: 'Close' }).click()
  await expect(page.getByRole('dialog')).toHaveCount(0)
})

test('without a model the days sheet changes nothing and says so', async ({ page }) => {
  // The weeks around what they say about their days are written by the model (the week
  // writer); the browser tests run with no key, so the sheet hears that nothing changed.
  const plans = await (await page.request.get(`${API_URL}/plans`)).json() as Plan[]
  const plan = plans[plans.length - 1]
  const upcoming = plan.blocks.flatMap((b) => b.weeks.flatMap((w) => w.sessions))
    .filter((x) => x.status === 'planned').map((x) => x.date).sort()
  await page.getByRole('button', { name: 'Plan actions' }).click()
  await page.getByRole('button', { name: 'Away or busy' }).click()
  const sheet = page.getByRole('dialog')
  await sheet.getByLabel('Where (optional)').fill('Family')
  await sheet.getByLabel('From').fill(upcoming[0])
  await sheet.getByLabel('Last day there').fill(upcoming[1])
  await sheet.getByRole('button', { name: 'No equipment' }).click()
  await sheet.getByRole('button', { name: 'Save and adjust my workouts' }).click()
  await expect(page.getByText(/nothing has changed/)).toBeVisible()
  const after = (await (await page.request.get(`${API_URL}/plans/${plan.id}`)).json()) as Plan
  expect(after.events ?? []).toHaveLength(0)
})

test('a week tapped on the mountain opens below', async ({ page }) => {
  const camps = page.getByTestId('ridge-week-mark')
  // Named as in the list, from the foot to the top: the one before the flag is the list's
  // last but one.
  const camp = camps.nth(-2)
  const head = page.locator('.week-card .week-head').nth(-2)
  await expect(head.locator('.week-title')).toContainText((await camp.textContent())!)
  await expect(head).toHaveAttribute('aria-expanded', 'false')
  await camp.click()
  await page.getByTestId('week-mark-sheet').getByRole('button', { name: 'See the week' }).click()
  await expect(head).toHaveAttribute('aria-expanded', 'true')
})

test('a link to one workout opens it on the plan', async ({ page }) => {
  // Thib, 2026-12-09: a workout on the Garmin calendar links back to it in Alpeak.
  const plans = await (await page.request.get(`${API_URL}/plans`)).json() as Plan[]
  const sessions = plans[plans.length - 1].blocks.flatMap((b) => b.weeks.flatMap((w) => w.sessions))
  const later = sessions.filter((x) => x.status === 'planned' && x.prescriptions.length > 0).at(-1)!
  await page.goto(`/plan?workout=${later.id}`)
  const sheet = page.getByRole('dialog')
  await expect(sheet).toBeVisible()
  await expect(sheet).toContainText(later.prescriptions[0].display_name)
  await expect(page).toHaveURL(/\/plan$/)
})

test('a skipped workout ahead is a rest day, and it can come back', async ({ page, request }) => {
  // Thib, 2026-12-14: a skipped Sunday still showed its workout and opened it; he wants to
  // see what he'll do, and only bring a skipped one back if he changes his mind.
  const plans = (await (await request.get(`${API_URL}/plans`)).json()) as Plan[]
  const plan = plans[plans.length - 1]
  const first = plan.blocks.flatMap((b) => b.weeks.flatMap((w) => w.sessions)).sort((a, b) => a.date.localeCompare(b.date))[0]
  await request.post(`${API_URL}/plans/${plan.id}/sessions/${first.id}/status`, { data: { status: 'skipped' } })
  await page.reload()
  const rest = page.locator('.srow.rest').first()
  await expect(rest).toContainText('Rest day')
  await expect(rest).not.toContainText(/exercises|Skipped/)
  await rest.getByRole('button').click()
  await page.getByRole('button', { name: 'Bring the workout back' }).click()
  await expect(page.locator('.srow.rest')).toHaveCount(0)
  await expect.poll(async () => {
    const after = (await (await request.get(`${API_URL}/plans/${plan.id}`)).json()) as Plan
    return after.blocks.flatMap((b) => b.weeks.flatMap((w) => w.sessions)).find((s) => s.id === first.id)?.status
  }).toBe('planned')
})

test("today's workout starts from the plan, as on Today: one Start, the log under it", async ({ page }) => {
  await workoutToday(page)
  const session = page.getByRole('button', { name: /\d+ exercises · \d+ sets/ }).first()
  await session.click()
  await expect(page.getByRole('button', { name: 'Log', exact: true })).toHaveCount(0)
  await expect(page.getByRole('button', { name: 'Already did it? Log it' })).toBeVisible()
  await page.getByRole('button', { name: 'Start workout' }).click()
  await expect(page.getByTestId('live-warm-up')).toBeVisible()
})
