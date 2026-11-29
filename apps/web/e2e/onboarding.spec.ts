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
    else await chips.locator('button:not([data-keyboard]):not([data-opens])').first().click()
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

/** Answer each question with its first plain tap until `step`'s question is showing. */
async function tapUntil(page: import('@playwright/test').Page, label: RegExp) {
  const chips = page.getByTestId('onboarding-chips')
  for (let i = 0; i < 10; i++) {
    await expect(chips).toBeVisible()
    if (label.test((await chips.getAttribute('aria-label')) ?? '')) return
    const q = await chips.getAttribute('aria-label')
    await chips.locator('button:not([data-keyboard]):not([data-opens])').first().click()
    await expect(page.getByTestId('onboarding-chips').and(page.getByLabel(q!, { exact: true }))).toHaveCount(0)
  }
  throw new Error(`never reached ${label}`)
}

test('"Add them" opens height and weight fields that answer the question', async ({ page }) => {
  await page.goto('/coach')
  await skipWelcome(page)
  await tapUntil(page, /height and weight/)
  const chips = page.getByTestId('onboarding-chips')
  await chips.getByRole('button', { name: 'Add them' }).click()
  // The tap opens fields with units (it used to do nothing visible).
  const fields = page.getByTestId('body-fields')
  await expect(fields).toBeVisible()
  await expect(chips).toHaveCount(0)
  // The question stays in view above the (taller) fields.
  await expect(page.getByRole('log').getByText(/height and weight help/).last()).toBeInViewport()
  // Back returns to the chips; Add them reopens the fields.
  await fields.getByRole('button', { name: 'Back' }).click()
  await chips.getByRole('button', { name: 'Add them' }).click()
  await fields.getByRole('button', { name: 'cm, kg' }).click()
  const save = fields.getByRole('button', { name: 'Save' })
  await expect(save).toBeDisabled()
  await fields.getByLabel('Height in cm').fill('90')
  await expect(fields.getByRole('alert')).toContainText('height looks off')
  await expect(save).toBeDisabled()
  await fields.getByLabel('Height in cm').fill('172')
  await fields.getByLabel('Weight in kg').fill('81.5')
  await save.click()
  // The answer shows in the thread and the next question follows.
  await expect(page.getByRole('log').getByText('172 cm, 81.5 kg', { exact: true })).toBeVisible()
  await expect(fields).toHaveCount(0)
  await expect(page.getByTestId('onboarding-chips')).not.toHaveAttribute('aria-label', /height and weight/)

  // Imperial works the same way, from the recap card's "Height and weight" line.
  await onboardToRecap(page)
  await expect(page.getByRole('button', { name: /^Change Height and weight/ }).last()).toContainText('172 cm, 81.5 kg')
  await page.getByRole('button', { name: /^Change Height and weight/ }).last().click()
  await page.getByTestId('onboarding-chips').getByRole('button', { name: 'Add them' }).click()
  await fields.getByRole('button', { name: 'ft, lb' }).click()
  await fields.getByLabel('Height, feet').fill('5')
  await fields.getByLabel('Height, inches').fill('10')
  await fields.getByLabel('Weight in lb').fill('180')
  await fields.getByRole('button', { name: 'Save' }).click()
  await expect(page.getByRole('log').getByText('5 ft 10 in, 180 lb', { exact: true })).toBeVisible()
  await expect(page.getByRole('button', { name: /^Change Height and weight/ }).last()).toContainText('178 cm, 81.6 kg')
})

test('"Something else" lights up and says what to type', async ({ page }) => {
  await page.goto('/coach')
  await skipWelcome(page)
  const chips = page.getByTestId('onboarding-chips')
  const other = chips.getByRole('button', { name: 'Something else' })
  await other.click()
  await expect(other).toHaveAttribute('aria-pressed', 'true')
  const box = page.getByRole('textbox', { name: 'Message' })
  await expect(box).toBeFocused()
  await expect(box).toHaveAttribute('placeholder', 'Tell me what you want from training')
})

async function onboardToRecap(page: import('@playwright/test').Page) {
  const build = page.getByRole('button', { name: 'Build my plan' })
  const chips = page.getByTestId('onboarding-chips')
  for (let i = 0; i < 15 && !(await build.isVisible()); i++) {
    await expect(build.or(chips).first()).toBeVisible()
    if (await build.isVisible()) break
    const q = await chips.getAttribute('aria-label')
    const toggles = chips.getByRole('group').getByRole('button')
    if (await toggles.count()) await chips.getByRole('button').last().click()
    else await chips.locator('button:not([data-keyboard]):not([data-opens])').first().click()
    await expect(page.getByTestId('onboarding-chips').and(page.getByLabel(q!, { exact: true }))).toHaveCount(0)
  }
  await expect(build.last()).toBeVisible()
}

test('after a reload the thread keeps its order and the next answer still lands', async ({ page }) => {
  // First-user feedback (2026-11-29): after a reload the app sent back the conversation id
  // history carried, which a member's account can't use, and messages could show out of order.
  await page.goto('/coach')
  await skipWelcome(page)
  const chips = page.getByTestId('onboarding-chips')
  const answers: string[] = []
  const tapFirst = async () => {
    const q = await chips.getAttribute('aria-label')
    const button = chips.locator('button:not([data-keyboard]):not([data-opens])').first()
    answers.push((await button.textContent())!.trim())
    await button.click()
    await expect(page.getByTestId('onboarding-chips').and(page.getByLabel(q ?? '', { exact: true }))).toHaveCount(0)
  }
  await tapFirst()
  await tapFirst()

  await page.reload()
  const mine = page.getByRole('log').locator('.msg.user')
  await expect(mine).toHaveText(answers)

  const sent = page.waitForRequest((r) => r.url().endsWith('/chat') && r.method() === 'POST')
  const answered = page.waitForResponse((r) => r.url().endsWith('/chat') && r.request().method() === 'POST')
  await tapFirst()
  // Never a stored key (`<account>:main`): no id at all, or the public one.
  expect([null, 'main']).toContain((await sent).postDataJSON().conversation_id)
  expect((await answered).status()).toBe(200)
  await expect(mine).toHaveText(answers)
})
