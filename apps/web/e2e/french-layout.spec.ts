/** French text is longer than English: every screen is opened in both languages on a phone
 *  and any text that fits in English but spills or gets cut off in French fails the test,
 *  naming the text. Fix it with a shorter French wording (docs/translation/french.md) or
 *  a layout that wraps. */
import type { Page } from '@playwright/test'

import { expect, onboard, tab, test } from './fixtures'

/** Elements whose text is wider than their box (spilling out, or cut off by an ellipsis),
 *  keyed by their place in the page so the two languages can be compared. */
async function overflowing(page: Page): Promise<Map<string, string>> {
  const found = await page.evaluate(() => {
    const path = (el: Element): string => {
      const parts: string[] = []
      for (let e: Element | null = el; e && e !== document.body; e = e.parentElement) {
        const parent: Element | null = e.parentElement
        const i = parent ? Array.prototype.indexOf.call(parent.children, e) : 0
        parts.unshift(`${e.tagName.toLowerCase()}:${i}`)
      }
      return parts.join('>')
    }
    const out: [string, string][] = []
    for (const el of Array.from(document.querySelectorAll('body *'))) {
      if (!(el instanceof HTMLElement) || !el.innerText?.trim()) continue
      const s = getComputedStyle(el)
      if (s.display === 'none' || s.visibility === 'hidden' || el.offsetParent === null && s.position !== 'fixed') continue
      // Scrolling boxes are meant to be wider than they look.
      if (['auto', 'scroll'].includes(s.overflowX)) continue
      // Only the innermost element holding the text: its parents spill because of it.
      if (Array.from(el.children).some((c) => c instanceof HTMLElement && c.innerText?.trim() === el.innerText.trim())) continue
      if (el.scrollWidth > el.clientWidth + 2 && el.clientWidth > 0) out.push([path(el), el.innerText.trim().slice(0, 80)])
    }
    if (document.documentElement.scrollWidth > window.innerWidth + 1) out.push(['page', 'the whole page scrolls sideways'])
    return out
  })
  return new Map(found)
}

async function screens(page: Page, names: [string, string, string, string, string]): Promise<Map<string, string>[]> {
  const nav = page.getByRole('navigation', { name: 'Main' })
  const seen: Map<string, string>[] = []
  for (const name of names) {
    await nav.getByRole('button', { name, exact: true }).click()
    await page.waitForLoadState('networkidle')
    seen.push(await overflowing(page))
  }
  return seen
}

test('French text fits wherever the English does', async ({ page }) => {
  await onboard(page)
  const english = await screens(page, ['Today', 'Plan', 'Coach', 'Profile', 'Settings'])

  await tab(page, 'Settings').click()
  await page.getByRole('button', { name: /^Language/ }).click()
  await page.getByRole('dialog', { name: 'Language' }).getByRole('button', { name: /Français/ }).click()
  await expect(page.getByRole('heading', { name: 'Réglages', level: 1 })).toBeVisible()

  const french = await screens(page, ['Aujourd’hui', 'Programme', 'Coach', 'Profil', 'Réglages'])
  const spills = french.flatMap((screen, i) =>
    [...screen].filter(([where]) => !english[i].has(where)).map(([, text]) => `screen ${i + 1}: “${text}”`))
  expect(spills, 'French text that spills or is cut off where the English fits').toEqual([])
})
