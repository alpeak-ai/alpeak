/** A workout that ends with short hard efforts ends on a few easy minutes before the
 *  summary, not straight after the hardest moment. */
import { API_URL } from './env'
import { expect, onboard, onWorkoutDay, startWorkout, test } from './fixtures'

type Rx = { id: string; display_name: string; sets: number; work_seconds?: number | null; rest_seconds?: number | null; steady_cardio?: boolean; superset_group?: string | null }
type Day = { id: string; date: string; prescriptions: Rx[] }
type PlanShape = { id: string; blocks: { weeks: { sessions: Day[] }[] }[] }

const inWorkout = (d: Day) => {
  const first = d.prescriptions.findIndex((p) => !p.steady_cardio)
  return d.prescriptions.filter((p, k) => !(k > first && p.steady_cardio))
}
const endsHard = (d: Day) => {
  const list = inWorkout(d)
  const last = list[list.length - 1]
  return !!last && !!last.work_seconds && last.sets > 1 && (last.rest_seconds ?? 0) > 0 && !last.superset_group
}

test('short hard efforts at the end: easy minutes, then the summary', async ({ page }) => {
  await onboard(page, { goal: async (flow) => { await flow.getByRole('radio').nth(2).click() } })
  const plans = await (await page.request.get(`${API_URL}/plans`)).json() as PlanShape[]
  const day = plans[0].blocks.flatMap((b) => b.weeks.flatMap((w) => w.sessions))
    .sort((a, b) => a.date.localeCompare(b.date)).find(endsHard)
  expect(day, 'a fat-loss plan ends some workouts with short hard efforts').toBeTruthy()
  await onWorkoutDay(page, plans[0], day!.date)
  await startWorkout(page)
  await page.getByRole('button', { name: 'Close' }).first().click()

  // Everything done but the last round of the hard efforts.
  const list = inWorkout(day!)
  const last = list[list.length - 1]
  await page.evaluate(({ list, lastId }) => {
    const s = JSON.parse(localStorage.getItem('alpeak.liveWorkout')!)
    const sets: Record<string, unknown[]> = {}
    for (const p of list) {
      sets[p.id] = Array.from({ length: p.sets }, (_, i) => ({ kg: '', reps: String(p.work_seconds ?? 10), done: !(p.id === lastId && i === p.sets - 1) }))
    }
    localStorage.setItem('alpeak.liveWorkout', JSON.stringify({ ...s, sets, step: { pid: lastId, set: sets[lastId].length - 1 }, rest: null, after: null, work: null, warm: 'done' }))
  }, { list, lastId: last.id })
  await page.reload()
  await page.getByRole('button', { name: 'Back to workout', exact: true }).first().click()
  const live = page.getByTestId('live-workout')
  await expect(live.getByRole('heading', { level: 1 })).toHaveText(last.display_name)
  await live.getByRole('button', { name: 'Start', exact: true }).click()
  await page.clock.fastForward(3500 + last.work_seconds! * 1000)

  const easy = page.getByTestId('live-easy')
  await expect(easy).toBeVisible()
  await expect(easy.getByText(`${last.display_name}, at an easy pace`)).toBeVisible()
  await page.clock.fastForward(last.rest_seconds! * 1000 + 500)
  await expect(easy).toHaveCount(0)
  await expect(page.getByTestId('live-summary')).toBeVisible()
})
