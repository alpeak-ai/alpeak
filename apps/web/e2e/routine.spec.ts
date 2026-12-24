/** The daily routine (switch mobility_routine): tap where it's stiff or sore, or nothing, and
 *  start; followed without touching the phone, and shaped by how it feels after. */
import { API_URL } from './env'
import { expect, onboard, test, type Page } from './fixtures'

test.beforeEach(async ({ request }) => {
  expect((await request.put(`${API_URL}/debug/features/mobility_routine`, { data: { mode: 'on' } })).ok()).toBeTruthy()
})
test.afterEach(async ({ request }) => {
  await request.put(`${API_URL}/debug/features/mobility_routine`, { data: { mode: null } })
})

/** Pictures for a review, only when asked for (SHOTS=folder). */
async function shot(page: Page, name: string) {
  if (!process.env.SHOTS) return
  await page.evaluate(() => Promise.all(document.getAnimations().map((a) => a.finished.catch(() => null))).then(() => null)).catch(() => {})
  await page.screenshot({ path: `${process.env.SHOTS}/${name}.png` })
}

/** The rest of the routine, on a clock the test moves. */
async function toTheEnd(page: Page) {
  const over = page.getByTestId('routine-over')
  for (let i = 0; i < 60 && !(await over.isVisible()); i++) {
    const own = page.getByTestId('routine-player').getByRole('button', { name: 'Done' })
    if (await own.isVisible()) await own.click()
    else await page.clock.runFor(10_000)
  }
  return over
}

test('tap a spot, start, say what feels good and how it feels after', async ({ page, request }) => {
  await onboard(page)
  const card = page.getByTestId('routine-card')
  await expect(card).toContainText('5 minutes for your whole body')
  await card.getByRole('button', { name: 'Shoulders' }).click()
  await expect(card.getByRole('button', { name: 'Shoulders' })).toHaveAttribute('aria-pressed', 'true')
  await shot(page, '1-tapped')

  await page.clock.install({ time: await page.evaluate(() => Date.now()) })
  await page.getByTestId('routine-start').click()
  const player = page.getByTestId('routine-player')
  await expect(player).toContainText('Get ready')
  await page.clock.runFor(9000)
  await expect(player).not.toContainText('Get ready')
  await player.getByRole('button', { name: 'Feels good' }).click()
  await expect(player.getByRole('button', { name: 'Feels good' })).toHaveAttribute('aria-pressed', 'true')
  await shot(page, '2-go')

  // Tapped: it waits, however long, and that is where it gets easier.
  await player.locator('.routine-stage').click()
  await expect(page.getByTestId('routine-paused')).toBeVisible()
  await shot(page, '3-paused')
  const name = await player.getByRole('heading').textContent()
  await page.clock.runFor(120_000)
  await expect(player.getByRole('heading')).toHaveText(name!)
  await page.getByTestId('routine-paused').getByRole('button', { name: 'Easier' }).click()
  await expect(player).toContainText('Get ready')

  // Left part-way: the card picks it up.
  await player.getByRole('button', { name: 'Close' }).click()
  await expect(player).toHaveCount(0)
  await expect(page.getByTestId('routine-start')).toHaveText('Resume')
  await page.getByTestId('routine-start').click()
  const over = await toTheEnd(page)
  await expect(over).toContainText('How do your shoulders feel now?')
  await shot(page, '4-over')
  await over.getByRole('radio', { name: 'Worse' }).click()
  await expect(over).toContainText('The next one will be gentler.')
  await over.getByRole('radio', { name: 'Looser' }).click()
  await expect(over).toHaveCount(0)
  await expect(card).toContainText(/Done · \d+ min · Shoulders/)
  await expect(page.getByTestId('routine-start')).toHaveCount(0)
  await shot(page, '5-done')
  const day = await page.evaluate(() => { const d = new Date(); return `${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, '0')}-${String(d.getDate()).padStart(2, '0')}` })
  await expect(async () => {
    const saved = await (await request.get(`${API_URL}/routine?day=${day}`)).json()
    expect(saved.today).toMatchObject({ finished: true, after: 'looser', areas: ['shoulder'] })
  }).toPass()
})

test('it remembers where, and worse than usual eases the workout too', async ({ page }) => {
  await onboard(page)
  const card = page.getByTestId('routine-card')
  await card.getByRole('button', { name: 'Shoulders' }).click()
  await card.getByRole('checkbox', { name: /Worse than usual/ }).click()
  await expect(card).toContainText('Only gentle moves')
  await expect(page.getByTestId('eased-note')).toContainText('Shoulders:')
  await page.reload()
  await expect(card).toContainText(/Shoulders · \d+ min/)
  await shot(page, '6-remembered')
  await card.getByRole('checkbox', { name: /Worse than usual/ }).click()
  await expect(page.getByTestId('eased-note')).toHaveCount(0)
  await expect(card).not.toContainText('Only gentle moves')
  await card.getByRole('button', { name: "See what's in it" }).click()
  await expect(page.getByTestId('routine-rows').getByRole('button').first()).toBeVisible()
  await shot(page, '7-list')
  await page.getByRole('dialog').getByRole('button', { name: 'Close' }).click()
  await card.getByRole('button', { name: 'Choose another spot' }).click()
  await expect(card.getByRole('button', { name: 'Shoulders' })).toHaveAttribute('aria-pressed', 'true')
})

test('how long it is, and off with a way back', async ({ page }) => {
  await onboard(page)
  const card = page.getByTestId('routine-card')
  await card.getByRole('button', { name: 'Options' }).click()
  await page.getByRole('radio', { name: '3 min' }).click()
  await expect(page.getByRole('radio', { name: '3 min' })).toBeChecked()
  await shot(page, '8-options')
  await page.getByRole('button', { name: 'Take it off Today' }).click()
  await expect(card).toHaveCount(0)
  await page.getByRole('button', { name: 'Undo' }).click()
  await expect(card).toContainText('Start · 3 min')
})
