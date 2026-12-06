/** Logging a workout by hand: done as prescribed, with numbers, and undoing a log. */
import { expect, onboard, tab, test, type Page } from './fixtures'

test.beforeEach(async ({ page }) => {
  await onboard(page)
  await tab(page, 'Plan').click()
})

/** The plan header's "n/m workouts" done count. */
async function doneCount(page: Page): Promise<number> {
  const header = page.getByText(/\d+\/\d+ workouts/)
  await expect(header).toBeVisible()
  return Number((await header.textContent())!.match(/(\d+)\/\d+ workouts/)![1])
}

async function openFirstSession(page: Page) {
  await page.getByRole('button', { name: /\d+ exercises · \d+ sets/ }).first().click()
}

test('"Done as prescribed" marks the workout done', async ({ page }) => {
  expect(await doneCount(page)).toBe(0)
  await openFirstSession(page)
  await page.getByRole('button', { name: 'Session actions' }).first().click()
  await page.getByRole('dialog').getByRole('button', { name: 'Done as prescribed' }).click()
  await expect.poll(() => doneCount(page)).toBe(1)
  await page.reload()
  await expect.poll(() => doneCount(page)).toBe(1)
})

test('a workout logged with weights is kept, and its log can be deleted', async ({ page }) => {
  await openFirstSession(page)
  await page.getByRole('button', { name: 'Log', exact: true }).first().click()
  const sheet = page.getByRole('dialog')
  // Every exercise row has sets / reps / kg / reps-left fields named after the exercise.
  const kg = sheet.getByRole('textbox', { name: / kg$/ })
  await expect(kg.first()).toBeVisible()
  // Nothing measured yet: the weighted lifts start from the workout's first guess, as live.
  const filled = await kg.evaluateAll((els) => els.map((e) => (e as HTMLInputElement).value))
  expect(filled.some((v) => /^\d/.test(v))).toBe(true)
  const exercise = (await kg.first().getAttribute('aria-label'))!.replace(/ kg$/, '')
  await kg.first().fill('42.5')
  await sheet.getByRole('textbox', { name: `${exercise} reps left in the tank` }).fill('2')
  await sheet.getByRole('button', { name: 'Save workout' }).click()
  await expect(page.getByRole('dialog')).toHaveCount(0)
  await expect.poll(() => doneCount(page)).toBe(1)

  // Reopen: the numbers came back from the server.
  await page.reload()
  await openFirstSession(page)
  await page.getByRole('button', { name: 'Session actions' }).first().click()
  await page.getByRole('dialog').getByRole('button', { name: 'Edit log' }).click()
  await expect(page.getByRole('dialog').getByRole('textbox', { name: `${exercise} kg` })).toHaveValue('42.5')
  await expect(page.getByRole('dialog').getByRole('textbox', { name: `${exercise} reps left in the tank` })).toHaveValue('2')
  await page.getByRole('dialog').getByRole('button', { name: 'Close' }).click()

  // Delete the log: the planned workout goes back to planned.
  await page.getByRole('button', { name: 'Session actions' }).first().click()
  await page.getByRole('dialog').getByRole('button', { name: /^Delete (log|workout)$/ }).click()
  await page.getByRole('dialog').getByRole('button', { name: 'Delete', exact: true }).click()
  await expect.poll(() => doneCount(page)).toBe(0)
})
