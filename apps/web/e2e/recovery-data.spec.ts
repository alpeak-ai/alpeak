/** Sleep and recovery data do the work on Today (switch `recovery_data`): a short night
 *  synced from the phone's health app makes today's workout lighter on its own, the card
 *  says why with Undo, and the check-in's Sleep row comes filled in. The baseline numbers
 *  (HRV, resting heart rate) leave Today. Real upload, real sync, real easing. */
import type { APIRequestContext } from '@playwright/test'
import { API_URL, TZ } from './env'
import { expect, onboard, tab, test } from './fixtures'

type S = { id: string; date: string; status: string }
type PlanShape = { id: string; blocks: { weeks: { sessions: S[] }[] }[] }
const sessionsOf = (plan: PlanShape) =>
  plan.blocks.flatMap((b) => b.weeks.flatMap((w) => w.sessions)).sort((a, b) => a.date.localeCompare(b.date))
const today = () => new Date().toLocaleDateString('en-CA', { timeZone: TZ })

async function setForEveryone(request: APIRequestContext, mode: 'on' | 'off' | null) {
  expect((await request.put(`${API_URL}/debug/features/recovery_data`, { data: { mode } })).ok()).toBeTruthy()
}

test('a short night eases today\'s workout on its own, and the check-in knows the night', async ({ page, request }) => {
  await onboard(page)
  try {
    await setForEveryone(request, 'on')
    const plan: PlanShape = (await (await page.request.get(`${API_URL}/plans`)).json())[0]
    const first = sessionsOf(plan).find((s) => s.status === 'planned') as S
    if (first.date !== today()) {
      const moved = await page.request.post(`${API_URL}/plans/${plan.id}/sessions/${first.id}/move`,
        { data: { new_date: today(), anyway: true } })
      expect(moved.ok()).toBeTruthy()
    }
    await page.request.post(`${API_URL}/integrations/health_connect/connect`)
    await page.request.post(`${API_URL}/integrations/health_connect/upload`,
      { data: { days: [{ day: today(), sleep_hours: 5.5 }] } })
    expect((await page.request.post(`${API_URL}/sync/jobs?kind=sync&plan_id=${plan.id}&days=14`)).status()).toBe(202)
    await expect.poll(async () => (await (await page.request.get(`${API_URL}/sync/jobs/latest`)).json()).state)
      .not.toBe('running')

    await page.reload()
    await tab(page, 'Today').click()
    const note = page.getByTestId('eased-note')
    await expect(note).toContainText('Short night (5h30), so today\'s workout is a little lighter')

    // The check-in: last night's sleep is in, as stars and hours.
    await page.getByRole('button', { name: 'Check in' }).click()
    await expect(page.getByText('· 5h30')).toBeVisible()
    await expect(page.getByRole('radiogroup', { name: 'Sleep' }).getByRole('radio', { name: '2 stars' }))
      .toHaveAttribute('aria-checked', 'true')
    await page.getByRole('button', { name: 'Cancel' }).click()

    await note.getByRole('button', { name: 'Undo' }).click()
    await expect(note).toHaveCount(0)
  } finally {
    await setForEveryone(request, null)
  }
})
