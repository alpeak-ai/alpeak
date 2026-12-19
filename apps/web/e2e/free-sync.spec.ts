/** Free (after the trial): syncing with Garmin and health apps is part of a membership
 *  (Thib, 2026-12-19). Connected apps says so and leads to the options; the server refuses
 *  the sync itself (services/api tests/test_entitlements.py). */
import { expect, onboard, test } from './fixtures'

test('on Free, Connected apps says syncing is part of a membership and leads to the options', async ({ page }) => {
  await onboard(page)
  await page.route('**/integrations', async (route) => {
    try {
      const res = await route.fetch()
      // A Garmin connection to show (the keyless test server has none to offer).
      const garmin = {
        id: 'garmin', name: 'Garmin', capabilities: ['workouts', 'recovery'], state: 'connected',
        connect_method: 'garmin_consent', summary: '', last_sync_at: null, last_sync_ok: null,
        last_sync_detail: '', can_disconnect: true, can_send_workouts: false,
      }
      await route.fulfill({ response: res, json: { ...(await res.json()), providers: [garmin], any_connected: true, membership_needed: true } })
    } catch { /* the page moved on */ }
  })
  await page.goto('/settings')
  await page.getByRole('button', { name: /^Connected apps/ }).click()
  // Still listed, and can still be disconnected; it just doesn't sync.
  await expect(page.getByRole('button', { name: /^Garmin/ })).toContainText('Paused')
  await page.getByRole('button', { name: /^Garmin/ }).click()
  await expect(page.getByRole('button', { name: 'Sync now' })).toHaveCount(0)
  await expect(page.getByRole('button', { name: 'Disconnect…' })).toBeVisible()
  const note = page.getByTestId('sync-membership')
  await expect(note).toContainText('Syncing with Garmin and health apps is part of a membership.')
  await note.getByRole('button', { name: 'See options' }).click()
  await expect(page.getByRole('dialog', { name: 'Membership' })).toBeVisible()
})
