/** Swap one exercise: the swap button on its row (or "Swap exercise" in its how-to), say
 *  why, pick what instead. "Not for me" changes it in every workout still to do; "It hurts"
 *  asks where first. Each option shows where it would start (its first-guess weight). */
import { expect, onboard, tab, test } from './fixtures'

test.beforeEach(async ({ page }) => {
  await onboard(page)
  await tab(page, 'Today').click()
})

/** An option's exercise name, without the weight it would start at. */
const nameOf = async (o: import('@playwright/test').Locator) => (await o.innerText()).split(' · ')[0].trim()

test('an exercise that isn\'t for you is swapped from its row', async ({ page }) => {
  await page.getByRole('button', { name: /details$/ }).first().click()
  const first = page.getByRole('dialog').getByRole('button', { name: /^How to do / }).first()
  const name = ((await first.getAttribute('aria-label')) ?? '').replace('How to do ', '')
  await page.getByRole('dialog').getByRole('button', { name: `Swap ${name}` }).click()
  await expect(page.getByRole('dialog', { name: `Swap ${name}` })).toBeVisible()
  await page.getByRole('button', { name: 'Not for me' }).click()
  const options = page.getByTestId('swap-options').getByRole('button')
  await expect(options.first()).toBeVisible()
  // A lift shows where it would start for them.
  await expect(options.filter({ hasText: / · \d+(\.\d+)? kg( per (dumbbell|kettlebell))?$/ }).first()).toBeVisible()
  const pick = await nameOf(options.first())
  await options.first().click()
  await expect(page.getByText(`${pick} from now on. ${name} won't come back.`)).toBeVisible()
  // Back on the workout, with the new exercise in it.
  await expect(page.getByRole('dialog').getByRole('button', { name: `How to do ${pick}` })).toBeVisible()
  await expect(page.getByRole('dialog').getByRole('button', { name: `How to do ${name}` })).toHaveCount(0)
  // The workout is the new one: what it replaced isn't listed in it.
  await expect(page.getByRole('dialog').getByText(/^Changed$|instead of|In place of/)).toHaveCount(0)
})

test('"It hurts" asks where, and swaps it for something that spares it', async ({ page }) => {
  await page.getByRole('button', { name: /details$/ }).first().click()
  const first = page.getByRole('dialog').getByRole('button', { name: /^How to do / }).first()
  const name = ((await first.getAttribute('aria-label')) ?? '').replace('How to do ', '')
  await first.click()
  await page.getByTestId('swap-exercise').click()
  await page.getByRole('button', { name: 'It hurts' }).click()
  await expect(page.getByRole('dialog', { name: 'Where does it hurt?' })).toBeVisible()
  await page.getByRole('button', { name: 'Knees' }).click()
  await expect(page.getByText('see a doctor or physio')).toBeVisible()
  const top = page.getByTestId('swap-options').getByRole('button').first()
  const pick = await nameOf(top)
  await top.click()
  await expect(page.getByText(`${pick} instead of ${name} for this workout.`)).toBeVisible()
})

test('pain the body drawing doesn\'t show goes to the coach', async ({ page }) => {
  await page.getByRole('button', { name: /details$/ }).first().click()
  const first = page.getByRole('dialog').getByRole('button', { name: /^How to do / }).first()
  const name = ((await first.getAttribute('aria-label')) ?? '').replace('How to do ', '')
  await first.click()
  await page.getByTestId('swap-exercise').click()
  await page.getByRole('button', { name: 'It hurts' }).click()
  await page.getByRole('button', { name: 'Somewhere else' }).click()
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
  const pick = await nameOf(top)
  await page.getByTestId('swap-coach-pick').click()
  await expect(page.getByText(`${pick} instead of ${name} for this workout.`)).toBeVisible()
})

test('Back from a row\'s swap returns to the workout', async ({ page }) => {
  await page.getByRole('button', { name: /details$/ }).first().click()
  const swap = page.getByTestId('row-swap').first()
  await swap.click()
  await page.getByRole('button', { name: 'Back', exact: true }).click()
  await expect(page.getByTestId('row-swap').first()).toBeVisible()
})
