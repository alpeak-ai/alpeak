/** The coach's news on another tab (a question it asks, a plan it changed) stays until the
 *  person closes it, swipes it away or opens the chat. */
import { expect, onboard, tab, test, type Page } from './fixtures'

/** An injury saved on Profile: the plan changes, and the news shows there. */
async function news(page: Page, injury: string) {
  await page.goto('/profile/body')
  await page.getByRole('button', { name: /^Injuries/ }).click()
  const sheet = page.getByRole('dialog')
  await sheet.getByPlaceholder('Add…').fill(injury)
  await sheet.getByRole('button', { name: 'Add', exact: true }).click()
  await sheet.getByRole('button', { name: 'Save' }).click()
  const card = page.locator('.toast.stays')
  await expect(card).toContainText('Plan updated')
  return card
}

/** One finger across the card. */
async function swipe(page: Page, by: number) {
  const box = (await page.locator('.toast.stays > span').boundingBox())!
  const cdp = await page.context().newCDPSession(page)
  const x = box.x + box.width / 2
  const y = box.y + box.height / 2
  await cdp.send('Input.dispatchTouchEvent', { type: 'touchStart', touchPoints: [{ x, y }] })
  for (let i = 1; i <= 5; i++) {
    await page.waitForTimeout(40)
    await cdp.send('Input.dispatchTouchEvent', { type: 'touchMove', touchPoints: [{ x: x + (by * i) / 5, y }] })
  }
  await cdp.send('Input.dispatchTouchEvent', { type: 'touchEnd', touchPoints: [] })
}

test("the coach's news stays until it is closed", async ({ page }) => {
  await onboard(page)
  const card = await news(page, 'lower back')
  // Longer than any message that goes by itself, and on whichever tab.
  await page.waitForTimeout(9000)
  await expect(card).toBeVisible()
  await tab(page, 'Today').click()
  await expect(card).toBeVisible()
  await card.getByRole('button', { name: 'Close' }).click()
  await expect(card).toHaveCount(0)
})

test("the coach's news can be swiped away, and opening the chat clears it", async ({ page }) => {
  await onboard(page)
  const card = await news(page, 'lower back')
  // A nudge isn't a swipe: it goes back to its place, and the page behind stays.
  await swipe(page, 15)
  await expect(card).toBeVisible()
  await swipe(page, 160)
  await expect(card).toHaveCount(0)
  await expect(page).toHaveURL(/\/profile\/body$/)

  const next = await news(page, 'knee')
  await tab(page, 'Coach').click()
  await expect(next).toHaveCount(0)
})
