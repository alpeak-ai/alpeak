/** Admin > Versions: which release each platform is on, and where each store stands. The
 *  test server looks nothing up outside (no GitHub, no stores): the stores' answers are
 *  given here, in the server's words (services/api/app/stores.py). */
import { expect, skipWelcome, test } from './fixtures'
import { API_URL } from './env'

test('an admin sees which release each platform is on', async ({ page, request }) => {
  await page.goto('/settings/admin')
  await skipWelcome(page)
  await page.goto('/settings/admin')
  const version = (await (await request.get(`${API_URL}/healthz`)).json()).version as string
  const row = page.getByTestId('admin-row-versions')
  await expect(row).toContainText(version)
  await page.screenshot({ path: 'test-results/versions-1-overview.png', fullPage: true })

  await row.click()
  await expect(page).toHaveURL(/\/settings\/admin\/versions$/)
  await expect(page.getByRole('heading', { name: 'Versions', level: 1 })).toBeVisible()
  // The website only: the stores aren't looked up here.
  await expect(page.getByTestId('admin-version-web')).toContainText(`Live: ${version}Up to date`)
  await expect(page.getByTestId('admin-version-android')).toHaveCount(0)
  await expect(page.getByTestId('admin-version-ios')).toHaveCount(0)
  await expect(page.getByTestId('admin-versions-head')).toHaveText('Nothing to send or publish')
  await page.screenshot({ path: 'test-results/versions-2-screen.png', fullPage: true })

  await page.getByRole('button', { name: 'Back', exact: true }).click()
  await expect(page).toHaveURL(/\/settings\/admin$/)
})

test('each store says where its review stands and what to do next', async ({ page }) => {
  await page.goto('/settings/admin')
  await skipWelcome(page)
  let ios: object | null = null
  let android: object | null = null
  let why = 'Listing releases quota exceeded.'
  await page.route(`${API_URL}/admin/versions`, async (route) => {
    const r = await route.fetch()
    await route.fulfill({ response: r, json: { ...await r.json(), looked_up: true, phone_build: '2.12.0', ios, android, unread: android ? {} : { android: why } } })
  })
  const store = (live: string | null, next: [string, string] | null = null, sees_review = true) =>
    ({ live, next: next && { version: next[0], state: next[1], since: null }, tests: [{ track: 'testflight', version: '2.12.0' }], sees_review })
  const see = async (a: object | null, b: object | null) => {
    ios = a
    android = b
    await page.goto('/settings/admin/versions')
    return [page.getByTestId('admin-version-ios'), page.getByTestId('admin-version-android')]
  }

  // With the stores: nothing to do.
  let [apple, google] = await see(store('2.9.0', ['2.12.0', 'waiting']), store(null, ['2.9.0', 'review']))
  await expect(apple).toContainText('People get 2.9.0 · Next: 2.12.0Waiting for review')
  await expect(google).toContainText('Nobody can get it yet · Next: 2.9.0In review')
  await expect(google).toContainText('2.12.0 is built too. Send it once this one is out.')
  await expect(page.getByTestId('admin-versions-head')).toHaveText('Nothing to send or publish')

  // Ours to move.
  ;[apple, google] = await see(store('2.9.0', ['2.12.0', 'rejected']), store('2.9.0', ['2.12.0', 'approved']))
  await expect(apple).toContainText('Apple refused 2.12.0. The reason is in App Store Connect.')
  await expect(google).toContainText('Publish 2.12.0.')
  await expect(page.getByTestId('admin-versions-head')).toHaveText('2 things to do')
  // A newer build goes instead of an older draft.
  ;[apple, google] = await see(store('2.9.0'), store('2.9.0', ['2.11.0', 'draft']))
  await expect(apple).toContainText('Send 2.12.0 for review.')
  await expect(google).toContainText('Send 2.12.0 for review.')

  // A build that failed at Apple: nothing to send there.
  ;[apple, google] = await see({ ...store(null, ['2.6.1', 'waiting']), tests: [{ track: 'testflight', version: '2.6.1' }] }, { ...store('2.9.0', ['2.9.1', 'review']), tests: [] })
  await expect(apple).toContainText('Next: 2.6.1Waiting for review')
  await expect(apple).toContainText("2.12.0 hasn't reached Apple.")
  await expect(page.getByTestId('admin-versions-head')).toHaveText('1 thing to do')

  // What can't be seen is said, not guessed.
  ;[apple, google] = await see(store('2.9.0', null, false), null)
  await expect(apple).toContainText("This server can't see Apple's review yet.")
  await expect(google).toContainText("Newest build: 2.12.0Can't be read")
  await expect(google).toContainText("Google's answer: Listing releases quota exceeded.")

  // Google's own words are a paragraph with an address in it: the reason, and the page to open.
  why = 'Google Play Android Developer API has not been used in project 123 before or it is disabled. Enable it by visiting https://console.developers.google.com/apis/api/androidpublisher.googleapis.com/overview?project=123 then retry. If you enabled this API recently, wait a few minutes.'
  ;[apple, google] = await see(store('2.9.0'), null)
  await expect(google).toContainText('Google access is turned off for this server.')
  await expect(google).not.toContainText('retry')
  await expect(google.getByRole('link', { name: 'Turn it on' })).toHaveAttribute('href', 'https://console.developers.google.com/apis/api/androidpublisher.googleapis.com/overview?project=123')
  why = 'The caller does not have permission'
  ;[apple, google] = await see(store('2.9.0'), null)
  await expect(google).toContainText("This server's account has no access in Play Console.")
})
