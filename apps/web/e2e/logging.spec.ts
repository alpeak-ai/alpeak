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

test('a workout logged afterwards goes one exercise at a time, filled in, and is kept', async ({ page }) => {
  await openFirstSession(page)
  await page.getByRole('button', { name: 'Log', exact: true }).first().click()
  const review = page.getByTestId('log-review')
  // Filled in: the first weighted lift starts from the workout's first guess, as live.
  const kg = review.getByRole('textbox', { name: / kg$/ })
  await expect(kg).toBeVisible()
  expect(await kg.inputValue()).toMatch(/^\d/)
  const exercise = (await kg.getAttribute('aria-label'))!.replace(/ kg$/, '')
  await kg.fill('42.5')
  await review.getByTestId('log-feel').getByRole('radio', { name: 'About right' }).click()
  // The next exercise wasn't done: skipped, and why.
  await review.getByRole('button', { name: 'Next' }).click()
  const second = (await review.getByRole('heading', { level: 1 }).textContent())!
  await review.getByRole('button', { name: 'Skipped it' }).click()
  await review.getByTestId('log-why').getByRole('radio', { name: 'Equipment taken' }).click()
  // The rest as planned: saved from the top.
  await review.getByRole('button', { name: 'Save', exact: true }).click()
  await expect(review).toHaveCount(0)
  await expect.poll(() => doneCount(page)).toBe(1)

  // Reopen: the numbers came back from the server.
  await page.reload()
  await openFirstSession(page)
  await page.getByRole('button', { name: 'Session actions' }).first().click()
  await page.getByRole('dialog').getByRole('button', { name: 'Edit log' }).click()
  await expect(review.getByRole('textbox', { name: `${exercise} kg` })).toHaveValue('42.5')
  await expect(review.getByTestId('log-feel').getByRole('radio', { name: 'About right' })).toHaveAttribute('aria-checked', 'true')
  await review.getByRole('button', { name: 'Next' }).click()
  await expect(review.getByRole('heading', { level: 1 })).toHaveText(second)
  await expect(review.getByTestId('log-why').getByRole('radio', { name: 'Equipment taken' })).toHaveAttribute('aria-checked', 'true')
  await review.getByRole('button', { name: 'Close' }).click()

  // Delete the log: the planned workout goes back to planned.
  await page.getByRole('button', { name: 'Session actions' }).first().click()
  await page.getByRole('dialog').getByRole('button', { name: /^Delete (log|workout)$/ }).click()
  await page.getByRole('dialog').getByRole('button', { name: 'Delete', exact: true }).click()
  await expect.poll(() => doneCount(page)).toBe(0)
})

test('done as planned is a few taps: Next through, then Save workout', async ({ page }) => {
  await openFirstSession(page)
  await page.getByRole('button', { name: 'Log', exact: true }).first().click()
  const review = page.getByTestId('log-review')
  const n = await review.getByRole('group', { name: 'Exercises' }).getByRole('button').count()
  for (let i = 1; i < n; i++) await review.getByRole('button', { name: 'Next' }).click()
  await review.getByRole('button', { name: 'Save workout' }).click()
  await expect(review).toHaveCount(0)
  await expect.poll(() => doneCount(page)).toBe(1)
})
