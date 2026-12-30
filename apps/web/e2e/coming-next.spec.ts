/** In the last week of a plan, Today and Plan show what comes after it. */
import type { Page } from '@playwright/test'
import { API_URL, appDay } from './env'
import { expect, onboard, pickLanguage, tab, test } from './fixtures'

type Ex = { id: string; sets: number; rep_low: number | null; guess_kg: number | null; start_kg: number | null }
type Day = { id: string; date: string; prescriptions: Ex[] }
type PlanShape = { id: string; blocks: { weeks: { index: number; sessions: Day[] }[] }[] }

const shot = (page: Page, name: string) =>
  process.env.SHOTS ? page.screenshot({ path: `${process.env.SHOTS}/${name}.png` }) : undefined

/** Someone who trained every week so far, and starts the last one now. */
async function inTheLastWeek(page: Page) {
  const api = page.request
  for (const id of ['next_plan_preview', 'new_look']) await api.put(`${API_URL}/debug/features/${id}`, { data: { mode: 'on' } })
  await onboard(page)
  const latest = async () => ((await (await api.get(`${API_URL}/plans`)).json()) as PlanShape[]).pop()!
  let plan = await latest()
  // The plan's last workout is today: its last week, whatever the day of the week.
  const end = plan.blocks[0].weeks.flatMap((w) => w.sessions).map((s) => s.date).sort().pop()!
  const days = Math.round((Date.parse(appDay(0)) - Date.parse(end)) / 86_400_000)
  const back = await api.post(`${API_URL}/plans/${plan.id}/slide`, { data: { from_week: 1, days } })
  expect(back.ok()).toBeTruthy()
  plan = await latest()
  for (const w of plan.blocks[0].weeks.filter((x) => x.index > 0)) {
    for (const s of w.sessions.filter((x) => x.date < appDay(0))) {
      // A little stronger every week.
      const entries = s.prescriptions.filter((p) => p.rep_low).map((p) => ({
        prescription_id: p.id, sets: p.sets, reps: p.rep_low!, weight_kg: (p.start_kg ?? p.guess_kg ?? 20) + 5 * w.index,
      }))
      const r = await api.post(`${API_URL}/plans/${plan.id}/sessions/${s.id}/log`, { data: { entries } })
      expect(r.ok()).toBeTruthy()
    }
  }
}

test('the last week shows what the next plan holds, on Today and on Plan', async ({ page }) => {
  await inTheLastWeek(page)
  await page.goto('/')
  const card = page.getByTestId('coming-next')
  await expect(card).toContainText('Your next plan')
  await expect(card).toContainText(/Starts \w+day/)
  await expect(card).toContainText(/\d+ weeks · \d+ workouts? a week/)
  await shot(page, 'today')
  await card.scrollIntoViewIfNeeded()
  await shot(page, 'today-card')
  await card.click()
  const sheet = page.getByTestId('coming-sheet')
  await expect(sheet).toContainText('It can still change a little with this week')
  await expect(sheet).toContainText('Main exercises you keep')
  await page.waitForTimeout(process.env.SHOTS ? 2500 : 0)
  await shot(page, 'sheet')
  await page.getByRole('button', { name: 'Ask the coach to change it' }).click()
  await expect(tab(page, 'Coach')).toHaveAttribute('aria-current', 'page')
  await expect(page.getByRole('textbox').last()).toHaveValue("In my next plan, I'd like ")
  await shot(page, 'coach')
  await tab(page, 'Plan').click()
  await expect(card).toBeVisible()
  await card.scrollIntoViewIfNeeded()
  await shot(page, 'plan')

  await pickLanguage(page, 'Français')
  await page.getByRole('navigation').getByRole('button', { name: 'Aujourd’hui', exact: true }).click()
  await expect(card).toContainText('Ton prochain cycle')
  await shot(page, 'fr-today')
  await card.click()
  await expect(sheet).toContainText('Les exercices principaux que tu gardes')
  await page.waitForTimeout(process.env.SHOTS ? 2500 : 0)
  await shot(page, 'fr-sheet')
})

test('nothing about the next plan before the last week', async ({ page }) => {
  await page.request.put(`${API_URL}/debug/features/next_plan_preview`, { data: { mode: 'on' } })
  await onboard(page)
  await tab(page, 'Plan').click()
  await expect(page.locator('.week-card').first()).toBeVisible()
  await expect(page.getByTestId('coming-next')).toHaveCount(0)
})
