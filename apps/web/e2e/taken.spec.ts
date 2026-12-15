/** "Taken?" in the live workout: the machine is busy. Do it later moves the exercise to the
 *  end (the next one comes up, the moved one comes back last); swap for now picks from the
 *  swap choices, fetched as the workout started, with a weight to start from. */
import type { APIRequestContext } from '@playwright/test'
import { API_URL } from './env'
import type { Page } from '@playwright/test'
import { expect, onboard, skipLighter, startWorkout, tab, test } from './fixtures'

type PlanShape = { blocks: { weeks: { sessions: { id: string; date: string }[] }[] }[] }

async function gymMoment(request: APIRequestContext, mode: 'on' | null) {
  const r = await request.put(`${API_URL}/debug/features/gym_moment`, { data: { mode } })
  expect(r.ok()).toBeTruthy()
}

type Rx = { id: string; display_name: string; needs_station?: boolean; steady_cardio?: boolean }
type Day = { id: string; date: string; prescriptions: Rx[] }

/** Onboarded, in the live workout of the first day with an exercise done at a station,
 *  on that exercise. */
async function onStation(page: Page) {
  await onboard(page)
  const plans = (await (await page.request.get(`${API_URL}/plans`)).json()) as { blocks: { weeks: { sessions: Day[] }[] }[] }[]
  const day = plans[0].blocks.flatMap((b) => b.weeks.flatMap((w) => w.sessions)).sort((a, b) => a.date.localeCompare(b.date))
    .find((d) => d.prescriptions.some((p) => p.needs_station))
  expect(day, 'a gym plan has machine, cable or barbell work').toBeTruthy()
  const list = day!.prescriptions.filter((p, k) => !(k > 0 && p.steady_cardio))
  const i = list.findIndex((p) => p.needs_station)
  await page.clock.install({ time: new Date(`${day!.date}T09:00:00+01:00`) })
  await page.clock.resume()
  await page.reload()
  await tab(page, 'Today').click()
  await startWorkout(page)
  const live = page.getByTestId('live-workout')
  await live.getByRole('group', { name: 'Exercises' }).getByRole('button').nth(i).click()
  await skipLighter(page)
  await expect(live.getByRole('heading', { level: 1 })).toHaveText(list[i].display_name)
  return { live, list, i }
}

test('taken: only on station work; do it later brings the next exercise up', async ({ page, request }) => {
  await gymMoment(request, 'on')
  try {
    const { live, list, i } = await onStation(page)
    await live.getByTestId('live-taken').click()
    await page.getByRole('dialog', { name: 'Taken?' }).getByTestId('taken-later').click()
    await expect(live.getByRole('heading', { level: 1 })).not.toHaveText(list[i].display_name)
    // Dumbbells and bodyweight work: no "Taken?" (a lighter or heavier pair is always free).
    const free = list.findIndex((p) => !p.needs_station)
    if (free >= 0) {
      await live.getByRole('group', { name: 'Exercises' }).getByRole('button').nth(free).click()
      await skipLighter(page)
      await expect(live.getByRole('heading', { level: 1 })).toHaveText(list[free].display_name)
      await expect(live.getByTestId('live-taken')).toHaveCount(0)
    }
  } finally {
    await gymMoment(request, null)
  }
})

test('taken: swap it for now, with a weight to start from', async ({ page, request }) => {
  await gymMoment(request, 'on')
  try {
    const { live, list, i } = await onStation(page)
    await live.getByTestId('live-taken').click()
    const sheet = page.getByRole('dialog', { name: 'Taken?' })
    const option = sheet.getByTestId('taken-options').getByRole('button').first()
    const label = (await option.textContent())!
    const picked = label.split(' · ')[0]
    await option.click()
    const heading = live.getByRole('heading', { level: 1 })
    await expect(heading).toHaveText(picked)
    await expect(live.getByText(`Instead of ${list[i].display_name}`)).toBeVisible()
    if (label.includes(' · ')) {
      const kg = label.split(' · ')[1].replace(/\s*kg( per (dumbbell|kettlebell))?$/, '')
      await expect(live.getByRole('textbox', { name: /kg/ }).first()).toHaveValue(kg)
    }
  } finally {
    await gymMoment(request, null)
  }
})

test('the saved workout says the next weight for the first lift', async ({ page, request }) => {
  await onboard(page)
  await gymMoment(request, 'on')
  try {
    const plans = (await (await page.request.get(`${API_URL}/plans`)).json()) as PlanShape[]
    const first = plans[0].blocks.flatMap((b) => b.weeks.flatMap((w) => w.sessions)).sort((a, b) => a.date.localeCompare(b.date))[0]
    await page.clock.install({ time: new Date(`${first.date}T09:00:00+01:00`) })
    await page.clock.resume()
    await page.reload()
    await tab(page, 'Today').click()
    await startWorkout(page)
    const live = page.getByTestId('live-workout')
    const name = (await live.getByRole('heading', { level: 1 }).textContent())!
    await live.getByRole('button', { name: 'Done', exact: true }).click()
    await page.getByRole('button', { name: 'Finish' }).click()
    await page.getByTestId('live-summary').getByRole('button', { name: 'Save workout' }).click()
    await expect(page.getByText(new RegExp(`^Workout logged\\. Next ${name}: [\\d.,]+ kg\\.$`))).toBeVisible()
  } finally {
    await gymMoment(request, null)
  }
})
