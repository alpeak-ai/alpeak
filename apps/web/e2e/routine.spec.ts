/** The mobility programme (switch mobility_routine): picked as a goal in setup, with only the
 *  questions that fit; its workouts start with where they feel it, are followed without
 *  touching the phone, and are shaped by how it feels after. */
import { API_URL } from './env'
import { expect, onboard, skipWelcome, test, type Page } from './fixtures'

test.beforeEach(async ({ page, request }) => {
  // Drawing the 3D figure on a clock moved by hand takes far too long; it has its own tests.
  await page.addInitScript(() => localStorage.setItem('alpeak.figures', 'flat'))
  expect((await request.put(`${API_URL}/debug/features/mobility_routine`, { data: { mode: 'on' } })).ok()).toBeTruthy()
})
test.afterEach(async ({ request }) => {
  await request.put(`${API_URL}/debug/features/mobility_routine`, { data: { mode: null } })
})

/** Pictures for a review, only when asked for (SHOTS=folder). */
async function shot(page: Page, name: string) {
  if (!process.env.SHOTS) return
  await page.waitForTimeout(700)
  await page.screenshot({ path: `${process.env.SHOTS}/${name}.png` })
}

/** Setup as someone who wants to feel less stiff. */
async function setUp(page: Page, age: string, tag: string, more?: () => Promise<void>) {
  await page.goto('/coach')
  await skipWelcome(page)
  const flow = page.getByTestId('setup-flow')
  await expect(flow).toBeVisible()
  await shot(page, `${tag}-1-goal`)
  await flow.getByRole('radio', { name: 'Improve mobility' }).click()
  await expect(flow).toHaveAttribute('data-screen', 'about')
  await expect(flow).not.toContainText('Height')
  await shot(page, `${tag}-2-age`)
  await flow.getByRole('radio', { name: age }).click()
  await expect(flow).toHaveAttribute('data-screen', 'week')
  await flow.getByRole('radio', { name: '5', exact: true }).click()
  await flow.getByRole('button', { name: 'Any days work' }).click()
  await flow.getByRole('radio', { name: '8 min' }).click()
  await shot(page, `${tag}-3-week`)
  await flow.getByRole('button', { name: 'Continue' }).click()
  // No question about equipment.
  await expect(flow).toHaveAttribute('data-screen', 'care')
  await flow.getByRole('button', { name: 'Shoulders' }).click()
  await more?.()
  await shot(page, `${tag}-4-where`)
  await flow.getByRole('button', { name: 'Finish' }).click()
  await expect(page.getByText(/^Your first workout: today/)).toBeVisible()
  await expect(page.locator('.upnext-meta').first()).toContainText('~8 min')
}

/** The rest of the workout, on a clock the test moves. */
async function toTheEnd(page: Page) {
  const over = page.getByTestId('routine-over')
  for (let i = 0; i < 80 && !(await over.isVisible()); i++) {
    const own = page.getByTestId('routine-player').getByRole('button', { name: 'Done' })
    if (await own.isVisible()) await own.click()
    else await page.clock.runFor(10_000)
  }
  return over
}

test('picked in setup at 36: the first workout, start to finish', async ({ page }) => {
  await setUp(page, '30 to 44', '36', async () => {
    await expect(page.getByTestId('setup-flow')).not.toContainText('osteoporosis')
  })
  await shot(page, '36-5-today')
  await page.clock.install({ time: await page.evaluate(() => Date.now()) })
  await page.getByRole('button', { name: 'Start workout' }).click()
  // Setup just asked where: the first one goes straight in, and says how each move is done.
  const player = page.getByTestId('routine-player')
  await expect(player).toContainText('Get ready')
  await expect(player.locator('.routine-note')).not.toBeEmpty()
  await shot(page, '36-6-ready')
  await page.clock.runFor(13_000)
  await expect(player).not.toContainText('Get ready')
  await shot(page, '36-7-go')

  // Tapped: it waits, however long, and that is where it gets easier.
  await player.locator('.routine-stage').click()
  await expect(page.getByTestId('routine-paused')).toBeVisible()
  await page.getByTestId('routine-paused').getByRole('button', { name: 'Feels good' }).click()
  await shot(page, '36-8-paused')
  const name = await player.getByRole('heading').textContent()
  await page.clock.runFor(120_000)
  await expect(player.getByRole('heading')).toHaveText(name!)
  await page.getByTestId('routine-paused').getByRole('button', { name: 'Easier' }).click()
  await expect(player).toContainText('Get ready')

  // Left part-way: it picks up where it was.
  await player.getByRole('button', { name: 'Close' }).click()
  await expect(player).toHaveCount(0)
  await page.getByRole('button', { name: 'Resume workout' }).click()
  await expect(player).toBeVisible()
  const over = await toTheEnd(page)
  await expect(over).toContainText('How do your shoulders feel now?')
  await shot(page, '36-9-over')
  await over.getByRole('radio', { name: 'Worse' }).click()
  await expect(over).toContainText('The next one will be gentler.')
  await over.getByRole('radio', { name: 'Looser' }).click()
  await expect(over).toHaveCount(0)
  await expect(page.getByRole('button', { name: 'Start workout' })).toHaveCount(0)
  await expect(page.getByRole('button', { name: /Edit log|Log workout/ })).toHaveCount(0)
  await shot(page, '36-a-done')
  await page.getByRole('link', { name: 'Plan' }).or(page.getByRole('button', { name: 'Plan', exact: true })).first().click()
  await shot(page, '36-b-plan')
})

test('from 60 it asks what to plan around, and a sore day goes easier', async ({ page, request }) => {
  await setUp(page, '60 to 69', '63', async () => {
    await page.getByRole('button', { name: 'Getting down to the floor is hard' }).click()
  })
  await shot(page, '63-5-today')
  // Not their first one: it asks where they feel it that day.
  const dayOf = (back: number) => page.evaluate((n) => { const d = new Date(); d.setDate(d.getDate() - n); return `${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, '0')}-${String(d.getDate()).padStart(2, '0')}` }, back)
  expect((await request.post(`${API_URL}/routine/done`, { data: { day: await dayOf(1), areas: ['shoulder'], done: ['wall_slide'], minutes: 5, finished: true, after: 'same' } })).ok()).toBeTruthy()
  await page.reload()
  await page.getByRole('button', { name: 'Loosen up details' }).click()
  await shot(page, '63-6-details')
  await page.getByRole('dialog').getByRole('button', { name: 'Start workout' }).click()
  await page.getByRole('checkbox', { name: /Worse than usual/ }).click()
  await page.getByRole('button', { name: 'Length and what to avoid' }).click()
  await expect(page.getByRole('checkbox', { name: 'Nothing down on the floor' })).toBeChecked()
  await page.getByRole('radio', { name: '5 min' }).click()
  await expect(page.getByRole('radio', { name: '5 min' })).toBeChecked()
  await shot(page, '63-7-options')
  await page.getByRole('dialog').getByRole('button', { name: 'Done' }).click()
  await shot(page, '63-8-worse')
  await page.getByTestId('routine-start').click()
  await expect(page.getByTestId('routine-player')).toBeVisible()
  const day = await dayOf(0)
  const saved = await (await request.get(`${API_URL}/routine?day=${day}`)).json()
  expect(saved.today).toMatchObject({ worse: true, areas: ['shoulder'] })
  expect(saved.minutes).toBe(5)
})

test('someone who picked another goal never sees it', async ({ page }) => {
  await onboard(page)
  await expect(page.locator('body')).not.toContainText('Loosen up')
})
