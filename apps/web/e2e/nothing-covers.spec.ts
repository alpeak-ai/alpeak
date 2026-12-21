/** Nothing floats over what the athlete reads or taps: no tip, hint or card covers the
 *  chat (its last message, the quick replies, the message box) or the top of a tab, on a
 *  phone or a desktop, the first time each tab opens after setup. Checked by asking the
 *  browser what is on top at points inside each element, so any overlay that lands there
 *  fails, whatever it is called. */
import { expect, onboard, tab, test, type Page } from './fixtures'
import type { Locator } from '@playwright/test'

/** The element itself (or something inside it) is what a tap at its centre, top and bottom
 *  would hit. Points are taken inside the part that shows on screen. */
async function uncovered(el: Locator): Promise<string | null> {
  await el.scrollIntoViewIfNeeded()
  return el.evaluate((node) => {
    const r = node.getBoundingClientRect()
    const top = Math.max(r.top, 0) + 6
    const bottom = Math.min(r.bottom, window.innerHeight) - 6
    const x = r.left + r.width / 2
    for (const y of [top, (top + bottom) / 2, bottom]) {
      if (bottom <= top) return 'not on screen'
      const hit = document.elementFromPoint(x, y)
      if (hit && hit !== node && !node.contains(hit)) {
        return `covered at (${Math.round(x)}, ${Math.round(y)}) by <${hit.tagName.toLowerCase()} class="${hit.className}">${(hit.textContent ?? '').slice(0, 80)}`
      }
    }
    return null
  })
}

async function checkTabs(page: Page) {
  // Coach: the last message, every quick reply, and the message box.
  await tab(page, 'Coach').click()
  await expect(page).toHaveURL(/\/coach$/)
  const messages = page.locator('.msg:visible')
  await expect(messages.last()).toBeVisible()
  // Let anything that fades in arrive first.
  await page.waitForTimeout(500)
  expect(await uncovered(messages.last()), 'last coach message').toBeNull()
  const quick = page.getByTestId('quick-replies').filter({ visible: true }).getByRole('button')
  for (let i = 0; i < (await quick.count()); i++) expect(await uncovered(quick.nth(i)), 'quick reply').toBeNull()
  expect(await uncovered(page.getByRole('textbox', { name: 'Message' })), 'message box').toBeNull()

  // The other tabs: down the middle of the screen, from the top to just above the tab bar,
  // a tap lands on the tab's own content (or its background), never on something laid over it.
  for (const name of ['Plan', 'Profile', 'Today'] as const) {
    await tab(page, name).click()
    await page.waitForTimeout(500)
    const over = await page.evaluate(() => {
      const main = document.querySelector('.main')!
      const bar = document.querySelector('.tabbar')!.getBoundingClientRect().top
      const x = window.innerWidth / 2
      for (let y = 8; y < bar - 4; y += 12) {
        const hit = document.elementFromPoint(x, y)
        if (hit && !main.contains(hit) && !hit.contains(main)) {
          return `covered at (${Math.round(x)}, ${y}) by <${hit.tagName.toLowerCase()} class="${hit.className}">${(hit.textContent ?? '').slice(0, 80)}`
        }
      }
      return null
    })
    expect(over, `${name} tab`).toBeNull()
  }
}

test('on a phone, nothing covers the chat or the top of a tab after setup', async ({ page }) => {
  await onboard(page)
  await checkTabs(page)
  // What scrolls under the tab bar is blurred, so it never reads through the icons (the
  // production build, in Chrome: a Safari-only blur would leave Android without it).
  expect(await page.locator('.tabbar').evaluate((el) => getComputedStyle(el).backdropFilter)).toContain('blur')
})

test('on a desktop, nothing covers the chat or the top of a tab after setup', async ({ page }) => {
  await page.setViewportSize({ width: 1280, height: 800 })
  await onboard(page)
  await checkTabs(page)
})
