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
  await page.getByRole('button', { name: 'Log', exact: true }).first().click()
  const sheet = page.getByRole('dialog')
  const kg = sheet.getByRole('textbox', { name: / kg$/ }).first()
  const exercise = (await kg.getAttribute('aria-label'))!.replace(/ kg$/, '')
  await kg.fill('20')
  await sheet.getByRole('button', { name: 'Save workout' }).click()
  await expect(page.getByRole('dialog')).toHaveCount(0)

  await tab(page, 'Today').click()
  const card = page.getByTestId('progress-card')
  await expect(card).toBeVisible()
  await expect(card).toContainText(/workouts? done this week/)
  await card.click()
  const progress = page.getByTestId('progress')
  await expect(progress.getByRole('img', { name: /^Workouts per week/ })).toBeVisible()
  const lift = progress.getByTestId('progress-lift').filter({ hasText: exercise })
  await expect(lift).toContainText(/Best 20 kg × \d+/)
  // A first workout has nothing to beat yet: no "new best".
  await expect(progress.getByRole('heading', { name: 'New bests' })).toHaveCount(0)
  await expect(progress).not.toContainText(/e1RM|RPE|RIR|estimate|trait/i)
  await page.keyboard.press('Escape')
  await expect(progress).toHaveCount(0)
})
