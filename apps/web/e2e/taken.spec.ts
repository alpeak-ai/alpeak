/** "Taken?" in the live workout: the machine is busy. Do it later moves the exercise to the
 *  end (the next one comes up, the moved one comes back last); swap for now picks from the
 *  swap choices, fetched as the workout started, with a weight to start from. */
import type { APIRequestContext } from '@playwright/test'
import { API_URL } from './env'
import { expect, onboard, startWorkout, tab, test } from './fixtures'

type PlanShape = { blocks: { weeks: { sessions: { id: string; date: string }[] }[] }[] }

async function gymMoment(request: APIRequestContext, mode: 'on' | null) {
  const r = await request.put(`${API_URL}/admin/features/gym_moment`, { data: { mode } })
  expect(r.ok()).toBeTruthy()
}

test('taken: do it later, then swap it for now', async ({ page, request }) => {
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
    const heading = live.getByRole('heading', { level: 1 })
    const planned = (await heading.textContent())!

    // Do it later: another exercise comes up; the overview lists the moved one last.
    await live.getByTestId('live-taken').click()
    await page.getByRole('dialog', { name: 'Taken?' }).getByTestId('taken-later').click()
    await expect(heading).not.toHaveText(planned)
    const next = (await heading.textContent())!

    // Swap for now: the first choice, with its weight filled in when it takes one.
    await live.getByTestId('live-taken').click()
    const sheet = page.getByRole('dialog', { name: 'Taken?' })
    const option = sheet.getByTestId('taken-options').getByRole('button').first()
    const label = (await option.textContent())!
    const picked = label.split(' · ')[0]
    await option.click()
    await expect(heading).toHaveText(picked)
    await expect(live.getByText(`Instead of ${next}`)).toBeVisible()
    if (label.includes(' · ')) {
      const kg = label.split(' · ')[1].replace(/\s*kg$/, '')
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
