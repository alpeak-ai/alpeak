/** Today: the week at a glance, tappable days, the next workout and the check-in. */
import { expect, onboard, tab, test } from './fixtures'
import { API_URL } from './env'

type PlanDates = { blocks: { weeks: { sessions: { date: string }[] }[] }[] }
/** Every workout day of the plan, in order. */
const sessionDates = (plan: PlanDates): string[] =>
  plan.blocks.flatMap((b) => b.weeks.flatMap((w) => w.sessions.map((s) => s.date))).sort()

test.beforeEach(async ({ page }) => {
  await onboard(page)
  await tab(page, 'Today').click()
})

test('the week strip has seven tappable days that open a day sheet', async ({ page, request }) => {
  const days = page.getByRole('button', { name: /^(Mon|Tues|Wednes|Thurs|Fri|Satur|Sun)day, / })
  await expect(days).toHaveCount(7)
  // Fix the clock on the day after the plan's last workout: a day with nothing on it, in a
  // week with nothing left, so the strip stays on today's week and today's own day opens
  // its day sheet (a day with one workout opens the workout instead).
  const plans = await (await request.get(`${API_URL}/plans`)).json()
  const dates = sessionDates(plans[0])
  const day = new Date(new Date(`${dates[dates.length - 1]}T12:00:00+01:00`).getTime() + 24 * 3600 * 1000)
  await page.clock.setFixedTime(day)
  await page.reload()
  const today = day.toLocaleDateString('en-US', { weekday: 'long', month: 'long', day: 'numeric', timeZone: 'Europe/Paris' })
  await page.getByRole('button', { name: new RegExp(`^${today}:`) }).click()
  const sheet = page.getByRole('dialog')
  await expect(sheet.getByRole('heading', { name: /^Today · / })).toBeVisible()
  await sheet.getByRole('button', { name: 'Close' }).click()
  await expect(page.getByRole('dialog')).toHaveCount(0)
})

test('a day ahead offers Away or busy, which opens the Plan sheet on Away from that day', async ({ page, request }) => {
  const plans = await (await request.get(`${API_URL}/plans`)).json()
  const dates = sessionDates(plans[0])
  const day = new Date(new Date(`${dates[dates.length - 1]}T12:00:00+01:00`).getTime() + 24 * 3600 * 1000)
  await page.clock.setFixedTime(day)
  await page.reload()
  const today = day.toLocaleDateString('en-US', { weekday: 'long', month: 'long', day: 'numeric', timeZone: 'Europe/Paris' })
  await page.getByRole('button', { name: new RegExp(`^${today}:`) }).click()
  await page.getByRole('dialog').getByRole('button', { name: 'Away or busy' }).click()

  const sheet = page.getByRole('dialog')
  await expect(sheet.getByRole('heading', { name: 'Add an event' })).toBeVisible()
  await expect(sheet.getByRole('tab', { name: 'Away' })).toHaveAttribute('aria-selected', 'true')
  await expect(sheet.getByLabel('From')).toHaveValue(day.toLocaleDateString('en-CA', { timeZone: 'Europe/Paris' }))
})

test('the next workout opens its details with every exercise', async ({ page }) => {
  await expect(page.getByText(/^(Your first workout: |Next · )/)).toBeVisible()
  await page.getByRole('button', { name: /details$/ }).first().click()
  const sheet = page.getByRole('dialog')
  await expect(sheet).toBeVisible()
  // Each exercise carries a dose, spelled out: "3 sets · 6–12 reps".
  await expect(sheet.getByText(/\d+ sets? · \d+(–\d+)? reps?/).first()).toBeVisible()
})

test('a check-in is stars where more is better, saved on the stored scales', async ({ page, request }) => {
  // First outside tester (2026-11-29): 5 on Soreness and Stress read as a good day and was
  // stored as their worst. Every line is now "more stars = better".
  await page.getByRole('button', { name: 'Check in' }).click()
  const save = page.getByRole('button', { name: 'Save', exact: true })
  await expect(save).toBeDisabled()
  for (const label of ['Sleep', 'Energy', 'Muscles feel fresh', 'Calm']) {
    await page.getByRole('radiogroup', { name: label }).getByRole('radio', { name: label === 'Calm' ? '4 stars' : '5 stars' }).click()
  }
  await save.click()
  // Checked in: the line leaves Today.
  await expect(page.getByText('Check-in saved')).toBeVisible()
  await expect(page.getByRole('button', { name: 'Check in' })).toHaveCount(0)
  // Stored on the scales the coach reads: no soreness, low stress.
  const [r] = await (await request.get(`${API_URL}/readiness/history?limit=1`)).json()
  expect([r.soreness, r.stress, r.energy]).toEqual([1, 2, 5])
  // Stored, not just drawn: it survives a reload.
  await page.reload()
  await expect(page.getByRole('heading', { name: 'Today', level: 1 })).toBeVisible()
  await expect(page.getByText('How do you feel today?')).toHaveCount(0)
})

test('a rough check-in makes today\'s workout lighter, and Undo puts it back', async ({ page }) => {
  // Train today: the first workout comes to today when it isn't already.
  const doToday = page.getByRole('button', { name: 'Do it today' })
  if (await doToday.isVisible()) {
    await doToday.click()
    await expect(page.getByText(/^Your first workout: today/)).toBeVisible()
  }
  const meta = page.locator('.upnext .muted').first()
  const before = await meta.textContent()
  await page.getByRole('button', { name: 'Check in' }).click()
  for (const label of ['Sleep', 'Energy']) {
    await page.getByRole('radiogroup', { name: label }).getByRole('radio', { name: '1 star' }).click()
  }
  await page.getByRole('button', { name: 'Save', exact: true }).click()
  const note = page.getByTestId('eased-note')
  await expect(note).toContainText("Rough day, so today's workout is a little lighter")
  await expect(meta).not.toHaveText(before ?? '')
  await note.getByRole('button', { name: 'Undo' }).click()
  await expect(note).toHaveCount(0)
  await expect(meta).toHaveText(before ?? '')
})

test('Today asks nothing: no "Needs you" questions after setup', async ({ page }) => {
  await expect(page.getByText(/^(Your first workout: |Next · )/)).toBeVisible()
  await expect(page.getByRole('heading', { name: 'Needs you' })).toHaveCount(0)
  await expect(page.getByTestId('attention')).toHaveCount(0)
})

test('a week with nothing left shows the next week instead of an empty one', async ({ page, request }) => {
  // Seen on the day before a plan starts: this week is over and the first workout is next
  // week. Put the browser a week before the plan's first workout (same weekday), so its
  // own week has nothing in it, like a plan built on a Sunday that starts Monday.
  const plans = await (await request.get(`${API_URL}/plans`)).json()
  const dates = sessionDates(plans[0])
  const first = new Date(`${dates[0]}T12:00:00+01:00`)
  await page.clock.setFixedTime(new Date(first.getTime() - 7 * 24 * 3600 * 1000))
  await page.reload()

  const week = page.getByRole('region', { name: 'Next week' })
  await expect(week.getByRole('heading', { name: 'Next week' })).toBeVisible()
  await expect(week.getByText(/^\d+ workouts?$/)).toBeVisible()
  await expect(page.getByText('No workouts planned')).toHaveCount(0)
  // The first workout's day is in the strip, and it still leads the screen.
  const firstDay = new Date(`${dates[0]}T12:00:00Z`).toLocaleDateString('en-US', { weekday: 'long', month: 'long', day: 'numeric', timeZone: 'UTC' })
  await expect(week.getByRole('button', { name: new RegExp(`^${firstDay}: .*planned`) })).toBeVisible()
  await expect(page.getByText(/^Your first workout: /)).toBeVisible()
})

test('the first workout says "tomorrow" the day before, not the weekday', async ({ page, request }) => {
  const plans = await (await request.get(`${API_URL}/plans`)).json()
  const dates = sessionDates(plans[0])
  const first = new Date(`${dates[0]}T12:00:00+01:00`)
  await page.clock.setFixedTime(new Date(first.getTime() - 24 * 3600 * 1000))
  await page.reload()
  await expect(page.getByText(/^Your first workout: tomorrow$/)).toBeVisible()
})

test('a day they can\'t train never keeps a workout: it is fitted at once, said plainly, with Undo', async ({ page, request }) => {
  // Thib, 2026-12-14: a "can't train" Saturday kept its workout, and the sheet asked him to
  // fix it ("This workout is still on it."). The app handles it; the user hears the result.
  const plans = await (await request.get(`${API_URL}/plans`)).json()
  const plan = plans[plans.length - 1]
  // A workout day from Monday to Thursday: a plan built on a Saturday starts that day, and a
  // week's last workout day can't move inside its week, so the strip shows the next week.
  const day = sessionDates(plan).find((d) => [1, 2, 3, 4].includes(new Date(`${d}T12:00:00Z`).getUTCDay()))!
  // That workout day on this week's strip (the clock), then marked off without fitting the
  // week, as an older card could leave it.
  await page.clock.setFixedTime(new Date(`${day}T08:00:00+01:00`))
  await request.post(`${API_URL}/plans/${plan.id}/events`, { data: { activity: 'travel', date: day, unavailable: true } })
  await page.reload()
  // Fitted on sight: a "Plan updated" card lists each workout and where it went, with Undo.
  const card = page.getByTestId('days-off-fitted')
  await expect(card).toContainText('Plan updated')
  await expect(card).toContainText('Travel')
  await expect(card.getByTestId('change-list').locator('li')).not.toHaveCount(0)
  await expect(card.getByRole('button', { name: 'Undo these changes' })).toBeVisible()
  await expect(page.getByText(/^Travel · .* · no training$/)).toBeVisible()
  const long = new Date(`${day}T12:00:00+01:00`).toLocaleDateString('en-US', { weekday: 'long', month: 'long', day: 'numeric', timeZone: 'Europe/Paris' })
  const strip = page.getByRole('button', { name: new RegExp(`^${long}: can't train`) })
  await expect(strip).toBeVisible()
  await strip.click()
  const sheet = page.getByRole('dialog')
  const record = sheet.getByTestId('day-record')
  await expect(record).toContainText('Travel')
  await expect(record).toContainText('No training this day.')
  await expect(record).not.toContainText('still on it')
  await expect(sheet.getByRole('button', { name: 'Move it' })).toHaveCount(0)
  await expect(sheet.getByRole('button', { name: 'Away or busy' })).toHaveCount(0)
  await expect(record.getByRole('button', { name: 'I can train after all' })).toBeVisible()
  // No workout left open on that day.
  const after = await (await request.get(`${API_URL}/plans/${plan.id}`)).json()
  type S = { date: string; status: string }
  const left = (after.blocks as { weeks: { sessions: S[] }[] }[])
    .flatMap((b) => b.weeks.flatMap((w) => w.sessions))
    .filter((x) => x.date === day && (x.status === 'planned' || x.status === 'synced'))
  expect(left).toHaveLength(0)
})
