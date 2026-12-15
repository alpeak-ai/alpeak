/** German words run long: every tab, plus the workout sheet and the language sheet, is
 *  opened in English and in German on a phone, and any text that fits in English but
 *  spills or gets cut off in German fails the test, naming the text. Fix it with a shorter
 *  German wording (docs/translation/german.md) or a layout that wraps, never a smaller font.
 *  German is still being translated, so it is picked on the Admin page. */
import type { Page } from '@playwright/test'

import { expect, onboard, test } from './fixtures'

/** Elements whose text is wider than their box, keyed by their place in the page. */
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
      if (['auto', 'scroll'].includes(s.overflowX)) continue
      if (Array.from(el.children).some((c) => c instanceof HTMLElement && c.innerText?.trim() === el.innerText.trim())) continue
      if (el.scrollWidth > el.clientWidth + 2 && el.clientWidth > 0) out.push([path(el), el.innerText.trim().slice(0, 80)])
    }
    if (document.documentElement.scrollWidth > window.innerWidth + 1) out.push(['page', 'the whole page scrolls sideways'])
    return out
  })
  return new Map(found)
}

type Words = { tabs: [string, string, string, string, string]; details: string; close: string; language: RegExp }

const EN: Words = { tabs: ['Today', 'Plan', 'Coach', 'Profile', 'Settings'], details: 'Workout details', close: 'Close', language: /^Language/ }
const DE: Words = { tabs: ['Heute', 'Training', 'Coach', 'Profil', 'Einstellungen'], details: 'Workout-Details', close: 'Schließen', language: /^Sprache/ }

/** Each tab, then the first workout opened on the plan and its sheet, then the language sheet. */
async function screens(page: Page, w: Words): Promise<Map<string, string>[]> {
  const nav = page.getByRole('navigation', { name: 'Main' })
  const seen: Map<string, string>[] = []
  for (const name of w.tabs) {
    await nav.getByRole('button', { name, exact: true }).click()
    await page.waitForLoadState('networkidle')
    seen.push(await overflowing(page))
  }
  await nav.getByRole('button', { name: w.tabs[1], exact: true }).click()
  await page.locator('.srow').first().getByRole('button').first().click()
  await page.getByRole('button', { name: w.details }).first().waitFor()
  seen.push(await overflowing(page))
  await page.getByRole('button', { name: w.details }).first().click()
  await expect(page.getByRole('dialog')).toBeVisible()
  seen.push(await overflowing(page))
  await page.getByRole('dialog').getByRole('button', { name: w.close }).first().click()

  await nav.getByRole('button', { name: w.tabs[4], exact: true }).click()
  await page.getByRole('button', { name: w.language }).click()
  await expect(page.getByRole('dialog')).toBeVisible()
  seen.push(await overflowing(page))
  await page.getByRole('dialog').getByRole('button', { name: w.close }).first().click()
  return seen
}

test('German text fits wherever the English does', async ({ page }) => {
  await onboard(page)
  const english = await screens(page, EN)

  await page.getByRole('button', { name: 'Admin' }).click()
  await page.getByRole('button', { name: 'Languages being translated' }).click()
  await page.getByRole('dialog').getByRole('button', { name: /Deutsch/ }).click()
  await page.getByRole('navigation', { name: 'Main' }).getByRole('button', { name: 'Einstellungen', exact: true }).click()
  await expect(page.getByRole('heading', { name: 'Einstellungen', level: 1 })).toBeVisible()

  const german = await screens(page, DE)
  const spills = german.flatMap((screen, i) =>
    [...screen].filter(([where]) => !english[i].has(where)).map(([, text]) => `screen ${i + 1}: “${text}”`))
  expect(spills, 'German text that spills or is cut off where the English fits').toEqual([])
})
