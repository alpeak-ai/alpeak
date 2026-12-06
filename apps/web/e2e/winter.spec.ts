/** Winter: from 1 December to 6 January a little snow settles on the Alpeak mark, on the app's
 *  first screen, its tab icon and the public pages, then it all goes back to normal by itself. */
import { expect, test, type Page } from './fixtures'

async function newcomerOn(page: Page, day: string): Promise<void> {
  await page.clock.setFixedTime(new Date(`${day}T10:00:00`))
  await page.route('**/auth/config', (route) =>
    route.fulfill({ json: { mode: 'token', issuer: '', client_id: '', new_member: true } }))
  await page.goto('/')
  await expect(page.getByTestId('welcome')).toBeVisible()
}

test('in December the mark on the first screen and the tab icon have snow', async ({ page }) => {
  await newcomerOn(page, '2026-12-15')
  const mark = page.locator('.brand .brand-mark')
  await expect(mark).toBeVisible()
  await expect(mark.locator('.snow-drift')).toHaveCount(1)
  await expect(mark.locator('.flakes i')).toHaveCount(5)
  await expect(page.locator('link[rel="icon"]')).toHaveAttribute('href', /^data:image\/svg\+xml,/)
})

test('on 6 January the snow is still there, on 7 January it is gone', async ({ page }) => {
  await newcomerOn(page, '2027-01-06')
  await expect(page.locator('.brand .snow-drift')).toHaveCount(1)
  await page.clock.setFixedTime(new Date('2027-01-07T10:00:00'))
  await page.reload()
  await expect(page.getByTestId('welcome')).toBeVisible()
  await expect(page.locator('.brand .brand-mark')).toBeVisible()
  await expect(page.locator('.brand .snow-drift')).toHaveCount(0)
  await expect(page.locator('link[rel="icon"]')).toHaveAttribute('href', '/icon.svg')
})

test('with reduced motion the snow is just there, nothing falls', async ({ page }) => {
  await page.emulateMedia({ reducedMotion: 'reduce' })
  await newcomerOn(page, '2026-12-24')
  await expect(page.locator('.brand .snow-drift')).toHaveCount(1)
  await expect(page.locator('.brand .flakes')).toBeHidden()
  // The drift is drawn at full size straight away.
  const anim = await page.locator('.brand .snow-drift').evaluate((el) => getComputedStyle(el).animationName)
  expect(anim).toBe('none')
})

test('the public pages show the snow in winter only', async ({ page }) => {
  await page.clock.setFixedTime(new Date('2026-12-15T10:00:00'))
  for (const path of ['/welcome/index.html', '/welcome/fr/index.html', '/welcome/self-host.html']) {
    await page.goto(path)
    await expect(page.locator('.logo-mark .snow-drift')).toHaveCount(1)
  }
  await page.clock.setFixedTime(new Date('2027-03-01T10:00:00'))
  await page.goto('/welcome/index.html')
  await expect(page.locator('.logo-mark svg')).toBeVisible()
  await expect(page.locator('.logo-mark .snow-drift')).toHaveCount(0)
})
