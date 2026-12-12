/** A workout that ends with short hard efforts ends on a few easy minutes before the
 *  summary, not straight after the hardest moment (gym moment switch). */
import type { APIRequestContext } from '@playwright/test'
import { API_URL } from './env'
import { expect, onboard, startWorkout, tab, test } from './fixtures'

type Rx = { id: string; display_name: string; sets: number; work_seconds?: number | null; rest_seconds?: number | null; steady_cardio?: boolean; superset_group?: string | null }
type Day = { id: string; date: string; prescriptions: Rx[] }
type PlanShape = { blocks: { weeks: { sessions: Day[] }[] }[] }

const inWorkout = (d: Day) => {
  const first = d.prescriptions.findIndex((p) => !p.steady_cardio)
  return d.prescriptions.filter((p, k) => !(k > first && p.steady_cardio))
}
const endsHard = (d: Day) => {
  const list = inWorkout(d)
  const last = list[list.length - 1]
  return !!last && !!last.work_seconds && last.sets > 1 && (last.rest_seconds ?? 0) > 0 && !last.superset_group
}

async function gymMoment(request: APIRequestContext, mode: 'on' | null) {
  const r = await request.put(`${API_URL}/admin/features/gym_moment`, { data: { mode } })
  expect(r.ok()).toBeTruthy()
}

test('short hard efforts at the end: easy minutes, then the summary', async ({ page, request }) => {
  await onboard(page, { goal: async (flow) => { await flow.getByRole('radio').nth(2).click() } })
  await gymMoment(request, 'on')
  try {
    const plans = await (await page.request.get(`${API_URL}/plans`)).json() as PlanShape[]
    const day = plans[0].blocks.flatMap((b) => b.weeks.flatMap((w) => w.sessions))
      .sort((a, b) => a.date.localeCompare(b.date)).find(endsHard)
    expect(day, 'a fat-loss plan ends some workouts with short hard efforts').toBeTruthy()
    await page.clock.install({ time: new Date(`${day!.date}T09:00:00+01:00`) })
    await page.clock.resume()
    await page.reload()
    await tab(page, 'Today').click()
    await startWorkout(page)
    await page.getByRole('button', { name: 'Close' }).first().click()

    // Everything done but the last round of the hard efforts.
    const list = inWorkout(day!)
    const last = list[list.length - 1]
    await page.evaluate(({ list, lastId }) => {
      const s = JSON.parse(localStorage.getItem('alpeak.liveWorkout')!)
      const sets: Record<string, unknown[]> = {}
      let steps = 0
      for (const p of list) {
        sets[p.id] = Array.from({ length: p.sets }, (_, i) => ({ kg: '', reps: String(p.work_seconds ?? 10), done: !(p.id === lastId && i === p.sets - 1) }))
        steps += p.sets
      }
      localStorage.setItem('alpeak.liveWorkout', JSON.stringify({ ...s, sets, step: steps - 1, restUntil: null, work: null, warm: 'done' }))
    }, { list, lastId: last.id })
    await page.getByRole('button', { name: 'Resume workout' }).first().click()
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
  } finally {
    await gymMoment(request, null)
  }
})
