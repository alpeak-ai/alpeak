/** First open to a built plan, keyless: every answer is on one setup card (no model call). */
import { expect, fillSetupCard, onboard, skipWelcome, tab, test, type Page } from './fixtures'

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
  // Every question on one card, not one message at a time.
  await expect(page.getByTestId('setup-card')).toBeVisible()
  await expect(page.getByTestId('onboarding-chips')).toHaveCount(0)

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

function question(page: Page, step: string) {
  return page.getByTestId('setup-card').locator(`fieldset[data-step="${step}"]`).getByRole('group')
}

test('the setup card takes several kinds of kit, their weight and "Prefer not to say"', async ({ page }) => {
  // First outside tester (2026-11-29): "Home with resistance bands" was all they could
  // pick, their 3 kg dumbbells were lost, and "Prefer not to say" read as "Not said".
  await page.goto('/coach')
  await skipWelcome(page)
  const card = page.getByTestId('setup-card')
  await question(page, 'goal').getByRole('button', { name: 'Lose fat' }).click()
  await question(page, 'sex').getByRole('button', { name: 'Prefer not to say' }).click()
  await question(page, 'kit').getByRole('button', { name: 'Resistance bands' }).click()
  await question(page, 'kit').getByRole('button', { name: 'Dumbbells' }).click()
  await expect(question(page, 'kit').getByRole('button', { name: 'Dumbbells' })).toHaveAttribute('aria-pressed', 'true')
  await expect(question(page, 'kit').getByRole('button', { name: 'Resistance bands' })).toHaveAttribute('aria-pressed', 'true')
  await card.getByLabel('Heaviest dumbbell in kg').fill('3')
  await fillSetupCard(page)
  await card.getByRole('button', { name: 'Done' }).click()

  const recap = page.getByTestId('recap-card')
  await expect(recap).toBeVisible()
  await expect(page.getByRole('button', { name: 'Change Equipment' })).toContainText('Bands and dumbbells up to 3 kg')
  await expect(page.getByRole('button', { name: 'Change Sex' })).toContainText('Prefer not to say')
  // One message for the answers, no question-by-question exchange.
  await expect(page.getByRole('log').locator('.msg.user')).toHaveText(['Here are my answers'])
})

test('days must add up, and "Something else" asks for a few words', async ({ page }) => {
  await page.goto('/coach')
  await skipWelcome(page)
  const card = page.getByTestId('setup-card')
  await fillSetupCard(page)
  const done = card.getByRole('button', { name: 'Done' })
  await expect(done).toBeEnabled()
  // Three days a week with two days picked: not yet.
  await question(page, 'days_per_week').getByRole('button', { name: '3', exact: true }).click()
  await question(page, 'training_days').getByRole('button', { name: 'Mon' }).click()
  await question(page, 'training_days').getByRole('button', { name: 'Wed' }).click()
  await expect(card.getByText('Pick 3 days, or Any days.')).toBeVisible()
  await expect(done).toBeDisabled()
  await question(page, 'training_days').getByRole('button', { name: 'Fri' }).click()
  await expect(done).toBeEnabled()
  // A goal in their own words needs the box.
  await question(page, 'goal').getByRole('button', { name: 'Something else' }).click()
  await expect(done).toBeDisabled()
  await expect(card.getByLabel('Anything else I should know?')).toHaveAttribute('placeholder', 'Tell me in your own words')
})

test('the recap reopens the card with every answer kept, and the old recap stays a card', async ({ page }) => {
  await page.goto('/coach')
  await skipWelcome(page)
  await question(page, 'goal').getByRole('button', { name: 'Lose fat' }).click()
  await fillSetupCard(page)
  await page.getByTestId('setup-card').getByRole('button', { name: 'Done' }).click()
  await expect(page.getByTestId('recap-card')).toBeVisible()
  const days = await page.getByRole('button', { name: 'Change Days' }).textContent()

  await page.getByRole('button', { name: 'Change Goal' }).click()
  const card = page.getByTestId('setup-card')
  await expect(card).toBeVisible()
  await expect(question(page, 'goal').getByRole('button', { name: 'Lose fat' })).toHaveAttribute('aria-pressed', 'true')
  await question(page, 'goal').getByRole('button', { name: 'Get stronger' }).click()
  await card.getByRole('button', { name: 'Done' }).click()

  await expect(page.getByTestId('recap-card')).toBeVisible()
  await expect(page.getByRole('button', { name: 'Change Goal' })).toContainText('Get stronger')
  await expect(page.getByRole('button', { name: 'Change Days' })).toHaveText(days!)
  // The earlier summary is drawn as a card too, not as a raw list.
  await expect(page.getByTestId('past-recap')).toHaveCount(1)
  await expect(page.getByTestId('past-recap')).toContainText('Lose fat')
  await expect(page.getByRole('log')).not.toContainText('- Goal:')
})

test('height and weight on the card answer that question', async ({ page }) => {
  await page.goto('/coach')
  await skipWelcome(page)
  const card = page.getByTestId('setup-card')
  await question(page, 'body').getByRole('button', { name: 'Add them' }).click()
  const done = card.getByRole('button', { name: 'Done' })
  await card.getByLabel('Height in cm').fill('90')
  await expect(card.getByRole('alert')).toContainText('looks off')
  await card.getByLabel('Height in cm').fill('172')
  await card.getByLabel('Weight in kg').fill('81.5')
  await fillSetupCard(page)
  await done.click()
  await expect(page.getByRole('button', { name: /^Change Height and weight/ })).toContainText('172 cm, 81.5 kg')
})

test('words in the box are sent to the coach, and with the coach offline it says so', async ({ page }) => {
  await page.goto('/coach')
  await skipWelcome(page)
  const card = page.getByTestId('setup-card')
  await fillSetupCard(page)
  await card.getByLabel('Anything else I should know?').fill('I also run twice a week')
  await card.getByRole('button', { name: 'Done' }).click()
  await expect(page.getByTestId('recap-card')).toBeVisible()
  const log = page.getByRole('log')
  await expect(log.getByText('I also run twice a week', { exact: true })).toBeVisible()
  await expect(log.getByText('The coach is offline right now.')).toBeVisible()
})

test('after a reload the thread keeps its order and the next answer still lands', async ({ page }) => {
  // First-user feedback (2026-11-29): after a reload the app sent back the conversation id
  // history carried, which a member's account can't use, and messages could show out of order.
  await page.goto('/coach')
  await skipWelcome(page)
  await fillSetupCard(page)
  await page.getByTestId('setup-card').getByRole('button', { name: 'Done' }).click()
  await expect(page.getByTestId('recap-card')).toBeVisible()

  await page.reload()
  const mine = page.getByRole('log').locator('.msg.user')
  await expect(mine).toHaveText(['Here are my answers'])
  await expect(page.getByTestId('recap-card')).toBeVisible()

  const sent = page.waitForRequest((r) => r.url().endsWith('/chat') && r.method() === 'POST')
  const answered = page.waitForResponse((r) => r.url().endsWith('/chat') && r.request().method() === 'POST')
  await page.getByRole('button', { name: 'Change Goal' }).click()
  // Never a stored key (`<account>:main`): no id at all, or the public one.
  expect([null, 'main']).toContain((await sent).postDataJSON().conversation_id)
  expect((await answered).status()).toBe(200)
  await expect(mine).toHaveText(['Here are my answers', 'Change goal'])
})
