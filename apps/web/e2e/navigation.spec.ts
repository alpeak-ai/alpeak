/** Tabs have their own URLs: deep links, the back button, and the Coach thread surviving
 *  tab switches. */
import { readFileSync } from 'node:fs'

import { expect, onboard, skipWelcome, tab, test } from './fixtures'

const TABS = [
  { name: 'Today', path: '/' },
  { name: 'Plan', path: '/plan' },
  { name: 'Coach', path: '/coach' },
  { name: 'Profile', path: '/profile' },
  { name: 'Settings', path: '/settings' },
] as const

test('each tab has a URL that opens it directly', async ({ page }) => {
  await page.goto('/')
  await skipWelcome(page)
  for (const t of TABS) {
    await page.goto(t.path)
    // Before the first plan, Coach is setup, full screen without the tabs.
    if (t.name === 'Coach') { await expect(page.getByTestId('setup-flow')).toBeVisible(); continue }
    await expect(tab(page, t.name)).toHaveAttribute('aria-current', 'page')
    if (t.name !== 'Coach') await expect(page.getByRole('heading', { name: t.name, level: 1 })).toBeVisible()
  }
})

test('the back button returns to the previous tab', async ({ page }) => {
  await page.goto('/')
  await skipWelcome(page)
  // Setup has no tabs: from Today they show.
  await page.goto('/')
  await tab(page, 'Today').click()
  await tab(page, 'Plan').click()
  await expect(page).toHaveURL(/\/plan$/)
  await tab(page, 'Profile').click()
  await expect(page).toHaveURL(/\/profile$/)
  await page.goBack()
  await expect(page).toHaveURL(/\/plan$/)
  await expect(tab(page, 'Plan')).toHaveAttribute('aria-current', 'page')
})

test('the coach thread is still there after visiting other tabs', async ({ page }) => {
  await onboard(page)
  await tab(page, 'Coach').click()
  const thread = page.getByRole('log')
  await expect(thread.getByText(/Your plan is ready/)).toBeVisible()
  await tab(page, 'Plan').click()
  await tab(page, 'Coach').click()
  await expect(thread.getByText(/Your plan is ready/)).toBeVisible()
  // And after a reload it comes back from the server.
  await page.reload()
  await expect(page.getByRole('log').getByText(/Your plan is ready/)).toBeVisible()
})

test('with no model key, chat says the coach is offline', async ({ page }) => {
  await onboard(page)
  await tab(page, 'Coach').click()
  await expect(page.getByText('The coach is offline right now. You can still log workouts.')).toBeVisible()
  await expect(page.getByRole('textbox', { name: 'Message' })).toBeDisabled()
})

test('Settings is its own tab and shows the running version; old addresses still work', async ({ page }) => {
  const version = readFileSync(new URL('../../../VERSION', import.meta.url), 'utf8').trim()
  await page.goto('/')
  await skipWelcome(page)
  await page.getByTestId('setup-flow').getByRole('button', { name: 'Settings' }).click()
  await expect(page).toHaveURL(/\/settings$/)
  await tab(page, 'Settings').click()
  await expect(page).toHaveURL(/\/settings$/)
  await expect(page.getByRole('heading', { name: 'Settings', level: 1 })).toBeVisible()
  await expect(page.getByText(`Version ${version}`)).toBeVisible()
  await page.reload()
  await expect(page.getByRole('heading', { name: 'Settings', level: 1 })).toBeVisible()
  // Links from before the split land on the right screen.
  await page.goto('/you/settings')
  await expect(page).toHaveURL(/\/settings$/)
  await expect(tab(page, 'Settings')).toHaveAttribute('aria-current', 'page')
  await page.goto('/you')
  await expect(page).toHaveURL(/\/profile$/)
  await expect(page.getByRole('heading', { name: 'Profile', level: 1 })).toBeVisible()
})
