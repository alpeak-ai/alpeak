/** The daily mobility routine (switch mobility_routine): set up in three screens, shaped by how
 *  the body feels, followed without touching the phone, and picked up where it was left. */
import { API_URL } from './env'
import { expect, onboard, test, type Page } from './fixtures'

test.beforeEach(async ({ request }) => {
  expect((await request.put(`${API_URL}/debug/features/mobility_routine`, { data: { mode: 'on' } })).ok()).toBeTruthy()
})
test.afterEach(async ({ request }) => {
  await request.put(`${API_URL}/debug/features/mobility_routine`, { data: { mode: null } })
})

/** Set up for a high shelf and the stairs, from Today's offer. */
async function setUp(page: Page) {
  await page.getByTestId('routine-offer').getByRole('button', { name: 'Set it up' }).click()
  const sheet = page.getByRole('dialog')
  await sheet.getByRole('button', { name: 'Reach a high shelf' }).click()
  await sheet.getByRole('button', { name: 'Walk down stairs with ease' }).click()
  await shot(page, '1-picks')
  await page.getByTestId('routine-next').click()
  await sheet.getByRole('radiogroup', { name: 'Reach a high shelf' }).getByRole('radio', { name: 'A bit hard' }).click()
  await expect(page.getByTestId('routine-next')).toBeDisabled()
  await sheet.getByRole('radiogroup', { name: 'Walk down stairs with ease' }).getByRole('radio', { name: 'Fine' }).click()
  await shot(page, '2-ease')
  await page.getByTestId('routine-next').click()
  await sheet.getByRole('button', { name: 'Shoulder', exact: true }).click()
  await shot(page, '3-around')
  await page.getByTestId('routine-next').click()
  await expect(page.getByTestId('routine-card')).toBeVisible()
}

/** Pictures for a review, only when asked for (SHOTS=folder). */
async function shot(page: Page, name: string) {
  if (!process.env.SHOTS) return
  await page.waitForTimeout(700)
  await page.screenshot({ path: `${process.env.SHOTS}/${name}.png` })
}

test('a routine is set up, follows how the body feels, and is done', async ({ page, request }) => {
  await onboard(page)
  await setUp(page)
  const card = page.getByTestId('routine-card')
  await expect(card).toContainText(/Today's routine\d+ min/)
  await shot(page, '4-today')

  // A sore shoulder: nothing hard on it, said on the card. Taken back, it goes.
  await card.getByRole('button', { name: 'Sorer than usual' }).click()
  await shot(page, '5-where')
  await card.getByRole('button', { name: 'Shoulder', exact: true }).click()
  await expect(card).toContainText('Sore today: Shoulder')
  await expect(card).toContainText('A gentler routine for it today')
  await expect(page.getByTestId('eased-note')).toContainText('Shoulder:')
  await shot(page, '6-sore')
  await card.getByRole('button', { name: 'Change' }).click()
  await card.getByRole('button', { name: 'Good' }).click()
  await expect(card).toContainText('Feeling good today')
  await expect(page.getByTestId('eased-note')).toHaveCount(0)
  await card.getByRole('button', { name: "See what's in it" }).click()
  await expect(page.getByTestId('routine-rows').getByRole('button').first()).toBeVisible()
  await shot(page, '7-list')
  await page.getByRole('dialog').getByRole('button', { name: 'Close' }).click()
  await expect(page.getByRole('dialog')).toHaveCount(0)

  // The three-minute one, on a clock the test moves.
  await page.clock.install({ time: await page.evaluate(() => Date.now()) })
  // On a workout day it leads; on another it's the one under Start.
  await card.getByRole('button', { name: await card.getByText('as you have a workout today').isVisible() ? 'Start' : /minutes instead/ }).click()
  const player = page.getByTestId('routine-player')
  await expect(player).toContainText('Get ready')
  await shot(page, '8-ready')
  await page.clock.runFor(9000)
  await expect(player).not.toContainText('Get ready')
  await shot(page, '9-go')

  // Tapped: it waits, however long, and that is where it gets easier.
  await player.locator('.routine-stage').click()
  await expect(page.getByTestId('routine-paused')).toBeVisible()
  await shot(page, '10-paused')
  const name = await player.getByRole('heading').textContent()
  await page.clock.runFor(120_000)
  await expect(player.getByRole('heading')).toHaveText(name!)
  await page.getByTestId('routine-paused').getByRole('button', { name: 'Easier' }).click()
  await expect(player).toContainText('Get ready')

  // Left part-way: the card picks it up.
  await player.getByRole('button', { name: 'Close' }).click()
  await expect(player).toHaveCount(0)
  await page.getByTestId('routine-start').click()
  await expect(page.getByTestId('routine-start')).toHaveCount(1)
  const over = page.getByTestId('routine-over')
  for (let i = 0; i < 60 && !(await over.isVisible()); i++) {
    const own = player.getByRole('button', { name: 'Done' })
    if (await own.isVisible()) await own.click()
    else await page.clock.runFor(10_000)
  }
  await expect(over).toContainText(/minutes? done/)
  await expect(over).toContainText('1 routine this week')
  await over.getByRole('radio', { name: 'OK' }).click()
  await shot(page, '11-over')
  await page.getByRole('button', { name: 'Done' }).click()
  await expect(card).toContainText(/Done · \d+ min/)
  await expect(page.getByTestId('routine-start')).toHaveCount(0)
  await shot(page, '12-done')
  const day = await page.evaluate(() => { const d = new Date(); return `${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, '0')}-${String(d.getDate()).padStart(2, '0')}` })
  const saved = await (await request.get(`${API_URL}/routine?day=${day}`)).json()
  expect(saved.today.finished).toBe(true)
  expect(saved.today.done.length).toBeGreaterThan(1)
})

test('beside a plan it asks how the body feels in place of the check-in, and turns off', async ({ page }) => {
  await onboard(page)
  await expect(page.getByRole('button', { name: 'Check in' })).toBeVisible()
  await shot(page, '13-plan-before')
  await setUp(page)
  const card = page.getByTestId('routine-card')
  await expect(page.getByRole('button', { name: 'Check in' })).toHaveCount(0)
  await card.scrollIntoViewIfNeeded()
  await shot(page, '14-plan-card')
  await card.getByRole('button', { name: 'Routine options' }).click()
  await page.getByRole('radio', { name: '5 min' }).click()
  await expect(page.getByRole('radio', { name: '5 min' })).toBeChecked()
  await shot(page, '15-menu')
  await page.getByRole('button', { name: 'Turn off the routine' }).click()
  await expect(card).toHaveCount(0)
  await expect(page.getByRole('button', { name: 'Check in' })).toBeVisible()
})

test('someone who does it sitting is told what is left out, and picks something else', async ({ page }) => {
  await onboard(page)
  await page.getByTestId('routine-offer').getByRole('button', { name: 'Set it up' }).click()
  const sheet = page.getByRole('dialog')
  await sheet.getByRole('button', { name: 'Walk down stairs with ease' }).click()
  await page.getByTestId('routine-next').click()
  await sheet.getByRole('radio', { name: 'Hard', exact: true }).click()
  await page.getByTestId('routine-next').click()
  await sheet.getByRole('checkbox', { name: 'I exercise sitting down' }).click()
  await expect(sheet).toContainText("Left out, because it's done standing: Walk down stairs with ease.")
  await sheet.getByRole('button', { name: 'Pick something else' }).click()
  await expect(sheet.getByRole('button', { name: 'Walk down stairs with ease' })).toHaveCount(0)
  await expect(sheet.getByRole('button', { name: 'Reach things from my wheelchair' })).toBeVisible()
})
