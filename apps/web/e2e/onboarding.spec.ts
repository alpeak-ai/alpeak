/** First open to a built plan, keyless: every answer is a tap, no model call. */
import { expect, onboard, skipWelcome, tab, test } from './fixtures'

test('a new athlete is welcomed and taps through to a plan', async ({ page }) => {
  await page.goto('/')
  // The welcome comes first, whatever tab the link pointed to, with its title. With
  // something to connect: "Connect …" and "Skip for now"; with nothing: one "Get started"
  // and nothing to skip.
  await expect(page.getByTestId('welcome')).toBeVisible()
  await expect(page.getByRole('heading', { name: 'Training that fits you' })).toBeVisible()
  const start = page.getByRole('button', { name: 'Get started' })
  const skip = page.getByRole('button', { name: 'Skip for now' })
  await expect(start.or(skip).first()).toBeVisible()
  if (await start.isVisible()) await expect(skip).toHaveCount(0)
  else await expect(page.getByRole('button', { name: /^Connect / })).toBeVisible()
  await skipWelcome(page)
  await expect(page).toHaveURL(/\/coach$/)
  await expect(page.getByTestId('onboarding-chips')).toBeVisible()
  // Typing needs the model; the offline notice says to tap instead.
  await expect(page.getByText('Tap an answer instead')).toBeVisible()

  await onboard(page)
  // The plan-ready message keeps a way back to the first workout.
  await tab(page, 'Coach').click()
  await page.getByRole('button', { name: 'See my first workout' }).click()
  await expect(page.getByText(/^Your first workout: /)).toBeVisible()

  // The plan is real: Today shows the next workout and Plan lists its weeks.
  await tab(page, 'Today').click()
  await expect(page).toHaveURL(/\/$/)
  await expect(page.getByText(/^(Your first workout: |Next · )/)).toBeVisible()
  await tab(page, 'Plan').click()
  await expect(page.getByText(/workouts$/).first()).toBeVisible()
  await expect(page.getByRole('button', { name: /Lighter week/ })).toBeVisible()
})

test('a tap answer shows in the thread and the next question follows', async ({ page }) => {
  await page.goto('/coach')
  await skipWelcome(page)
  const chips = page.getByTestId('onboarding-chips')
  const first = await chips.getAttribute('aria-label')
  const answer = (await chips.getByRole('button').first().textContent())!.trim()
  await chips.getByRole('button').first().click()
  const thread = page.getByRole('log')
  await expect(thread.getByText(answer, { exact: true })).toBeVisible()
  await expect(page.getByTestId('onboarding-chips')).not.toHaveAttribute('aria-label', first!)
})

test('the recap card reopens a question and keeps the other answers', async ({ page }) => {
  await page.goto('/coach')
  await skipWelcome(page)
  // Answer everything except the final build.
  const build = page.getByRole('button', { name: 'Build my plan' })
  const chips = page.getByTestId('onboarding-chips')
  while (!(await build.isVisible())) {
    await expect(build.or(chips).first()).toBeVisible()
    if (await build.isVisible()) break
    const q = await chips.getAttribute('aria-label')
    const toggles = chips.getByRole('group').getByRole('button')
    if (await toggles.count()) await chips.getByRole('button').last().click()
    else await chips.locator('button:not([data-keyboard])').first().click()
    await expect(page.getByTestId('onboarding-chips').and(page.getByLabel(q!, { exact: true }))).toHaveCount(0)
  }
  const recapItems = page.getByRole('button', { name: /^Change / })
  const count = await recapItems.count()
  expect(count).toBeGreaterThan(3)

  // Change the goal: the goal question comes back; answering it returns to the recap.
  await page.getByRole('button', { name: 'Change Goal' }).last().click()
  await expect(page.getByTestId('onboarding-chips')).toBeVisible()
  await page.getByTestId('onboarding-chips').getByRole('button', { name: 'Get stronger' }).click()
  await expect(build.last()).toBeVisible()
  await expect(page.getByRole('button', { name: 'Change Goal' }).last()).toContainText('Get stronger')
})
