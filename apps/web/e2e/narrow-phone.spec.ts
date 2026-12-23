/** A narrow phone (360 px): words never spill out of their buttons, and a long workout name
 *  on the live screen is shortened at its end, never cut off at its start. Both were seen
 *  while recording the store video (French "Tout le corps" lost its first letter; "No
 *  equipment" spilled out of its button). */
import { expect, onboard, pickLanguage, test, workoutToday } from './fixtures'

test.use({ viewport: { width: 360, height: 740 } })

test('the Away sheet\'s equipment buttons hold their words', async ({ page }) => {
  await onboard(page)
  await page.getByRole('navigation', { name: 'Main' }).getByRole('button', { name: 'Plan', exact: true }).click()
  await page.getByRole('button', { name: 'Plan actions' }).click()
  await page.getByRole('button', { name: 'Away or busy' }).click()
  const group = page.getByRole('dialog').getByRole('group', { name: 'What will you have there?' })
  await expect(group.getByRole('button', { name: 'No equipment' })).toBeVisible()
  const spills = await group.getByRole('button').evaluateAll((els) =>
    els.filter((el) => el.scrollWidth > el.clientWidth + 1 || el.scrollHeight > el.clientHeight + 1).map((el) => el.textContent))
  expect(spills).toEqual([])
})

test('the workout name on the live screen shows whole, and a long one keeps its start', async ({ page }) => {
  await onboard(page)
  await workoutToday(page)
  await pickLanguage(page, 'Français')
  await page.getByRole('navigation', { name: 'Main' }).getByRole('button', { name: 'Aujourd’hui', exact: true }).click()
  await page.getByRole('button', { name: 'Commencer', exact: true }).click()
  const warm = page.getByTestId('live-warm-up')
  const lighter = page.getByTestId('live-lighter')
  await expect(warm.or(page.getByTestId('live-workout')).or(lighter)).toBeVisible()
  if (await warm.isVisible()) await warm.getByRole('button', { name: 'Passer l’échauffement' }).click()
  if (await lighter.isVisible()) await lighter.getByRole('button', { name: 'Passer les séries légères' }).click()
  const title = page.getByTestId('live-overview-open')
  await expect(title).toBeVisible()
  const { left, box, cut, lines, clockShows } = await title.evaluate((el) => {
    const name = el.querySelector('.live-title-name') as HTMLElement
    const clock = (el.querySelector('.live-clock') as HTMLElement).getBoundingClientRect()
    const outer = el.getBoundingClientRect()
    return {
      left: name.getBoundingClientRect().left, box: outer.left,
      cut: name.scrollWidth > name.clientWidth + 1 || name.scrollHeight > name.clientHeight + 1,
      lines: Math.round(name.clientHeight / parseFloat(getComputedStyle(name).lineHeight)),
      clockShows: clock.height > 0 && clock.bottom <= outer.bottom + 0.5,
    }
  })
  expect(left).toBeGreaterThanOrEqual(box - 0.5)
  // "Tout le corps" fits whole, on one small line, with the clock under it, on a 360 px phone.
  expect(cut).toBe(false)
  expect(lines).toBe(1)
  expect(clockShows).toBe(true)
  // Ending the workout and finishing a set never read alike ("Terminer" / "Terminé").
  const live = page.getByTestId('live-workout')
  await expect(live.getByRole('button', { name: 'Terminer', exact: true })).toBeVisible()
  await expect(live.getByRole('button', { name: 'Série faite', exact: true })).toBeVisible()
  await expect(live.getByRole('button', { name: 'Terminé', exact: true })).toHaveCount(0)
  // The weight and reps show whole between their buttons.
  const clipped = await live.locator('.live-stepper input').evaluateAll((els) =>
    els.filter((el) => (el as HTMLInputElement).scrollWidth > (el as HTMLInputElement).clientWidth + 1).map((el) => (el as HTMLInputElement).value))
  expect(clipped).toEqual([])
})

test('every tab shows its name, whole, on a narrow phone', async ({ page }) => {
  await onboard(page)
  const nav = page.getByRole('navigation', { name: 'Main' })
  const check = async (names: string[]) => {
    for (const name of names) await expect(nav.getByRole('button', { name, exact: true }).locator('.tab-label')).toBeVisible()
    const cut = await nav.locator('.tab-label').evaluateAll((els) =>
      els.filter((el) => el.scrollWidth > (el.parentElement as HTMLElement).clientWidth + 1).map((el) => el.textContent))
    expect(cut).toEqual([])
  }
  await check(['Today', 'Plan', 'Coach', 'Profile', 'Settings'])
  await pickLanguage(page, 'Français')
  await check(['Aujourd’hui', 'Entraînement', 'Coach', 'Profil', 'Réglages'])
})
