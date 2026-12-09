/** Swap one exercise: tap it, say why, pick what instead. "Not for me" changes it in every
 *  workout still to do; "It hurts" goes to the coach. */
import { expect, onboard, tab, test } from './fixtures'

test.beforeEach(async ({ page }) => {
  await onboard(page)
  await tab(page, 'Today').click()
})

test('an exercise that isn\'t for you is swapped from its how-to', async ({ page }) => {
  await page.getByRole('button', { name: /details$/ }).first().click()
  const first = page.getByRole('dialog').getByRole('button', { name: /^How to do / }).first()
  const name = ((await first.getAttribute('aria-label')) ?? '').replace('How to do ', '')
  await first.click()
  await page.getByTestId('swap-exercise').click()
  await expect(page.getByRole('dialog', { name: `Swap ${name}` })).toBeVisible()
  await page.getByRole('button', { name: 'Not for me' }).click()
  const options = page.getByTestId('swap-options').getByRole('button')
  await expect(options.first()).toBeVisible()
  const pick = (await options.first().innerText()).trim()
  await options.first().click()
  await expect(page.getByText(`${pick} from now on. ${name} won't come back.`)).toBeVisible()
  // Back on the workout, with the new exercise in it.
  await expect(page.getByRole('dialog').getByRole('button', { name: `How to do ${pick}` })).toBeVisible()
  await expect(page.getByRole('dialog').getByRole('button', { name: `How to do ${name}` })).toHaveCount(0)
})

test('"It hurts" hands it to the coach', async ({ page }) => {
  await page.getByRole('button', { name: /details$/ }).first().click()
  const first = page.getByRole('dialog').getByRole('button', { name: /^How to do / }).first()
  const name = ((await first.getAttribute('aria-label')) ?? '').replace('How to do ', '')
  await first.click()
  await page.getByTestId('swap-exercise').click()
  await page.getByRole('button', { name: 'It hurts' }).click()
  await expect(page.getByRole('textbox')).toHaveValue(`${name} hurts when I do it.`)
})

test('the coach picks the swap when you don\'t mind which', async ({ page }) => {
  await page.getByRole('button', { name: /details$/ }).first().click()
  const first = page.getByRole('dialog').getByRole('button', { name: /^How to do / }).first()
  const name = ((await first.getAttribute('aria-label')) ?? '').replace('How to do ', '')
  await first.click()
  await page.getByTestId('swap-exercise').click()
  await page.getByRole('button', { name: 'Just this workout' }).click()
  const top = page.getByTestId('swap-options').getByRole('button').first()
  await expect(top).toBeVisible()
  const pick = (await top.innerText()).trim()
  await page.getByTestId('swap-coach-pick').click()
  await expect(page.getByText(`${pick} instead of ${name} for this workout.`)).toBeVisible()
})
