/** Progress, one tap from Today: the coach's line on how it's going, workouts per week, new
 *  bests and every lift's best set. Only what was lifted, in plain words. */
import { expect, onboard, tab, test } from './fixtures'

test('no card before the first workout, then progress from what was logged', async ({ page }) => {
  await onboard(page)
  await tab(page, 'Today').click()
  await expect(page.getByRole('heading', { name: 'Today', level: 1 })).toBeVisible()
  await expect(page.getByTestId('progress-card')).toHaveCount(0)

  // Log the first workout from the plan with a weight on its first exercise.
  await tab(page, 'Plan').click()
  await page.getByRole('button', { name: /\d+ exercises · \d+ sets/ }).first().click()
  await page.getByRole('button', { name: /^(Log|Already did it\? Log it)$/ }).first().click()
  const sheet = page.getByTestId('log-review')
  const kg = sheet.getByRole('textbox', { name: / kg$/ }).first()
  const exercise = (await kg.getAttribute('aria-label'))!.replace(/ kg$/, '')
  await kg.fill('20')
  await sheet.getByRole('button', { name: 'Save', exact: true }).click()
  await expect(page.getByRole('dialog')).toHaveCount(0)

  await tab(page, 'Today').click()
  const card = page.getByTestId('progress-card')
  await expect(card).toBeVisible()
  // Today keeps to today: the rest is behind this card (main exercises are on Plan).
  for (const gone of ['Sets this week', 'Main exercises', 'Last workout']) {
    await expect(page.getByRole('heading', { name: gone })).toHaveCount(0)
  }
  await expect(page.getByPlaceholder('Ask your coach')).toHaveCount(0)
  await card.click()
  const progress = page.getByTestId('progress')
  await expect(progress.getByRole('heading', { name: /^Sets (this|next) week$/ })).toBeVisible()
  await expect(progress.getByRole('img', { name: /^Workouts per week/ })).toBeVisible()
  const lift = progress.getByTestId('progress-lift').filter({ hasText: exercise })
  await expect(lift).toContainText(/Best 20 kg × \d+/)
  // A first workout has nothing to beat yet: no "new best".
  await expect(progress.getByRole('heading', { name: 'New bests' })).toHaveCount(0)
  await expect(progress).not.toContainText(/e1RM|RPE|RIR|estimate|trait/i)
  await page.keyboard.press('Escape')
  await expect(progress).toHaveCount(0)
})

test('day one vs now: a lift done three times shows its first set against the best now', async ({ page }) => {
  // Weeks of training can't be logged in a fresh plan (sets on days ahead don't count), so
  // the screen gets a member's progress as the API sends it after a few weeks.
  const set = (date: string, weight_kg: number | null, reps: number | null, seconds: number | null = null) => ({ date, weight_kg, reps, seconds })
  const lift = (exercise: string, weighted: boolean, sessions: number, first: object, best: object) =>
    ({ exercise, weighted, sessions, last_done: '2026-12-01', first, best, latest: best, points: [] })
  await page.route('**/progress', (route) => route.fulfill({ json: {
    as_of: '2026-12-01', workouts: 9, weeks: [{ start: '2026-11-23', workouts: 3 }, { start: '2026-11-30', workouts: 2 }], weeks_in_a_row: 4, records: [],
    lifts: [
      lift('Goblet Squat', true, 4, set('2026-11-02', 16, 10), set('2026-11-30', 24, 10)),
      lift('Push-Up', false, 3, set('2026-11-03', null, 8), set('2026-11-27', null, 12)),
      lift('Plank', false, 3, set('2026-11-03', null, null, 30), set('2026-11-27', null, null, 45)),
      lift('Stationary Bike', false, 2, set('2026-11-03', null, null, 480), set('2026-11-27', null, null, 600)),
    ],
  } }))
  await onboard(page)
  await tab(page, 'Today').click()
  // The week's count comes from the plan, as Today's week card counts it, never from
  // what the progress numbers say (a synced or skipped workout would set them apart).
  const week = await page.getByRole('region', { name: /^(This|Next) week$/ }).locator('.card-head').innerText()
  await page.getByTestId('progress-card').click()
  const count = week.match(/(\d+) of (\d+) workouts?/)
  await expect(page.locator('.pg-coach')).toContainText(count ? `${count[1]} of ${count[2]} workouts done this week.` : '0 workouts done this week.')
  const dayOne = page.getByTestId('day-one')
  const rows = dayOne.getByRole('listitem')
  // Biggest gain first, relative: +50% on all three; two workouts isn't enough (the bike).
  await expect(rows).toHaveCount(3)
  await expect(rows.first()).toContainText('16 kg × 10')
  await expect(rows.first()).toContainText('+8 kg')
  await expect(rows.first().getByText('24 kg')).toBeVisible()
  await expect(dayOne).toContainText('+4 reps')
  // Timed work counts in time, never "0 reps".
  const plank = rows.filter({ hasText: 'Plank' })
  await expect(plank).toContainText('30 s')
  await expect(plank).toContainText('+15 s')
  await expect(plank.getByText('45 s', { exact: true })).toBeVisible()
  await expect(dayOne).not.toContainText('Stationary Bike')
  await expect(page.getByTestId('progress-lift').filter({ hasText: 'Stationary Bike' })).toContainText('Best 10 min')
  await expect(page.getByTestId('progress')).not.toContainText('0 reps')
})

test("a second plan doesn't open as the first workout ever", async ({ page }) => {
  await onboard(page)
  await tab(page, 'Today').click()
  await expect(page.getByTestId('make-it-yours')).toBeVisible()
  // An earlier plan they trained in, before the one they have.
  await page.route('**/plans', async (route) => {
    const [plan] = await (await route.fetch()).json()
    const before = JSON.parse(JSON.stringify(plan))
    before.id = 'earlier'
    before.blocks[0].weeks[0].sessions[0].status = 'done'
    await route.fulfill({ json: [before, plan] })
  })
  await page.reload()
  await expect(page.getByTestId('make-it-yours')).toHaveCount(0)
  await expect(page.getByText(/^Your first workout/)).toHaveCount(0)
  await expect(page.getByRole('button', { name: 'Start workout' }).or(page.getByText(/^Next · /)).first()).toBeVisible()
})
