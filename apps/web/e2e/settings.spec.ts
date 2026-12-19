/** Settings is a few short groups, each a small heading over its own rows, not one long
 *  list. A group with nothing to show on this server is not shown at all. */
import { expect, onboard, tab, test } from './fixtures'
import { API_URL, appNow } from './env'

test('settings rows sit in short groups, in order', async ({ page }) => {
  await onboard(page)
  await tab(page, 'Settings').click()
  // Keyless e2e server: no sign-in, so no "Send feedback" / "Sign out"; Help still has the tour.
  await expect(page.getByRole('heading', { level: 2 })).toHaveText(['Training', 'Preferences', 'Help', 'Account'])
  const group = (name: string) => page.locator('.settings-group').filter({ has: page.getByRole('heading', { name, level: 2 }) })
  // Workouts in your calendar is off by default (the hosted Admin, or FEATURE_<ID>), so not listed here.
  await expect(group('Training').getByRole('button')).toHaveText([/^Reset plan/])
  await expect(group('Preferences').getByRole('button', { name: /^Appearance/ })).toBeVisible()
  await expect(group('Preferences').getByRole('switch', { name: /^Workout sounds/ })).toBeVisible()
  await expect(group('Help').getByRole('button', { name: 'Show me around' })).toBeVisible()
  await expect(group('Account').getByRole('button')).toHaveText([/^Your data/, /^Start over/])
  // Admin stays one row of its own, after every group.
  await expect(page.getByRole('button', { name: 'Admin' })).toBeVisible()
  await expect(page.locator('.settings-group').getByRole('button', { name: 'Admin' })).toHaveCount(0)
})

test('the bottom of settings says which version this is', async ({ page }) => {
  await onboard(page)
  await tab(page, 'Settings').click()
  // Same release on the web and the server: just the number, nothing to act on.
  await expect(page.locator('.version')).toHaveText(/^Version \d+\.\d+\.\d+$/)
})

test('workouts go in their own calendar through a private link they can stop', async ({ page, request, context }) => {
  await context.grantPermissions(['clipboard-read', 'clipboard-write'])
  // Off by default (the hosted Admin, or FEATURE_<ID>): switched on for this test, back to default after.
  const r = await request.put(`${API_URL}/debug/features/calendar_feed`, { data: { mode: 'on' } })
  expect(r.ok()).toBeTruthy()
  try {
  await onboard(page)
  await tab(page, 'Settings').click()
  await page.getByRole('button', { name: /^Workouts in your calendar/ }).click()
  const sheet = page.getByRole('dialog', { name: 'Workouts in your calendar' })
  await expect(sheet.getByRole('button', { name: 'Google Calendar' })).toBeVisible()
  await expect(sheet.getByRole('button', { name: 'Stop sharing' })).toHaveCount(0)

  // The link is made the first time they pick a way to add it.
  await sheet.getByRole('button', { name: 'Copy the link' }).click()
  await expect(page.getByText('Link copied')).toBeVisible()
  const url = await page.evaluate(() => navigator.clipboard.readText())
  expect(url).toMatch(/\/calendar\/[\w-]{30,}\.ics$/)
  const feed = await request.get(`${API_URL}${new URL(url).pathname}`)
  expect(feed.ok()).toBeTruthy()
  const text = await feed.text()
  expect(text).toContain('BEGIN:VCALENDAR')
  expect(text).toContain('SUMMARY:Alpeak: ')

  // Google gets the https link pasted in its "From URL" page (a webcal:// link left an
  // empty calendar named after the link). Google itself isn't opened in tests.
  await context.route('https://calendar.google.com/**', (r) => r.fulfill({ body: 'Google Calendar' }))
  const [google] = await Promise.all([
    page.waitForEvent('popup'),
    sheet.getByRole('button', { name: 'Google Calendar' }).click(),
  ])
  expect(google.url()).toContain('calendar.google.com/calendar/u/0/r/settings/addbyurl')
  await google.close()
  await expect(page.getByText('Link copied: paste it in Google Calendar')).toBeVisible()
  expect(await page.evaluate(() => navigator.clipboard.readText())).toBe(url)

  // Stopping ends the link.
  await sheet.getByRole('button', { name: 'Stop sharing' }).click()
  await expect(sheet.getByRole('button', { name: 'Stop sharing' })).toHaveCount(0)
  expect((await request.get(`${API_URL}${new URL(url).pathname}`)).status()).toBe(404)
  } finally {
    await request.put(`${API_URL}/debug/features/calendar_feed`, { data: { mode: null } })
  }
})

test('membership is read when the app opens and kept, so Settings has it ready', async ({ page }) => {
  // Read only once Settings opened, the Membership row popped in a moment after the screen.
  const read = page.waitForRequest((r) => r.method() === 'GET' && new URL(r.url()).pathname.endsWith('/me/plan'))
  await onboard(page)
  await read
  await expect(page).not.toHaveURL(/\/settings/)
  // Kept on the device for this account, so even a reload on Settings draws it at once.
  await expect.poll(() => page.evaluate(() => JSON.parse(localStorage.getItem('alpeak.membership') ?? 'null')?.membership?.tier))
    .toBeTruthy()
})

/** The browser tests' server sells nothing: answer /me/plan as a server that does. */
async function sellingServer(page: import('@playwright/test').Page, patch: Record<string, unknown>) {
  await page.route(`${API_URL}/me/plan`, async (route) => {
    // A read still on its way when the test ends finds the page gone: nothing to answer.
    const real = await route.fetch().then((r) => r.json()).catch(() => null)
    if (!real) return
    await route.fulfill({ json: { ...real, payments: true, prices: { monthly: { amount_minor: 900, currency: 'CHF' } }, ...patch } })
      .catch(() => {})
  })
}

function isoIn(days: number): string {
  const d = appNow()
  d.setDate(d.getDate() + days)
  return `${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, '0')}-${String(d.getDate()).padStart(2, '0')}`
}

test('the free trial\'s last days say so on Today, which opens Membership', async ({ page }) => {
  await sellingServer(page, { tier: 'trial', trial_ends_on: isoIn(1) })
  await onboard(page)
  const nudge = page.getByTestId('trial-nudge')
  await expect(nudge).toContainText('Your free trial ends tomorrow')
  await nudge.getByRole('button', { name: 'See options' }).click()
  await expect(page).toHaveURL(/\/settings$/)
  const sheet = page.getByRole('dialog', { name: 'Membership' })
  await expect(sheet.getByTestId('membership-status')).toContainText('Free trial until')
  await expect(sheet.getByRole('button', { name: 'Continue to payment' })).toBeVisible()
  // The Settings row says when, so it's clear where to go before it ends.
  await sheet.getByRole('button', { name: 'Close', exact: true }).click()
  await expect(page.getByRole('button', { name: /^Membership/ })).toContainText('Trial ends')
})

test('a trial with weeks left says nothing on Today', async ({ page }) => {
  await sellingServer(page, { tier: 'trial', trial_ends_on: isoIn(20) })
  await onboard(page)
  await expect(page.getByTestId('trial-nudge')).toHaveCount(0)
})

test('just after the trial ended, Today says so and Settings says the trial ended', async ({ page }) => {
  await sellingServer(page, { tier: 'free', trial_ends_on: null, trial_ended_on: isoIn(-1) })
  await onboard(page)
  await expect(page.getByTestId('trial-nudge')).toContainText('Your free trial ended on')
  await tab(page, 'Settings').click()
  await expect(page.getByRole('button', { name: /^Membership/ })).toContainText('Trial ended')
})
