/** Plan: weeks named by date, sessions that open to their exercises, the "why". */
import { expect, onboard, tab, test } from './fixtures'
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
  await expect(page.getByRole('button', { name: 'Workout details' }).getByRole('listitem').first()).toContainText(/\d+ × \d+/)
})

test('a later week expands to show its sessions', async ({ page }) => {
  const sessions = page.getByRole('button', { name: /\d+ exercises · \d+ sets/ })
  const before = await sessions.count()
  const week = page.getByRole('button', { name: /^Week of / }).first()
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

test('an event fits the week straight away, with Undo instead of Apply', async ({ page }) => {
  // Thib, 2026-12-05: no Apply step. The best way to fit the week is saved at once; the
  // card lights it, offers the others and an Undo that puts the week back.
  const plans = await (await page.request.get(`${API_URL}/plans`)).json() as Plan[]
  const sessions = plans[plans.length - 1].blocks.flatMap((b) => b.weeks.flatMap((w) => w.sessions))
  const upcoming = sessions.filter((x) => x.status === 'planned').map((x) => x.date).sort()
  // The day before the second workout: a hard climb then wants it moved or lighter.
  const day = new Date(`${upcoming[1]}T12:00:00`)
  day.setDate(day.getDate() - 1)
  const iso = `${day.getFullYear()}-${String(day.getMonth() + 1).padStart(2, '0')}-${String(day.getDate()).padStart(2, '0')}`

  await page.getByRole('button', { name: 'Plan actions' }).click()
  await page.getByRole('button', { name: 'Add an event' }).click()
  const sheet = page.getByRole('dialog')
  await sheet.getByPlaceholder(/Bouldering/).fill('Bouldering')
  await sheet.getByLabel('Day').fill(iso)
  await sheet.getByRole('button', { name: 'Hard' }).click()
  await sheet.getByRole('button', { name: 'Save and fit the week' }).click()
  const card = page.getByTestId('event-options-card')
  await expect(card).toBeVisible()
  await expect(card.getByRole('button', { name: 'Apply' })).toHaveCount(0)
  const lit = card.getByRole('radio', { checked: true })
  await expect(lit).toHaveCount(1)
  await expect(lit).toContainText('Best')
  await card.getByRole('button', { name: 'Undo' }).click()
  await expect(card.getByRole('radio', { checked: true })).toHaveCount(0)
  await expect(card.getByRole('button', { name: 'Undo' })).toHaveCount(0)
  // Another way can still be picked after Undo: it is saved at once too.
  await card.getByRole('radio').last().click()
  await expect(card.getByRole('radio').last()).toHaveAttribute('aria-checked', 'true')
})

test('the plan is drawn as a ridge, and a week tapped on it opens below', async ({ page }) => {
  const ridge = page.getByTestId('ridge')
  await expect(ridge).toBeVisible()
  const last = ridge.locator('.ridge-weeks button').last()
  expect(Number(await last.textContent())).toBeGreaterThan(1)
  // The ridge's last week is the plan's last week.
  const head = page.locator('.week-card .week-head').last()
  await expect(head).toHaveAttribute('aria-expanded', 'false')
  await last.click()
  await expect(head).toHaveAttribute('aria-expanded', 'true')
})

test('away with no equipment changes those workouts, and removing it puts them back', async ({ page }) => {
  const plans = await (await page.request.get(`${API_URL}/plans`)).json() as Plan[]
  const plan = plans[plans.length - 1]
  const sessions = plan.blocks.flatMap((b) => b.weeks.flatMap((w) => w.sessions))
  const upcoming = sessions.filter((x) => x.status === 'planned').sort((a, b) => a.date.localeCompare(b.date))
  const first = upcoming[0]
  const before = first.prescriptions.map((p) => p.exercise_id)

  await page.getByRole('button', { name: 'Plan actions' }).click()
  await page.getByRole('button', { name: 'Add an event' }).click()
  const sheet = page.getByRole('dialog')
  await sheet.getByRole('tab', { name: 'Away' }).click()
  await sheet.getByPlaceholder(/Family/).fill('Family')
  await sheet.getByLabel('From').fill(first.date)
  await sheet.getByLabel('Until').fill(upcoming[1].date)
  await sheet.getByRole('button', { name: 'No equipment' }).click()
  await sheet.getByRole('button', { name: 'Save and fit the week' }).click()
  const card = page.getByTestId('event-options-card')
  await expect(card).toContainText('Away: Family')
  await expect(card).toContainText('with no equipment')
  await expect(card.getByRole('radio')).toHaveCount(0)
  await expect(card.getByRole('button', { name: 'Undo' })).toBeVisible()

  const changed = (await (await page.request.get(`${API_URL}/plans/${plan.id}`)).json()) as Plan
  const after = changed.blocks.flatMap((b) => b.weeks.flatMap((w) => w.sessions)).find((s) => s.id === first.id)
  expect(after?.prescriptions.map((p) => p.exercise_id)).not.toEqual(before)

  const event = changed.events![0]
  await page.request.delete(`${API_URL}/plans/${plan.id}/events/${event.id}`)
  const back = (await (await page.request.get(`${API_URL}/plans/${plan.id}`)).json()) as Plan
  const restored = back.blocks.flatMap((b) => b.weeks.flatMap((w) => w.sessions)).find((s) => s.id === first.id)
  expect(restored?.prescriptions.map((p) => p.exercise_id)).toEqual(before)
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

test('Shift schedule says what it does and moves the weeks later', async ({ page }) => {
  await page.getByRole('button', { name: 'Plan actions' }).click()
  await page.getByRole('button', { name: 'Shift schedule' }).click()
  const sheet = page.getByRole('dialog')
  await expect(sheet.getByText(/^Your workouts from (this|next) week on move 1 week later\.$/)).toBeVisible()
  for (const name of ['1 day', '2 days', '3 days', '1 week', '2 weeks']) await expect(sheet.getByRole('button', { name, exact: true })).toBeVisible()
  await sheet.getByRole('button', { name: '2 days', exact: true }).click()
  await expect(sheet.getByText(/^Your workouts from .* on move 2 days later\.$/)).toBeVisible()
  await sheet.getByRole('button', { name: 'Shift', exact: true }).click()
  await expect(page.getByText('Schedule moved 2 days later')).toBeVisible()
})
