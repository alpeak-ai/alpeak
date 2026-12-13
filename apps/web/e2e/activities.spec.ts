/** Workouts from a watch or phone show on the plan: a run on its own day (tap for what it
 *  meant for the plan), a strength workout on the plan workout it counted as, and the
 *  sync's details list what came in. Real upload, real sync, real matching. */
import { API_URL, TZ } from './env'
import { expect, onboard, tab, test } from './fixtures'

const day = (offset: number) => new Date(Date.now() + offset * 86_400_000).toLocaleDateString('en-CA', { timeZone: TZ })
const workout = (id: string, d: string, hour: number, minutes: number, sport: string) => ({
  id, sport, calories: 300,
  start: `${d}T${String(hour).padStart(2, '0')}:00:00+01:00`,
  end: `${d}T${String(hour + Math.floor(minutes / 60)).padStart(2, '0')}:${String(minutes % 60).padStart(2, '0')}:00+01:00`,
})

test('a run shows on its day and a strength workout on the plan workout it counted as', async ({ page }) => {
  await onboard(page)
  const plan = (await (await page.request.get(`${API_URL}/plans`)).json())[0]
  // A plan made on a Sunday starts on Monday: today's strength workout needs a plan
  // workout today to count as.
  type S = { id: string; date: string; status: string }
  const sessions: S[] = plan.blocks.flatMap((b: { weeks: { sessions: S[] }[] }) => b.weeks.flatMap((w) => w.sessions))
  const first = sessions.find((x) => x.status === 'planned')!
  if (first.date !== day(0)) {
    const moved = await page.request.post(`${API_URL}/plans/${plan.id}/sessions/${first.id}/move`,
      { data: { new_date: day(0), anyway: true } })
    expect(moved.ok()).toBeTruthy()
  }
  await page.request.post(`${API_URL}/integrations/health_connect/connect`)
  await page.request.post(`${API_URL}/integrations/health_connect/upload`, { data: { workouts: [
    workout('hc-lift', day(0), 6, 50, 'traditionalStrengthTraining'),
    workout('hc-run', day(-1), 7, 60, 'running'),
  ] } })
  expect((await page.request.post(`${API_URL}/sync/jobs?kind=sync&plan_id=${plan.id}&days=14`)).status()).toBe(202)
  // The sync runs after the response: wait for it to end.
  let job = { state: 'running', activities: [] as { name: string }[] }
  await expect.poll(async () => {
    job = await (await page.request.get(`${API_URL}/sync/jobs/latest`)).json()
    return job.state
  }).not.toBe('running')
  expect(job.activities.map((a) => a.name).sort()).toEqual(['Running', 'Traditional strength training'])

  await page.reload()
  await tab(page, 'Plan').click()
  await expect(page.getByText('Via Health Connect · 50 min')).toBeVisible()
  const run = page.getByRole('button', { name: /Running.*60 min · Health Connect/ })
  await expect(run).toBeVisible()
  await expect(run).toHaveAttribute('title', /^Outside your plan\./)
  await run.click()
  const sheet = page.getByRole('dialog')
  await expect(sheet.getByRole('heading', { name: 'Running' })).toBeVisible()
  await expect(sheet).toContainText('Outside your plan.')
  await expect(sheet).not.toContainText(/health_connect|observation|session_id/i)
})
