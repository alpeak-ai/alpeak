/** Appearance in Settings: Automatic (the device's setting) by default, Light or Dark
 *  applied at once, kept on this device across a reload and set before the first paint. */
import { expect, onboard, tab, test } from './fixtures'

const DARK_BG = 'rgb(15, 22, 27)'
const LIGHT_BG = 'rgb(244, 247, 249)'

test('dark or light can be picked in Settings and stays after a reload', async ({ page }) => {
  await page.emulateMedia({ colorScheme: 'light' })
  await onboard(page)
  await tab(page, 'Settings').click()
  const row = page.getByRole('button', { name: /^Appearance/ })
  await expect(row).toContainText('Automatic')
  await expect(page.locator('html')).toHaveAttribute('data-theme', 'light')

  await row.click()
  const sheet = page.getByRole('dialog', { name: 'Appearance' })
  await expect(sheet.getByRole('button', { name: 'Automatic' })).toHaveAttribute('aria-pressed', 'true')
  await sheet.getByRole('button', { name: 'Dark' }).click()
  await expect(sheet).toBeHidden()
  await expect(row).toContainText('Dark')
  await expect(page.locator('body')).toHaveCSS('background-color', DARK_BG)

  // Before any app code runs (no flash of light on load).
  await page.reload({ waitUntil: 'commit' })
  await page.waitForFunction(() => document.body !== null)
  expect(await page.evaluate(() => document.documentElement.dataset.theme)).toBe('dark')
  await expect(page.locator('meta[name="theme-color"]').first()).toHaveAttribute('content', '#0f161b')

  // Light wins over a dark device.
  await page.emulateMedia({ colorScheme: 'dark' })
  await page.getByRole('button', { name: /^Appearance/ }).click()
  await page.getByRole('dialog', { name: 'Appearance' }).getByRole('button', { name: 'Light' }).click()
  await expect(page.locator('body')).toHaveCSS('background-color', LIGHT_BG)

  // Automatic follows the device again, live.
  await page.getByRole('button', { name: /^Appearance/ }).click()
  await page.getByRole('dialog', { name: 'Appearance' }).getByRole('button', { name: 'Automatic' }).click()
  await expect(page.locator('html')).toHaveAttribute('data-theme', 'dark')
  await page.emulateMedia({ colorScheme: 'light' })
  await expect(page.locator('html')).toHaveAttribute('data-theme', 'light')
})
