/** Invite a friend (src/components/Invite.tsx; server: app/billing/invites.py, whose own
 *  tests cover who earns a month and how it's given). The browser tests' server sells
 *  nothing, so what a selling server answers is filled in here. */
import { API_URL } from './env'
import { expect, onboard, tab, test, type Page } from './fixtures'

const LINK = 'https://app.example.test/?ref=i-abc'

async function canInvite(page: Page, invite: Record<string, unknown> = {}, plan: Record<string, unknown> = {}) {
  await page.route(`${API_URL}/me/features`, (r) => r.fulfill({ json: { features: { invite_friends: true } } }))
  await page.route(`${API_URL}/me/invite`, (r) => r.fulfill({ json: { link: LINK, earned: 0, limit: 2, days_left: null, ...invite } }))
  await page.route(`${API_URL}/me/plan`, async (r) => {
    const real = await r.fetch().then((x) => x.json()).catch(() => null)
    if (real) await r.fulfill({ json: { ...real, payments: true, ...plan } }).catch(() => {})
  })
}

test('Settings has their link to send, through the share menu or copied', async ({ page, context }) => {
  await context.grantPermissions(['clipboard-read', 'clipboard-write'])
  await page.addInitScript(() => {
    navigator.share = (data) => { (window as unknown as { shared: unknown }).shared = data; return Promise.resolve() }
  })
  await canInvite(page, { earned: 1, days_left: 2 })
  await onboard(page)
  await tab(page, 'Settings').click()
  await page.getByRole('button', { name: 'Invite a friend' }).click()
  const sheet = page.getByRole('dialog', { name: 'Invite a friend' })
  await expect(sheet).toContainText('1 of 2')
  await expect(sheet.getByTestId('invited-left')).toContainText('2 more days')
  await sheet.getByRole('button', { name: 'Send my link' }).click()
  expect(await page.evaluate(() => (window as unknown as { shared: { url: string } }).shared.url)).toBe(LINK)
  await sheet.getByRole('button', { name: 'Copy my link' }).click()
  await expect(page.getByText('Link copied')).toBeVisible()
  expect(await page.evaluate(() => navigator.clipboard.readText())).toBe(LINK)
})

test('a server that sells nothing offers no invite', async ({ page }) => {
  await canInvite(page, {}, { payments: false })
  await onboard(page)
  await tab(page, 'Settings').click()
  await expect(page.getByRole('button', { name: 'Appearance' })).toBeVisible()
  await expect(page.getByRole('button', { name: 'Invite a friend' })).toHaveCount(0)
})

test('a free month to come shows on Membership, and the trial does not nag', async ({ page }) => {
  const soon = new Date(Date.now() + 86_400_000).toISOString().slice(0, 10)
  await canInvite(page, {}, { tier: 'trial', trial_ends_on: soon, free_months: 1 })
  await onboard(page)
  await expect(page.getByTestId('trial-nudge')).toHaveCount(0)
  await tab(page, 'Settings').click()
  await expect(page.getByRole('button', { name: /^Membership/ })).toContainText('Free until')
  await page.getByRole('button', { name: /^Membership/ }).click()
  await expect(page.getByTestId('membership-status')).toContainText('then a free month from an invite, until')
})

test("a friend's link says who invited them, also the next day, and is sent once they join", async ({ page }) => {
  await page.route('**/auth/config', (r) =>
    r.fulfill({ json: { mode: 'token', issuer: '', client_id: '', new_member: true } }))
  await page.route(`${API_URL}/invites/i-abc`, (r) => r.fulfill({ json: { name: 'Amy', free_days: 30 } }))
  await page.goto('/?ref=i-abc')
  await expect(page.getByTestId('invited-line')).toContainText('Amy invited you.')
  // Closed and opened again later, without the code: a new tab keeps no session storage.
  await page.evaluate(() => sessionStorage.clear())
  await page.goto('/')
  await expect(page.getByTestId('invited-line')).toContainText('Amy invited you.')
  const sent = page.waitForRequest((r) => r.url().endsWith('/me/came-from'))
  await page.getByRole('button', { name: 'I already have an account' }).click()
  await page.getByRole('button', { name: 'Sign in', exact: true }).click()
  await page.getByRole('checkbox', { name: /I agree/ }).check()
  await page.getByRole('checkbox', { name: /18 or older/ }).check()
  await page.getByRole('button', { name: 'Continue' }).click()
  expect((await sent).postDataJSON()).toEqual({ ref: 'i-abc', platform: 'web' })
  expect(await page.evaluate(() => localStorage.getItem('alpeak.ref'))).toBeNull()
})
