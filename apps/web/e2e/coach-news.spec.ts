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

test('a question the coach asks is there to answer, whichever tab is open', async ({ page, context }) => {
  await onboard(page)
  const question = "This is the last week of your plan, and it's a lighter one. How has the plan been so far?"
  // Asked by the server's daily run while the app is open: one more message in the chat.
  let asked = false
  await page.route('**/chat/messages*', async (route) => {
    const res = await route.fetch()
    const list = await res.json()
    if (asked) list.push({ ...list[list.length - 1], id: 'asked', role: 'assistant', content: question, plan_diff: null })
    await route.fulfill({ response: res, json: list })
  })
  await Promise.all([page.waitForResponse('**/chat/progress'), page.waitForResponse('**/plans'), page.goto('/today')])
  await page.waitForLoadState('networkidle')
  asked = true
  await context.setOffline(true)
  await context.setOffline(false)
  const card = page.locator('.toast.stays')
  await expect(card).toContainText(question)
  await card.getByRole('button', { name: 'Answer' }).click()
  await expect(page).toHaveURL(/\/coach$/)
  await expect(card).toHaveCount(0)
})
