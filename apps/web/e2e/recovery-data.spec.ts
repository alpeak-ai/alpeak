/** Sleep and recovery data do the work on Today: a short night
 *  synced from the phone's health app makes today's workout lighter on its own, the card
 *  says why with Undo, and the check-in's Sleep row shows the night's hours. The baseline numbers
 *  (HRV, resting heart rate) leave Today. Real upload, real sync, real easing. */
import { API_URL, TODAY } from './env'
import { expect, onboard, tab, test } from './fixtures'

type S = { id: string; date: string; status: string }
type PlanShape = { id: string; blocks: { weeks: { sessions: S[] }[] }[] }
const sessionsOf = (plan: PlanShape) =>
  plan.blocks.flatMap((b) => b.weeks.flatMap((w) => w.sessions)).sort((a, b) => a.date.localeCompare(b.date))
const today = () => TODAY

test('a short night eases today\'s workout on its own, and the check-in knows the night', async ({ page }) => {
  await onboard(page)
  const plan: PlanShape = (await (await page.request.get(`${API_URL}/plans`)).json())[0]
  const first = sessionsOf(plan).find((s) => s.status === 'planned') as S
  if (first.date !== today()) {
    const moved = await page.request.post(`${API_URL}/plans/${plan.id}/sessions/${first.id}/move`,
      { data: { new_date: today() } })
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

  // The check-in shows last night's hours; the stars stay theirs to give.
  await page.getByRole('button', { name: 'Check in' }).click()
  await expect(page.getByText('· 5h30')).toBeVisible()
  await expect(page.getByRole('radiogroup', { name: 'Sleep' }).getByRole('radio', { checked: true })).toHaveCount(0)
  await page.getByRole('button', { name: 'Cancel' }).click()

  // The words at each end say which way the stars go.
  await page.getByRole('button', { name: 'Check in' }).click()
  for (const end of ['Bad', 'Great', 'Sore', 'Fresh', 'Stressed']) await expect(page.getByText(end, { exact: true })).toBeVisible()
  await page.getByRole('button', { name: 'Cancel' }).click()

  await note.getByRole('button', { name: 'Do the usual workout instead' }).click()
  await expect(page.getByText('Keeping your usual workout')).toBeVisible()
  await expect(note).toHaveCount(0)
  // Changed their mind: the toast's Undo brings the lighter workout back, Undo and all.
  await page.locator('.toast').getByRole('button', { name: 'Undo' }).click()
  await expect(note).toContainText('Short night (5h30)')
  await note.getByRole('button', { name: 'Do the usual workout instead' }).click()
  await expect(note).toHaveCount(0)
})

test('a good night and good recovery make today\'s workout a little harder, with Undo', async ({ page }) => {
  expect((await page.request.put(`${API_URL}/debug/features/good_days`, { data: { mode: 'on' } })).ok())
    .toBeTruthy()
  await onboard(page)
  const planOf = async (): Promise<PlanShape> => (await (await page.request.get(`${API_URL}/plans`)).json())[0]
  let plan = await planOf()
  const first = sessionsOf(plan).find((s) => s.status === 'planned') as S
  if (first.date !== today()) {
    expect((await page.request.post(`${API_URL}/plans/${plan.id}/sessions/${first.id}/move`,
      { data: { new_date: today() } })).ok()).toBeTruthy()
  }
  // Not in the first workouts: six others are done.
  for (let n = 0; n < 6; n++) {
    plan = await planOf()
    const next = sessionsOf(plan).find((s) => s.status === 'planned' && s.id !== first.id) as S
    expect((await page.request.post(`${API_URL}/plans/${plan.id}/sessions/${next.id}/log`,
      { data: { entries: [] } })).ok()).toBeTruthy()
  }
  // Eight hours of sleep and a resting heart rate under its usual.
  const day = (back: number) => {
    const d = new Date(`${today()}T12:00:00Z`)
    d.setUTCDate(d.getUTCDate() - back)
    return d.toISOString().slice(0, 10)
  }
  const days = Array.from({ length: 10 }, (_, i) => ({ day: day(10 - i), resting_hr: 60 }))
  await page.request.post(`${API_URL}/integrations/health_connect/connect`)
  await page.request.post(`${API_URL}/integrations/health_connect/upload`,
    { data: { days: [...days, { day: today(), sleep_hours: 8, resting_hr: 57 }] } })
  expect((await page.request.post(`${API_URL}/sync/jobs?kind=sync&plan_id=${plan.id}&days=14`)).status()).toBe(202)
  await expect.poll(async () => (await (await page.request.get(`${API_URL}/sync/jobs/latest`)).json()).state)
    .not.toBe('running')

  await page.reload()
  await tab(page, 'Today').click()
  const note = page.getByTestId('eased-note')
  await expect(note).toContainText('You slept 8h00 and recovered well, so today\'s workout is a little harder')
  await note.getByRole('button', { name: 'Do the usual workout instead' }).click()
  await expect(page.getByText('Keeping your usual workout')).toBeVisible()
  await expect(note).toHaveCount(0)
  await page.request.put(`${API_URL}/debug/features/good_days`, { data: { mode: null } })
})

test('the morning nudge: last night and today\'s workout in place of the check-in question', async ({ page }) => {
  const nudge = async (mode: 'on' | null) =>
    expect((await page.request.put(`${API_URL}/debug/features/morning_nudge`, { data: { mode } })).ok()).toBeTruthy()
  await nudge('on')
  try {
    await onboard(page)
    const plan: PlanShape = (await (await page.request.get(`${API_URL}/plans`)).json())[0]
    const first = sessionsOf(plan).find((s) => s.status === 'planned') as S
    if (first.date !== today()) {
      expect((await page.request.post(`${API_URL}/plans/${plan.id}/sessions/${first.id}/move`,
        { data: { new_date: today() } })).ok()).toBeTruthy()
    }
    await page.request.post(`${API_URL}/integrations/health_connect/connect`)
    await page.request.post(`${API_URL}/integrations/health_connect/upload`,
      { data: { days: [{ day: today(), sleep_hours: 7.33 }] } })
    expect((await page.request.post(`${API_URL}/sync/jobs?kind=sync&plan_id=${plan.id}&days=14`)).status()).toBe(202)
    await expect.poll(async () => (await (await page.request.get(`${API_URL}/sync/jobs/latest`)).json()).state)
      .not.toBe('running')

    await page.reload()
    await tab(page, 'Today').click()
    await expect(page.getByText('You slept 7h20. How do you feel?')).toBeVisible()
    await expect(page.getByText('How do you feel today?')).toHaveCount(0)
    await page.getByRole('button', { name: 'Check in' }).click()
    await expect(page.getByText('· 7h20')).toBeVisible()
  } finally {
    await nudge(null)
  }
})
