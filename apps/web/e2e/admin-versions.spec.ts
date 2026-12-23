/** Admin > Versions: which release each platform is on. The test server looks nothing up
 *  outside (no GitHub, no stores), so it shows the website and the phone apps that called
 *  it: here an Android app calling the same account. */
import { expect, skipWelcome, test } from './fixtures'
import { API_URL } from './env'

test('an admin sees which release each platform is on', async ({ page, request }) => {
  await page.goto('/settings/admin')
  await skipWelcome(page)
  const version = (await (await request.get(`${API_URL}/healthz`)).json()).version as string
  // An Android app on an older store version, already running the newest screens.
  await request.get(`${API_URL}/me/plan`, { headers: { 'X-Alpeak-Client': `platform=android; app=2.0.0; bundle=${version}; shell=0123456789abcdef` } })
  await page.goto('/settings/admin')
  const row = page.getByTestId('admin-row-versions')
  await expect(row).toContainText(version)
  await page.screenshot({ path: 'test-results/versions-1-overview.png', fullPage: true })

  await row.click()
  await expect(page).toHaveURL(/\/settings\/admin\/versions$/)
  await expect(page.getByRole('heading', { name: 'Versions', level: 1 })).toBeVisible()
  // One row per platform: the website, and the Android app that called (stores aren't looked up here).
  await expect(page.getByTestId('admin-version-web')).toContainText(`Live: ${version}Up to date`)
  await expect(page.getByTestId('admin-version-android')).toContainText(`People get ${version}Up to date`)
  await expect(page.getByTestId('admin-version-ios')).toHaveCount(0)
  await expect(page.getByTestId('admin-versions-head')).toHaveText('Everything is up to date')
  await page.screenshot({ path: 'test-results/versions-2-screen.png', fullPage: true })

  await page.getByRole('button', { name: 'Back', exact: true }).click()
  await expect(page).toHaveURL(/\/settings\/admin$/)
})
