/** Admin > Versions: what runs where. The test server looks nothing up outside (no GitHub,
 *  no stores), so it shows the live version and the apps that called it: this browser (the
 *  website) and an Android app calling the same account. */
import { expect, skipWelcome, test } from './fixtures'
import { API_URL } from './env'

test('an admin sees which version is live and which apps people use', async ({ page, request }) => {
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
  await expect(page.getByTestId('admin-versions-server')).toContainText(`Live now${version}`)
  const apps = page.getByTestId('admin-versions-apps')
  await expect(apps.getByText(`Website ${version}`)).toBeVisible()
  await expect(apps.getByText(`Android ${version}`)).toBeVisible()
  await expect(apps.getByText('store app 2.0.0', { exact: false })).toBeVisible()
  await expect(apps.getByText('On the live version')).toHaveCount(2)
  await expect(page.getByTestId('admin-versions-summary')).toHaveText('Nobody is stuck on an old version.')
  await page.screenshot({ path: 'test-results/versions-2-screen.png', fullPage: true })

  await page.getByRole('button', { name: 'Back', exact: true }).click()
  await expect(page).toHaveURL(/\/settings\/admin$/)
})
