/** Sick and busy stretches (switch life_stretches): "I'm sick" puts a get-well card in place
 *  of the workout until "I'm feeling better", which eases the next workout with Undo; "Busy
 *  for a few weeks" keeps a couple of short workouts a week until "Back to full training". */
import type { APIRequestContext, Page } from '@playwright/test'
import { API_URL } from './env'
import { expect, onboard, pickLanguage, tab, test } from './fixtures'

async function life(request: APIRequestContext, mode: 'on' | 'off' | null) {
  const r = await request.put(`${API_URL}/debug/features/life_stretches`, { data: { mode } })
  expect(r.ok()).toBeTruthy()
}

const frTab = (page: Page, name: string) => page.getByRole('navigation', { name: 'Main' }).getByRole('button', { name, exact: true })

const shot = (name: string) => process.env.LIFE_SHOTS ? { path: `${process.env.LIFE_SHOTS}/${name}.png`, animations: 'disabled' as const } : {}

test('sick: the get-well card until better, then the next workout eases back in', async ({ page, request }) => {
  await life(request, 'on')
  try {
    await onboard(page)
    await tab(page, 'Plan').click()
    await page.getByRole('button', { name: 'Plan actions' }).click()
    await page.screenshot(shot('1-plan-menu'))
    await page.getByRole('button', { name: "I'm sick" }).click()
    await expect(page.getByTestId('sick-card')).toBeVisible()
    await tab(page, 'Today').click()
    const card = page.getByTestId('sick-card')
    await expect(card.getByRole('heading', { name: 'Get well soon' })).toBeVisible()
    await expect(card).toContainText('Off sick today')
    await expect(page.getByRole('button', { name: /Start workout/ })).toHaveCount(0)
    await page.screenshot(shot('2-today-sick'))
    await card.getByRole('button', { name: "I'm feeling better" }).click()
    await expect(page.getByText(/Welcome back!/)).toBeVisible()
    await page.screenshot(shot('3-better'))
    await expect(page.getByTestId('sick-card')).toHaveCount(0)
    await expect(page.getByTestId('after-sick')).toContainText('First workout back after being sick')
    await expect(page.getByRole('button', { name: 'Undo' })).toBeVisible()
  } finally {
    await life(request, null)
  }
})

test('busy weeks: keep what you built until back to full training', async ({ page, request }) => {
  await life(request, 'on')
  try {
    await onboard(page)
    await tab(page, 'Plan').click()
    await page.getByRole('button', { name: 'Plan actions' }).click()
    await page.getByRole('button', { name: 'Busy for a few weeks' }).click()
    const sheet = page.getByRole('dialog', { name: 'Busy for a few weeks?' })
    await expect(sheet).toBeVisible()
    await expect(sheet).toContainText('One short workout a week')
    await page.screenshot(shot('4-keep-sheet'))
    await sheet.getByRole('button', { name: 'Train less for now' }).click()
    await expect(page.getByText(/a week from now on/)).toBeVisible()
    const card = page.getByTestId('keep-card')
    await expect(card).toContainText('Training less for now')
    await page.screenshot(shot('5-plan-keeping'))
    await tab(page, 'Today').click()
    await expect(page.getByTestId('keep-card')).toBeVisible()
    await page.screenshot(shot('6-today-keeping'))
    await page.getByTestId('keep-card').getByRole('button', { name: 'Back to full training' }).click()
    await expect(page.getByText(/your workouts are back as they were/)).toBeVisible()
    await expect(page.getByTestId('keep-card')).toHaveCount(0)
    await page.screenshot(shot('7-back-to-full'))
  } finally {
    await life(request, null)
  }
})

test('off: no sick or busy actions', async ({ page, request }) => {
  await life(request, 'off')
  try {
    await onboard(page)
    await tab(page, 'Plan').click()
    await page.getByRole('button', { name: 'Plan actions' }).click()
    await expect(page.getByRole('button', { name: 'Away or busy' })).toBeVisible()
    await expect(page.getByRole('button', { name: "I'm sick" })).toHaveCount(0)
    await expect(page.getByRole('button', { name: 'Busy for a few weeks' })).toHaveCount(0)
  } finally {
    await life(request, null)
  }
})

test('in French: the get-well card and the busy weeks sheet', async ({ page, request }) => {
  await life(request, 'on')
  try {
    await onboard(page)
    await pickLanguage(page, 'Français')
    await frTab(page, 'Entraînement').click()
    await page.getByRole('button', { name: 'Actions sur l’entraînement' }).click()
    await page.getByRole('button', { name: 'Quelques semaines chargées' }).click()
    const sheet = page.getByRole('dialog', { name: 'Quelques semaines chargées\u00a0?' })
    await expect(sheet).toBeVisible()
    await page.screenshot(shot('fr-1-keep-sheet'))
    await sheet.getByRole('button', { name: 'Passer en mode allégé' }).click()
    await expect(page.getByTestId('keep-card')).toContainText('Mode allégé')
    await page.screenshot(shot('fr-2-plan-keeping'))
    await page.getByRole('button', { name: 'Actions sur l’entraînement' }).click()
    await page.getByRole('button', { name: 'Je suis malade' }).click()
    await frTab(page, 'Aujourd’hui').click()
    await expect(page.getByTestId('sick-card')).toContainText('Malade aujourd’hui')
    await page.screenshot(shot('fr-3-today-sick'))
  } finally {
    await life(request, null)
  }
})
