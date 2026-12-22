/** The mountain over Today (switch new_look): the way up is the plan, the dot moves
 *  with the workouts done, and the workout stands on the picture. Off: the plain cards. */
import type { APIRequestContext } from '@playwright/test'

import { API_URL } from './env'
import { expect, onboard, tab, test } from './fixtures'

type PlanShape = { id: string; blocks: { weeks: { index: number; sessions: { id: string; date: string }[] }[] }[] }

const everyone = async (request: APIRequestContext, mode: 'on' | 'off' | null) =>
  expect((await request.put(`${API_URL}/debug/features/new_look`, { data: { mode } })).ok()).toBeTruthy()

/** The plan's own workouts, in order (the lead-in week isn't part of the climb). */
async function workouts(request: APIRequestContext) {
  const [plan] = (await (await request.get(`${API_URL}/plans`)).json()) as PlanShape[]
  const all = plan.blocks.flatMap((b) => b.weeks).filter((w) => w.index > 0).flatMap((w) => w.sessions)
    .sort((a, b) => a.date.localeCompare(b.date))
  const finish = async (id: string) =>
    expect((await request.post(`${API_URL}/plans/${plan.id}/sessions/${id}/status`, { data: { status: 'done' } })).ok()).toBeTruthy()
  return { all, finish }
}

test.afterEach(async ({ request }) => everyone(request, null))

test('the dot says which workout this is, moves up once it is done, and opens the plan', async ({ page, request }) => {
  await everyone(request, 'on')
  await onboard(page)
  const { all, finish } = await workouts(request)
  for (const s of all.slice(0, 2)) await finish(s.id)
  await page.clock.setFixedTime(new Date(`${all[2].date}T08:00:00+01:00`))
  await page.goto('/')

  const peak = page.getByTestId('peak')
  await expect(peak).toHaveAttribute('data-light', 'dawn')
  await expect(page.getByRole('heading', { name: 'Today', level: 1 })).toBeAttached()
  await expect(peak.getByRole('button', { name: 'Start workout' })).toBeVisible()
  const place = peak.getByRole('button', { name: `Workout 3 of ${all.length}` })
  await expect(place).toBeVisible()
  // The words under the picture never reach the dot's label.
  const label = (await place.locator('span').boundingBox())!
  const words = (await peak.locator('.upnext').boundingBox())!
  expect(label.y + label.height).toBeLessThanOrEqual(words.y)

  await finish(all[2].id)
  await page.clock.setFixedTime(new Date(`${all[2].date}T18:00:00+01:00`))
  await page.goto('/')
  await expect(peak).toHaveAttribute('data-light', 'dusk')
  await expect(peak.getByRole('heading', { name: 'Nice work' })).toBeVisible()
  await peak.getByRole('button', { name: `3 of ${all.length} done` }).click()
  await expect(page).toHaveURL(/\/plan$/)
})

test('off: Today keeps its plain cards', async ({ page, request }) => {
  await everyone(request, 'off')
  await onboard(page)
  await tab(page, 'Today').click()
  await expect(page.getByRole('heading', { name: 'Today', level: 1 })).toBeVisible()
  await expect(page.locator('.upnext')).toBeVisible()
  await expect(page.getByTestId('peak')).toHaveCount(0)
})
