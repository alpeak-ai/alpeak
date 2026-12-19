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

test('an event fits the week straight away; Apply says what changed, on the card and the workouts', async ({ page }) => {
  // The best way to fit the week is in the plan as soon as the card shows; the card lights
  // it, offers the others and Undo. Apply (Thib, 2026-12-13) closes the choice and says it's
  // done and what changed, workout by workout (AGENTS.md rule 13: feedback after an action).
  const plans = await (await page.request.get(`${API_URL}/plans`)).json() as Plan[]
  const sessions = plans[plans.length - 1].blocks.flatMap((b) => b.weeks.flatMap((w) => w.sessions))
  const upcoming = sessions.filter((x) => x.status === 'planned').map((x) => x.date).sort()
  // The day before the second workout: a hard climb then wants it moved or lighter.
  const day = new Date(`${upcoming[1]}T12:00:00`)
  day.setDate(day.getDate() - 1)
  const iso = `${day.getFullYear()}-${String(day.getMonth() + 1).padStart(2, '0')}-${String(day.getDate()).padStart(2, '0')}`

  await page.getByRole('button', { name: 'Plan actions' }).click()
  await page.getByRole('button', { name: 'Away or busy' }).click()
  const sheet = page.getByRole('dialog')
  await sheet.getByRole('tab', { name: 'Sport or activity' }).click()
  await sheet.getByPlaceholder(/Bouldering/).fill('Bouldering')
  await sheet.getByLabel('Day').fill(iso)
  await sheet.getByRole('button', { name: 'Hard' }).click()
  await sheet.getByRole('button', { name: 'Save and fit the week' }).click()
  const card = page.getByTestId('event-options-card')
  await expect(card).toBeVisible()
  const lit = card.getByRole('radio', { checked: true })
  await expect(lit).toHaveCount(1)
  await expect(lit).toContainText('Best')
  await expect(card.getByRole('button', { name: 'Apply' })).toBeVisible()
  await card.getByRole('button', { name: 'Undo' }).click()
  await expect(card.getByRole('radio', { checked: true })).toHaveCount(0)
  await expect(card.getByRole('button', { name: 'Undo' })).toHaveCount(0)
  // Nothing in the plan: nothing to apply, the card just closes.
  await expect(card.getByRole('button', { name: 'Apply' })).toHaveCount(0)
  await expect(card.getByRole('button', { name: 'Close' })).toBeVisible()
  // Another way can still be picked after Undo: it is saved at once too.
  await card.getByRole('radio').first().click()
  await expect(card.getByRole('radio').first()).toHaveAttribute('aria-checked', 'true')
  const label = (await card.locator('.option-title').first().innerText()).replace(/\s*Best$/, '')

  await card.getByRole('button', { name: 'Apply' }).click()
  const done = page.getByTestId('event-done-card')
  await expect(done).toContainText('Plan updated')
  await expect(done).toContainText(label)
  const changes = done.getByTestId('change-list').getByRole('listitem')
  await expect(changes.first()).toBeVisible()
  await expect(changes.first()).toContainText(/ · /)
  await expect(done.getByRole('button', { name: 'Undo' })).toBeVisible()

  // The changed workout says so in the plan, and its sheet says what changed.
  // No bare "Changed" label, and none for a sport (Thib: "Around Escalade" said nothing);
  // the workout's sheet says what changed.
  await expect(page.getByTestId('changed-pill')).toHaveCount(0)
  // The changed workout can sit in a later week (from midweek on, the second workout is
  // next week), which starts folded: open weeks until it shows.
  const changedRow = page.locator('.srow[data-changed="true"]')
  for (let i = 0; i < 4 && await changedRow.count() === 0; i++) {
    await page.locator('.week-head[aria-expanded="false"]').first().click()
  }
  await changedRow.first().getByRole('button').first().click()
  await page.getByRole('button', { name: 'Workout details' }).first().click()
  await expect(page.getByTestId('workout-changed')).toBeVisible()
  await page.getByRole('dialog').getByRole('button', { name: 'Close' }).click()

  await done.getByRole('button', { name: 'Undo' }).click()
  await expect(done).toContainText('Undone')
  await expect(done.getByTestId('change-list')).toHaveCount(0)
  await expect(page.getByTestId('changed-pill')).toHaveCount(0)
  await done.getByRole('button', { name: 'Close' }).click()
  await expect(done).toHaveCount(0)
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
  await page.getByRole('button', { name: 'Away or busy' }).click()
  const sheet = page.getByRole('dialog')
  // From the Plan menu, the sheet opens on Away.
  await expect(sheet.getByRole('tab', { name: 'Away' })).toHaveAttribute('aria-selected', 'true')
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

test('less time on some days fits those workouts in the minutes, and the plan row says so', async ({ page }) => {
  const plans = await (await page.request.get(`${API_URL}/plans`)).json() as Plan[]
  const plan = plans[plans.length - 1]
  const sessions = plan.blocks.flatMap((b) => b.weeks.flatMap((w) => w.sessions))
  const upcoming = sessions.filter((x) => x.status === 'planned' && x.prescriptions.length > 2).sort((a, b) => a.date.localeCompare(b.date))
  const first = upcoming[0]

  await page.getByRole('button', { name: 'Plan actions' }).click()
  await page.getByRole('button', { name: 'Away or busy' }).click()
  const sheet = page.getByRole('dialog')
  await sheet.getByRole('tab', { name: 'Less time' }).click()
  // A day record is never weekly: no "Every week" box here.
  await expect(sheet.getByText('Every week')).toHaveCount(0)
  await sheet.getByLabel('From').fill(first.date)
  await sheet.getByLabel('Until').fill(upcoming[1].date)
  await sheet.getByTestId('event-max-minutes').fill('20')
  await sheet.getByRole('button', { name: 'Save and fit the week' }).click()
  const card = page.getByTestId('event-options-card')
  await expect(card).toContainText('Short on time')
  await expect(card).toContainText('Workouts up to 20 min')
  await expect(card.getByRole('radio', { checked: true })).toHaveCount(1)
  await card.getByRole('button', { name: 'Apply' }).click()
  await expect(page.getByTestId('event-done-card')).toContainText('Plan updated')

  // Saved: the workouts on those days are shorter, and the plan lists the days.
  const changed = (await (await page.request.get(`${API_URL}/plans/${plan.id}`)).json()) as Plan
  const after = changed.blocks.flatMap((b) => b.weeks.flatMap((w) => w.sessions)).find((s) => s.id === first.id)!
  const sets = (x: typeof first) => x.prescriptions.reduce((n, p) => n + p.sets, 0)
  expect(sets(after)).toBeLessThan(sets(first))
  expect(changed.events?.[0]?.max_minutes).toBe(20)
  await expect(page.locator('.srow.event').first()).toContainText('Workouts up to 20 min')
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
