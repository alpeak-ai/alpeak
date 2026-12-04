/** First open to a built plan, keyless: setup is a flow of short screens (no model call). */
import { API_URL } from './env'
import { expect, fillSetupFlow, onboard, skipWelcome, tab, talkFirst, test, type Page } from './fixtures'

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
  // Setup is its own flow of screens, not one message at a time.
  await expect(page.getByTestId('setup-flow')).toBeVisible()
  await expect(page.getByTestId('onboarding-chips')).toHaveCount(0)

  await onboard(page)
  // Build lands on Today with the first workout; with "Any days work" it is today, unless
  // tomorrow is Monday (two whole-body days in a row), as on a Sunday.
  const sunday = new Date().toLocaleDateString('en-US', { weekday: 'long', timeZone: 'Europe/Paris' }) === 'Sunday'
  await expect(page.getByText(sunday ? /^Your first workout: / : /^Your first workout: today$/i)).toBeVisible()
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

async function open(page: Page) {
  await page.goto('/coach')
  await skipWelcome(page)
  const flow = page.getByTestId('setup-flow')
  await expect(flow).toBeVisible()
  return flow
}

test('one screen at a time: a single question moves on by itself, Back keeps the answer', async ({ page }) => {
  const flow = await open(page)
  await expect(flow).toHaveAttribute('data-screen', 'goal')
  await expect(flow.getByRole('progressbar')).toHaveAttribute('aria-valuenow', '1')
  // The first screen has no tabs under it, and no coach line yet (nothing answered).
  await expect(page.getByRole('navigation', { name: 'Main' })).toHaveCount(0)
  await expect(flow.getByTestId('setup-coach-line')).toHaveCount(0)
  await flow.getByRole('radio', { name: 'Lose fat' }).click()
  await expect(flow).toHaveAttribute('data-screen', 'experience')
  await expect(flow.getByRole('progressbar')).toHaveAttribute('aria-valuenow', '2')
  // The coach answers the goal in a line, plain words, nothing about eating.
  const said = flow.getByTestId('setup-coach-line')
  await expect(said).toContainText('lifting keeps your muscle')
  await expect(said).not.toContainText(/eat|diet|calorie|food/i)
  await flow.getByRole('button', { name: 'Back' }).click()
  await expect(flow).toHaveAttribute('data-screen', 'goal')
  await expect(flow.getByRole('radio', { name: 'Lose fat' })).toHaveAttribute('aria-checked', 'true')
  // "Get back in shape", not "… after a baby" (that is heard from their own words).
  await expect(flow.getByRole('radio', { name: 'Get back in shape' })).toBeVisible()
  await expect(flow.getByRole('radio', { name: /baby/ })).toHaveCount(0)
  // Nothing in the flow says how the app works inside.
  await expect(flow).not.toContainText(/trait|preset|kit\b|block/i)
})

test('equipment takes several kinds and the dumbbells\' weight; "Prefer not to say" is kept', async ({ page }) => {
  // First outside tester (2026-11-29): "Home with resistance bands" was all they could
  // pick, their 3 kg dumbbells were lost, and "Prefer not to say" read as "Not said".
  await open(page)
  await fillSetupFlow(page, {
    goal: async (f) => { await f.getByRole('radio', { name: 'Lose fat' }).click() },
    about: async (f) => { await f.getByRole('radio', { name: 'Prefer not to say' }).click() },
    equipment: async (f) => {
      await f.getByRole('button', { name: 'Resistance bands' }).click()
      await f.getByRole('button', { name: 'Dumbbells' }).click()
      await expect(f.getByRole('button', { name: 'Dumbbells' })).toHaveAttribute('aria-pressed', 'true')
      await expect(f.getByRole('button', { name: 'Resistance bands' })).toHaveAttribute('aria-pressed', 'true')
      // The stepper starts at 5 and goes down a kilo at a time.
      await f.getByRole('button', { name: 'Heavier' }).click()
      await expect(f.getByLabel('Heaviest dumbbell in kg')).toHaveValue('5')
      await f.getByRole('button', { name: 'Lighter' }).click()
      await f.getByRole('button', { name: 'Lighter' }).click()
      await expect(f.getByLabel('Heaviest dumbbell in kg')).toHaveValue('3')
    },
  })

  // The plan, full screen, then the answers on the card in the chat.
  await talkFirst(page)
  await expect(page.getByRole('button', { name: 'Change Equipment' })).toContainText('Bands and dumbbells up to 3 kg')
  await expect(page.getByRole('button', { name: 'Change Sex' })).toContainText('Prefer not to say')
  // One message for the answers, then the coach asks if there's anything else.
  await expect(page.getByRole('log').locator('.msg.user')).toHaveText(['Here are my answers'])
  await expect(page.getByRole('log')).toContainText('anything else')
  await expect(page.getByLabel('Message')).toHaveAttribute('placeholder', 'Add something or ask a question')
})

test('days must add up, and "Something else" asks for a few words', async ({ page }) => {
  const flow = await open(page)
  const next = flow.getByRole('button', { name: 'Continue' })
  // A tap moves on from goal and experience, so they have no Continue.
  await expect(next).toHaveCount(0)
  await flow.getByRole('radio', { name: 'Something else' }).click()
  await expect(next).toBeDisabled()
  await flow.getByLabel('What you want from training').fill('Climb a 6a by summer')
  await expect(next).toBeEnabled()
  await next.click()
  await expect(flow).toHaveAttribute('data-screen', 'experience')
  await expect(next).toHaveCount(0)
  await flow.getByRole('radio').first().click()
  await expect(flow).toHaveAttribute('data-screen', 'about')
  // Back, then the answer already chosen moves on again.
  await flow.getByRole('button', { name: 'Back' }).click()
  await expect(flow).toHaveAttribute('data-screen', 'experience')
  await expect(next).toHaveCount(0)
  await flow.locator('[aria-checked="true"]').click()
  await expect(flow).toHaveAttribute('data-screen', 'about')
  await flow.getByRole('radio', { name: 'Under 30' }).click()
  await expect(next).toBeDisabled() // who to plan for is still open
  await flow.getByRole('radio', { name: 'Female' }).click()
  await next.click()

  await expect(flow).toHaveAttribute('data-screen', 'week')
  await flow.getByRole('radio', { name: '3', exact: true }).click()
  await flow.getByRole('radio', { name: '45 min' }).click()
  await flow.getByRole('button', { name: 'Mon' }).click()
  await flow.getByRole('button', { name: 'Wed' }).click()
  await expect(flow.getByText('2 of 3 picked')).toBeVisible()
  await expect(flow.getByText('Pick 3 days, or Any days work.')).toBeVisible()
  await expect(next).toBeDisabled()
  await flow.getByRole('button', { name: 'Fri' }).click()
  await expect(next).toBeEnabled()
  // A fourth day: the first one picked makes room.
  await flow.getByRole('button', { name: 'Sat' }).click()
  await expect(flow.getByRole('button', { name: 'Mon' })).toHaveAttribute('aria-pressed', 'false')
  await expect(next).toBeEnabled()
})

test('the recap reopens the flow with every answer kept, and the old recap stays a card', async ({ page }) => {
  await open(page)
  await fillSetupFlow(page, { goal: async (f) => { await f.getByRole('radio', { name: 'Lose fat' }).click() } })
  // The reveal's "Change answers" opens the flow from the start, every answer kept.
  const reveal = page.getByTestId('setup-reveal')
  await reveal.getByRole('button', { name: 'Change answers' }).click()
  await expect(page.getByTestId('setup-flow')).toHaveAttribute('data-screen', 'goal')
  await expect(page.getByTestId('setup-flow').getByRole('radio', { name: 'Lose fat' })).toHaveAttribute('aria-checked', 'true')
  await page.getByTestId('setup-flow').getByRole('button', { name: 'Close' }).click()
  await talkFirst(page)
  const days = await page.getByRole('button', { name: 'Change Days' }).textContent()

  await page.getByRole('button', { name: 'Change Goal' }).click()
  const flow = page.getByTestId('setup-flow')
  await expect(flow).toHaveAttribute('data-screen', 'goal')
  await expect(flow.getByRole('radio', { name: 'Lose fat' })).toHaveAttribute('aria-checked', 'true')
  await flow.getByRole('radio', { name: 'Get stronger' }).click()
  await fillSetupFlow(page)

  await expect(page.getByTestId('recap-card')).toBeVisible()
  await expect(page.getByRole('button', { name: 'Change Goal' })).toContainText('Get stronger')
  await expect(page.getByRole('button', { name: 'Change Days' })).toHaveText(days!)
  // The earlier summary is drawn as a card too, not as a raw list.
  await expect(page.getByTestId('past-recap')).toHaveCount(1)
  await expect(page.getByTestId('past-recap')).toContainText('Lose fat')
  await expect(page.getByRole('log')).not.toContainText('- Goal:')

  // "Change answers" opens it from the start; closing it changes nothing.
  await page.getByRole('button', { name: 'Change answers' }).click()
  await expect(flow).toHaveAttribute('data-screen', 'goal')
  await flow.getByRole('button', { name: 'Close' }).click()
  await expect(page.getByTestId('recap-card')).toBeVisible()
})

test('height and weight in the flow answer that question', async ({ page }) => {
  await open(page)
  await fillSetupFlow(page, {
    about: async (f) => {
      const metric = f.getByRole('button', { name: 'Use cm / kg' })
      if (await metric.isVisible()) await metric.click()
      await f.getByLabel('Height in cm').fill('90')
      await expect(f.getByRole('alert')).toContainText('looks off')
      await expect(f.getByRole('button', { name: 'Continue' })).toBeDisabled()
      await f.getByLabel('Height in cm').fill('172')
      await f.getByLabel('Weight in kg').fill('81.5')
    },
  })
  await talkFirst(page)
  await expect(page.getByRole('button', { name: /^Change Height and weight/ })).toContainText('172 cm, 81.5 kg')
})

test('what hurts is sent to the coach in their words, and with the coach offline it says so', async ({ page }) => {
  await open(page)
  await fillSetupFlow(page, {
    care: async (f) => {
      await f.getByRole('radio', { name: /Yes, something/ }).click()
      await expect(f.getByRole('button', { name: 'Finish' })).toBeDisabled()
      await f.getByRole('button', { name: 'Knee' }).click()
      await f.getByLabel('Tell me more').fill('Sore on stairs')
    },
  })
  // The tapped area is in without the coach; their words go to it as a message.
  await expect(page.getByRole('button', { name: 'Change Take care of' })).toContainText('Knee')
  const log = page.getByRole('log')
  await expect(log.getByText('Something to work around: knee. Sore on stairs', { exact: true })).toBeVisible()
  await expect(log.getByText('The coach is offline right now.')).toBeVisible()
})

test('they can tell the coach in their own words instead, and go back to the taps', async ({ page }) => {
  const flow = await open(page)
  await flow.getByRole('button', { name: 'Or tell the coach in your own words' }).click()
  await expect(flow).toHaveCount(0)
  await expect(page.getByLabel('Message')).toBeVisible()
  await page.getByRole('button', { name: 'Answer with taps instead' }).click()
  await expect(page.getByTestId('setup-flow')).toHaveAttribute('data-screen', 'goal')
})

test('after a reload the thread keeps its order and the next answer still lands', async ({ page }) => {
  // First-user feedback (2026-11-29): after a reload the app sent back the conversation id
  // history carried, which a member's account can't use, and messages could show out of order.
  await open(page)
  await fillSetupFlow(page)
  await expect(page.getByTestId('setup-reveal')).toBeVisible()

  await page.reload()
  await talkFirst(page)
  const mine = page.getByRole('log').locator('.msg.user')
  await expect(mine).toHaveText(['Here are my answers'])

  const sent = page.waitForRequest((r) => r.url().endsWith('/chat') && r.method() === 'POST')
  const answered = page.waitForResponse((r) => r.url().endsWith('/chat') && r.request().method() === 'POST')
  await page.getByRole('button', { name: 'Change Goal' }).click()
  await page.getByTestId('setup-flow').getByRole('radio', { name: 'Get stronger' }).click()
  await fillSetupFlow(page)
  // Never a stored key (`<account>:main`): no id at all, or the public one.
  expect([null, 'main']).toContain((await sent).postDataJSON().conversation_id)
  expect((await answered).status()).toBe(200)
  await expect(mine).toHaveText(['Here are my answers', 'Here are my answers'])
})

test('after setup, "Make the coach yours" starts a sentence for the coach', async ({ page }) => {
  await open(page)
  await fillSetupFlow(page)
  const yours = page.getByTestId('make-it-yours')
  await expect(yours.getByRole('heading', { name: 'Make the coach yours' })).toBeVisible()
  await yours.getByRole('button', { name: 'Other sports I do' }).click()
  const box = page.getByLabel('Message')
  await expect(box).toHaveValue('Other sports I do: ')
  await expect(box).toBeFocused()
})

type Weeks = { weeks: { sessions: { focus: string }[] }[] }

test('from 4 days a week setup asks how to split the week, and push, pull, legs is built', async ({ page }) => {
  const flow = await open(page)
  await fillSetupFlow(page, {
    week: async (f) => {
      const split = f.getByRole('radiogroup', { name: 'How should your week be split?' })
      await f.getByRole('radio', { name: '3', exact: true }).click()
      await expect(split).toHaveCount(0) // up to 3 days every workout is whole body
      await f.getByRole('radio', { name: '4', exact: true }).click()
      await expect(split.getByRole('radio', { name: "Coach's choice" })).toHaveAttribute('aria-checked', 'true')
      await expect(f.getByText('Upper-body and lower-body days: every muscle twice a week.')).toBeVisible()
      await split.getByRole('radio', { name: 'Push, pull, legs' }).click()
      await expect(f.getByText('Legs twice a week, the rest once.')).toBeVisible()
    },
  })
  await expect(flow).toHaveCount(0)
  await page.getByRole('button', { name: 'Build my plan' }).click()
  await expect(page.getByText(/^(Your first workout: |Next · )/)).toBeVisible()
  await tab(page, 'Plan').click()
  await expect(page.getByRole('button', { name: /\b(Push|Pull|Legs)\b/ }).first()).toBeVisible()
  const plans = await (await page.request.get(`${API_URL}/plans`)).json()
  const focus = new Set(plans[0].blocks.flatMap((b: Weeks) => b.weeks.flatMap((w) => w.sessions.map((s) => s.focus))))
  expect([...focus].sort()).toEqual(['legs', 'pull', 'push'])
})
