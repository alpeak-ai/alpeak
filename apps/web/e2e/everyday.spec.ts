/** Progress in everyday life (switch everyday): after the first workout Today asks what
 *  they'd like to feel; Progress opens with it; near the end of the plan it asks again. */
import type { APIRequestContext, Page } from '@playwright/test'
import { API_URL } from './env'
import { expect, onboard, tab, test } from './fixtures'

async function everyday(request: APIRequestContext, mode: 'on' | null) {
  const r = await request.put(`${API_URL}/debug/features/everyday`, { data: { mode } })
  expect(r.ok()).toBeTruthy()
}

/** The plan started a week ago and its first workout is done. */
async function aWeekIn(page: Page, request: APIRequestContext) {
  const [plan] = await (await request.get(`${API_URL}/plans`)).json()
  const slid = await request.post(`${API_URL}/plans/${plan.id}/slide`, { data: { from_week: 1, days: -7 } })
  expect(slid.ok()).toBeTruthy()
  const days = (await slid.json()).blocks[0].weeks.filter((w: { index: number }) => w.index >= 1)
    .flatMap((w: { sessions: { id: string; date: string }[] }) => w.sessions)
    .sort((a: { date: string }, b: { date: string }) => a.date.localeCompare(b.date))
  const r = await request.post(`${API_URL}/plans/${plan.id}/sessions/${days[0].id}/status`, { data: { status: 'done' } })
  expect(r.ok()).toBeTruthy()
  await page.reload()
}

const shot = (name: string) => process.env.EVERYDAY_SHOTS ? { path: `${process.env.EVERYDAY_SHOTS}/${name}.png`, animations: 'disabled' as const } : {}

test('pick what to feel after the first workout, see it change near the end of the plan', async ({ page, request }) => {
  await everyday(request, 'on')
  try {
    await onboard(page)
    await expect(page.getByTestId('everyday-ask')).toHaveCount(0)
    await aWeekIn(page, request)
    const ask = page.getByTestId('everyday-ask')
    await ask.evaluate((el) => el.scrollIntoView({ block: 'center' }))
    await page.screenshot(shot('1-ask'))
    await ask.getByRole('button', { name: 'Choose' }).click()
    const sheet = page.getByRole('dialog', { name: 'What would you like to improve?' })
    const save = sheet.getByRole('button', { name: 'Save' })
    await sheet.getByRole('button', { name: 'Climbing stairs' }).click()
    await sheet.getByRole('button', { name: 'Sleep' }).click()
    await expect(sheet.getByRole('button', { name: 'My mood' })).toBeDisabled()
    await expect(save).toBeDisabled()
    await sheet.getByRole('radiogroup', { name: 'Climbing stairs' }).getByRole('radio', { name: 'Not great' }).click()
    await sheet.getByRole('radiogroup', { name: 'Sleep' }).getByRole('radio', { name: 'OK' }).click()
    await page.screenshot(shot('2-pick'))
    await save.click()
    await expect(sheet).toHaveCount(0)
    await expect(ask).toHaveCount(0)

    // Weeks later: the same two, asked again, and Progress shows both answers.
    const now = { ask: 'again', areas: [
      { area: 'stairs', ratings: [{ day: '2026-11-25', score: 2 }] },
      { area: 'sleep', ratings: [{ day: '2026-11-25', score: 3 }] },
    ] }
    await page.route('**/everyday', async (route) => {
      if (route.request().method() === 'PUT') {
        const { scores } = route.request().postDataJSON()
        now.ask = ''
        for (const a of now.areas) a.ratings.push({ day: '2026-12-23', score: scores[a.area] })
      }
      await route.fulfill({ json: now })
    })
    await page.reload()
    await expect(ask).toContainText('Climbing stairs, Sleep')
    await ask.evaluate((el) => el.scrollIntoView({ block: 'center' }))
    await page.screenshot(shot('3-again'))
    await ask.getByRole('button', { name: 'Answer' }).click()
    const again = page.getByRole('dialog', { name: 'How is it now?' })
    await again.getByRole('radiogroup', { name: 'Climbing stairs' }).getByRole('radio', { name: 'Good' }).click()
    await again.getByRole('radiogroup', { name: 'Sleep' }).getByRole('radio', { name: 'OK' }).click()
    await page.screenshot(shot('4-answer'))
    await again.getByRole('button', { name: 'Save' }).click()
    await tab(page, 'Today').click()
    await page.getByTestId('progress-card').click()
    const day = page.getByTestId('everyday-progress')
    const stairs = day.getByRole('listitem').filter({ hasText: 'Climbing stairs' })
    await expect(stairs).toContainText('Not great')
    await expect(stairs).toContainText('Good')
    await expect(stairs).toContainText('Better')
    await expect(day.getByRole('listitem').filter({ hasText: 'Sleep' })).not.toContainText('Better')
    await page.waitForTimeout(500)
    await page.screenshot(shot('5-progress'))
  } finally {
    await everyday(request, null)
  }
})
