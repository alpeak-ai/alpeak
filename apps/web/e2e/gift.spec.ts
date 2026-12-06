/** Give Alpeak (/gift): open without signing in. The browser tests' server has no payments,
 *  so gifts are never on sale here; a gift link keeps its code and the app tries it once
 *  the person is in. */
import { expect, onboard, test } from './fixtures'

test('the gift page says when gifts are not on sale', async ({ page }) => {
  await page.goto('/gift')
  await expect(page.getByRole('heading', { name: 'Give Alpeak' })).toBeVisible()
  await expect(page.getByText("Gifts aren't on sale yet.")).toBeVisible()
})

test('a gift link shows the code, and the app tries it once signed in', async ({ page }) => {
  await onboard(page)
  await page.goto('/gift?code=ABCD-EFGH-JKMN')
  await expect(page.getByTestId('gift-code')).toHaveText('ABCD-EFGH-JKMN')
  await page.getByRole('button', { name: 'Open my gift' }).click()
  await expect(page).not.toHaveURL(/\/gift/)
  await expect(page.getByText("We couldn't find that gift code. Check it and try again.")).toBeVisible()
  // Tried once: gone from the device.
  expect(await page.evaluate(() => localStorage.getItem('alpeak.giftCode'))).toBeNull()
})
