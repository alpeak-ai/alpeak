/** Timed work in the live workout (cardio, holds): it counts down after a short get-ready
 *  and its rest starts by itself. A goal with cardio in it has timed work. */
import { API_URL } from './env'
import { expect, onboard, tab, test, skipLighter, startWorkout } from './fixtures'

type Rx = { display_name: string; sets: number; work_seconds?: number | null }
type PlanShape = { blocks: { weeks: { sessions: { date: string; prescriptions: Rx[] }[] }[] }[] }

test('a timed set counts down after a get-ready, and its rest starts by itself', async ({ page }) => {
  await onboard(page, {
    // The third goal (fitness, fat loss) puts cardio in the workouts.
    goal: async (flow) => { await flow.getByRole('radio').nth(2).click() },
  })
  // The plan's first workout with a hold, on its day.
  const plans = await (await page.request.get(`${API_URL}/plans`)).json() as PlanShape[]
  const day = plans[0].blocks.flatMap((b) => b.weeks.flatMap((w) => w.sessions))
    .sort((a, b) => a.date.localeCompare(b.date))
    .find((x) => x.prescriptions.some((p) => p.work_seconds))
  expect(day, 'a plan with cardio has timed work').toBeTruthy()
  await page.clock.install({ time: new Date(`${day!.date}T09:00:00+01:00`) })
  await page.clock.resume()
  await page.reload()
  await tab(page, 'Today').click()
  // Timed work done in more than one set, so its rest and next set show (else any).
  const timedAt = day!.prescriptions.map((p, k) => (p.work_seconds ? k : -1)).filter((k) => k >= 0)
  const i = timedAt.find((k) => day!.prescriptions[k].sets > 1) ?? timedAt[0]
  const several = day!.prescriptions[i].sets > 1
  const secs = day!.prescriptions[i].work_seconds!

  await startWorkout(page)
  const live = page.getByTestId('live-workout')
  await live.getByRole('group', { name: 'Exercises' }).getByRole('button').nth(i).click()
  await skipLighter(page)
  await expect(live.getByRole('heading', { level: 1 })).toHaveText(day!.prescriptions[i].display_name)
  // Not started by itself when jumped to: one tap starts it, after a get-ready.
  await expect(live.getByTestId('live-work')).toHaveCount(0)
  await live.getByRole('button', { name: 'Start', exact: true }).click()
  const timer = live.getByTestId('live-work')
  await expect(timer).toContainText('Get ready')
  await page.clock.fastForward(3500)
  await expect(timer).not.toContainText('Get ready')
  await expect(timer).toContainText(/\d+:\d\d/)
  // Time's up: the set is done and its rest (or the next exercise) is on screen, no tap.
  await page.clock.fastForward(secs * 1000)
  await expect(timer).toHaveCount(0)
  if (!several) return
  const rest = page.getByTestId('live-rest')
  await expect(rest).toBeVisible()
  await expect(rest.getByTestId('live-next')).toContainText('set 2 of')
  // The rest runs out: the next set starts counting by itself.
  const left = (await rest.getByRole('timer').textContent())!.match(/(\d+):(\d\d)/)!
  await page.clock.fastForward((Number(left[1]) * 60 + Number(left[2])) * 1000 + 500)
  await expect(rest).toHaveCount(0)
  await expect(live.getByText(/^Set 2 of/)).toBeVisible()
  await expect(timer).toContainText(/\d+:\d\d/)
  // Stopped early, it counts the seconds really done.
  await page.clock.fastForward(5000)
  await live.getByRole('button', { name: 'Done', exact: true }).click()
  await expect(timer).toHaveCount(0)
})
