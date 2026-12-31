/** Setup before signing in: someone new answers the questions and sees their plan with no
 *  account, then signs in at the end to save it. The browser tests run without account
 *  sign-in, so they open the app as a preview does (`new_member`): "signing in" there
 *  starts the preview's throwaway member, through the same screens. */
import { expect, fillSetupFlow, test, type Page } from './fixtures'

async function asNewcomer(page: Page): Promise<{ coachCalls: () => number }> {
  await page.route('**/auth/config', (route) =>
    route.fulfill({ json: { mode: 'token', issuer: '', client_id: '', new_member: true } }))
  let calls = 0
  let signedIn = false
  page.on('request', (r) => {
    if (r.url().includes('/admin/test-member') && r.method() === 'POST') signedIn = true
    if (!signedIn && /\/(chat|onboarding)(\/|$|\?)/.test(new URL(r.url()).pathname)) calls++
  })
  return { coachCalls: () => calls }
}

async function toThePlan(page: Page): Promise<void> {
  await page.goto('/')
  await expect(page.getByTestId('welcome')).toBeVisible()
  await expect(page.getByRole('button', { name: 'I already have an account' })).toBeVisible()
  await page.getByRole('button', { name: 'Get started' }).click()
  await fillSetupFlow(page)
  await agree(page)
}

/** One tick after the questions, then their first week (keyless: its days, no coach). */
async function agree(page: Page): Promise<void> {
  const reveal = page.getByTestId('setup-reveal')
  await expect(reveal.getByRole('button', { name: 'Show my first week' })).toBeDisabled()
  await reveal.getByRole('checkbox', { name: /18 or older, and I agree/ }).check()
  await reveal.getByRole('button', { name: 'Show my first week' }).click()
  await expect(page.getByTestId('guest-plan')).toBeVisible()
}

test('a newcomer sees their plan before signing in, then signs in to build it', async ({ page }) => {
  const { coachCalls } = await asNewcomer(page)
  await page.goto('/')
  await page.getByRole('button', { name: 'Get started' }).click()
  await fillSetupFlow(page)
  // The privacy agreement comes before the coach reads anything.
  await page.getByTestId('guest-agree').getByRole('button', { name: 'Privacy notice' }).click()
  await page.getByRole('dialog', { name: 'Privacy notice' }).getByRole('button', { name: 'Close' }).click()
  await agree(page)
  const reveal = page.getByTestId('setup-reveal')
  // The real plan line from the server ("8 weeks, whole-body workouts, …").
  await expect(reveal.getByRole('heading', { level: 1 })).toHaveText(/^\d+ weeks, /)
  // No settings, no account, no coach before signing in.
  await expect(reveal.getByRole('button', { name: 'Settings' })).toHaveCount(0)
  expect(coachCalls()).toBe(0)

  await reveal.getByRole('button', { name: 'Save my week' }).click()
  const save = page.getByRole('dialog', { name: 'Create an account to keep your week' })
  await expect(save).toBeVisible()
  // Already agreed: not asked again here.
  await expect(save.getByRole('checkbox')).toHaveCount(0)
  await save.getByRole('button', { name: 'Create account or sign in' }).click()

  // Already agreed: no second privacy screen after signing in.
  await expect(page.getByRole('heading', { name: 'Before we start' })).toHaveCount(0)

  // Signed in: the answers go in and the plan is built, straight to Today.
  await expect(page).toHaveURL(/\/$/)
  await expect(page.getByText(/^(Your first workout: |Next · )/)).toBeVisible()
  await expect(page.getByTestId('welcome')).toHaveCount(0)
  await expect(page.getByRole('navigation', { name: 'Main' })).toBeVisible()
})

test('the first week the coach picks is the one they get after signing in', async ({ page }) => {
  await asNewcomer(page)
  // The coach's answer (no model here): the days and exercises of the server's own week.
  let asked = 0
  await page.route('**/setup/first-week', async (route) => {
    asked++
    const res = await route.fetch()
    const body = await res.json()
    const workouts = body.week.map((s: { date: string; prescriptions: { exercise_id: string }[] }) => ({
      weekday: (new Date(`${s.date}T12:00`).getDay() + 6) % 7,
      exercises: s.prescriptions.slice(0, 3).map((p) => p.exercise_id),
    }))
    for (const s of body.week) s.prescriptions = s.prescriptions.slice(0, 3)
    const builds = Object.fromEntries(body.week.map((s: { id: string }) => [s.id, 'Strong legs for the stairs']))
    await route.fulfill({ response: res, json: { ...body, first_week: { idea: 'Short workouts you can keep up.', builds, workouts } } })
  })
  await toThePlan(page)
  const plan = page.getByTestId('guest-plan')
  await expect(plan.getByRole('heading', { level: 1 })).toHaveText('Your first week')
  await expect(plan).toContainText('Short workouts you can keep up.')
  await expect(plan).toContainText('Strong legs for the stairs')
  const names = await plan.locator('.reveal-exercises').first().locator('li').allInnerTexts()
  expect(names).toHaveLength(3)
  // How to do one of them, before any account.
  await plan.getByRole('button', { name: names[0] }).first().click()
  await expect(page.getByTestId('how-to').getByRole('listitem').first()).toBeVisible()
  await page.getByRole('dialog', { name: names[0] }).getByRole('button', { name: 'Close' }).click()

  // A reload, or Finish with nothing changed, keeps that week: the coach isn't asked again.
  await page.reload()
  await expect(plan).toContainText(names[0])
  await page.getByTestId('setup-reveal').getByRole('button', { name: 'Back', exact: true }).click()
  await page.getByTestId('setup-flow').getByRole('button', { name: 'Finish' }).click()
  await expect(plan).toContainText(names[0])
  expect(asked).toBe(1)

  await page.getByRole('button', { name: 'Save my week' }).click()
  await page.getByRole('dialog', { name: 'Create an account to keep your week' }).getByRole('button', { name: 'Create account or sign in' }).click()
  await expect(page.getByText(/^(Your first workout: |Next · )/)).toBeVisible()
  // Today's workout has the exercises they were shown.
  await page.getByRole('button', { name: /details$/ }).first().click()
  for (const name of names) await expect(page.getByText(name).first()).toBeVisible()
})

test('answers survive a reload before signing in, and can be changed', async ({ page }) => {
  await asNewcomer(page)
  await toThePlan(page)
  await page.reload()
  const reveal = page.getByTestId('setup-reveal')
  await expect(reveal).toBeVisible()
  await reveal.getByRole('button', { name: 'Change answers' }).click()
  const flow = page.getByTestId('setup-flow')
  await expect(flow).toHaveAttribute('data-screen', 'goal')
  // What they picked is still picked.
  await expect(flow.locator('[aria-checked="true"], [aria-pressed="true"]').first()).toBeVisible()
})

test('how far a visitor from an ad gets is counted once a visit, and nobody else is', async ({ page }) => {
  await asNewcomer(page)
  const steps: unknown[] = []
  page.on('request', (r) => { if (r.url().endsWith('/setup/step')) steps.push(r.postDataJSON()) })
  await page.goto('/?ref=ig-fr-a')
  await page.getByRole('button', { name: 'Get started' }).click()
  expect(steps).toEqual([{ ref: 'ig-fr-a', step: 'opened' }])
  await fillSetupFlow(page)
  await agree(page)
  const all = ['opened', 'answered', 'saw_week'].map((step) => ({ ref: 'ig-fr-a', step }))
  await expect.poll(() => steps).toEqual(all)
  await page.reload()
  await expect(page.getByTestId('guest-plan')).toBeVisible()
  expect(steps).toEqual(all)

  // No code in the link, or a friend's invite: nothing is sent.
  for (const url of ['/', '/?ref=i-abc123']) {
    await page.evaluate(() => { sessionStorage.clear(); localStorage.clear() })
    await page.goto(url)
    await expect(page.getByTestId('welcome')).toBeVisible()
  }
  expect(steps).toEqual(all)
})

test('the workout length an ad promised comes picked, and can be changed', async ({ page }) => {
  await asNewcomer(page)
  await page.goto('/?ref=ig-fr-a&minutes=20')
  await page.getByRole('button', { name: 'Get started' }).click()
  await fillSetupFlow(page, {
    week: async (flow) => {
      const minutes = (n: number) => flow.getByRole('radio', { name: `${n} min`, exact: true })
      await expect(minutes(20)).toBeChecked()
      await minutes(45).click()
      await expect(minutes(20)).not.toBeChecked()
      await minutes(20).click()
    },
  })
  const built = page.waitForRequest((r) => r.url().endsWith('/setup/first-week'))
  await agree(page)
  expect((await built).postDataJSON().answers.session_minutes).toEqual(['20'])
})

test('someone who signed in here before gets the sign-in screen, with setup one tap away', async ({ page }) => {
  await asNewcomer(page)
  await page.addInitScript(() => localStorage.setItem('coach.signed-in-before', '1'))
  await page.goto('/')
  await expect(page.getByText('Sign in to pick up where you left off.')).toBeVisible()
  await page.getByRole('button', { name: 'New here? Start with a few questions' }).click()
  await expect(page.getByTestId('welcome')).toBeVisible()
})

test('a tick for an older privacy notice is asked again after signing in', async ({ page }) => {
  await asNewcomer(page)
  await toThePlan(page)
  await expect(page.getByTestId('guest-plan')).toBeVisible()
  const old = () => localStorage.setItem('coach.pending-agreement', JSON.stringify({ version: 'old', at: Date.now() }))
  await page.evaluate(old)
  await page.getByTestId('setup-reveal').getByRole('button', { name: 'Save my week' }).click()
  const save = page.getByRole('dialog', { name: 'Create an account to keep your week' })
  const tick = save.getByRole('checkbox', { name: /18 or older, and I agree/ })
  await expect(tick).not.toBeChecked()
  await tick.check()
  // The notice changes between the tick and the sign-in: the full screen asks again.
  await page.evaluate(old)
  await save.getByRole('button', { name: 'Create account or sign in' }).click()
  await expect(page.getByRole('heading', { name: 'Before we start' })).toBeVisible()
  await page.getByRole('checkbox', { name: /I agree/ }).check()
  await page.getByRole('checkbox', { name: "I'm 18 or older." }).check()
  await page.getByRole('button', { name: 'Continue' }).click()
  await expect(page.getByText(/^(Your first workout: |Next · )/)).toBeVisible()
})

test('someone who agreed to the last notice is shown only what changed', async ({ page }) => {
  await asNewcomer(page)
  // The server's answer for a member who agreed to the previous version (it keeps one
  // agreement per member; GET /me/consent names it as agreed_version).
  await page.route('**/me/consent', async (route) => {
    if (route.request().method() !== 'GET') return route.fallback()
    const res = await route.fetch()
    const body = await res.json()
    await route.fulfill({ response: res, json: body.required ? { ...body, agreed_version: '2026-12-09.1' } : body })
  })
  await toThePlan(page)
  await page.evaluate(() => localStorage.removeItem('coach.pending-agreement'))
  await page.getByTestId('setup-reveal').getByRole('button', { name: 'Save my week' }).click()
  const save = page.getByRole('dialog', { name: 'Create an account to keep your week' })
  await save.getByRole('checkbox', { name: /18 or older, and I agree/ }).check()
  await page.evaluate(() => localStorage.removeItem('coach.pending-agreement'))
  await save.getByRole('button', { name: 'Create account or sign in' }).click()

  const changed = page.getByTestId('consent-changes')
  await expect(changed.getByRole('heading', { name: "What's new in our privacy notice" })).toBeVisible()
  await expect(changed).toContainText('The AI now writes your training plan itself')
  await expect(page.getByRole('heading', { name: 'Before we start' })).toHaveCount(0)
  await page.screenshot({ path: 'test-results/consent-changes-1.png' })
  await changed.getByRole('button', { name: 'Agree and continue' }).click()
  await expect(page.getByText(/^(Your first workout: |Next · )/)).toBeVisible()
  await page.screenshot({ path: 'test-results/consent-changes-2.png' })
})

test('a goal and a sore spot in their own words get a plan too, never the first screen again', async ({ page }) => {
  await asNewcomer(page)
  await page.goto('/')
  await page.getByRole('button', { name: 'Get started' }).click()
  await fillSetupFlow(page, {
    goal: async (flow) => {
      await flow.getByRole('radio', { name: 'Something else' }).click()
      await flow.getByLabel('What you want from training').fill('Ski all day in February')
      await flow.getByRole('button', { name: 'Continue' }).click()
    },
    care: async (flow) => {
      // "Yes", told only in words (no body area tapped).
      await flow.getByRole('radio', { name: 'Yes, something' }).click()
      await flow.getByLabel('Tell me more').fill('My left knee clicks on stairs')
    },
  })
  const reveal = page.getByTestId('setup-reveal')
  await agree(page)
  await expect(reveal.getByRole('heading', { level: 1 })).toHaveText(/^\d+ weeks, /)

  // After a reload, their words are still there to change.
  await page.reload()
  await reveal.getByRole('button', { name: 'Change answers' }).click()
  const flow = page.getByTestId('setup-flow')
  await expect(flow).toHaveAttribute('data-screen', 'goal')
  await expect(flow.getByLabel('What you want from training')).toHaveValue('Ski all day in February')
  await flow.getByRole('button', { name: 'Back', exact: true }).click()

  // Saved: signed in, the plan they were shown is built (here the coach can't read their
  // words: no model), straight to Today, never the questions again.
  await reveal.getByRole('button', { name: 'Save my week' }).click()
  const save = page.getByRole('dialog', { name: 'Create an account to keep your week' })
  await save.getByRole('button', { name: 'Create account or sign in' }).click()
  await expect(page.getByText(/^(Your first workout: |Next · )/)).toBeVisible()
  await expect(page.getByTestId('setup-flow').filter({ visible: true })).toHaveCount(0)
  // Their words reached the coach.
  await page.getByRole('navigation', { name: 'Main' }).getByRole('button', { name: 'Coach', exact: true }).click()
  await expect(page.getByRole('log')).toContainText('Ski all day in February')
})

test('the language can be switched before signing in, questions included', async ({ page }) => {
  await asNewcomer(page)
  await page.goto('/')
  await page.getByRole('button', { name: 'Français' }).click()
  await expect(page.getByRole('button', { name: 'Commencer' })).toBeVisible()
  await page.getByRole('button', { name: 'Commencer' }).click()
  const flow = page.getByTestId('setup-flow')
  await expect(flow).toHaveAttribute('data-screen', 'goal')
  // The tiles come from the server, in the language picked.
  await expect(flow.getByRole('radio', { name: 'Autre chose' })).toBeVisible()
  await flow.getByRole('button', { name: 'English' }).click()
  await expect(flow.getByRole('radio', { name: 'Something else' })).toBeVisible()
})

test('every setup screen has a way back to the start, where signing in is', async ({ page }) => {
  await asNewcomer(page)
  await page.goto('/')
  const welcome = page.getByTestId('welcome')
  const toStart = page.getByRole('button', { name: 'Back to the start' })
  // Halfway through, they change their mind: back to the first screen.
  await page.getByRole('button', { name: 'Get started' }).click()
  const flow = page.getByTestId('setup-flow')
  await flow.getByRole('radio').first().click()
  await expect(flow).toHaveAttribute('data-screen', 'experience')
  await toStart.click()
  await expect(welcome).toBeVisible()

  // "Get started" again: back where they left, with what they picked.
  await page.getByRole('button', { name: 'Get started' }).click()
  await expect(flow).toHaveAttribute('data-screen', 'experience')
  await flow.getByRole('button', { name: 'Back', exact: true }).click()
  await expect(flow.getByRole('radio').first()).toHaveAttribute('aria-checked', 'true')

  // Every screen has it, the plan screen too.
  const seen: string[] = []
  const check = (id: string) => async (f: typeof flow) => {
    await expect(f.getByRole('button', { name: 'Back to the start' })).toBeVisible()
    seen.push(id)
  }
  await fillSetupFlow(page, Object.fromEntries(
    ['goal', 'experience', 'about', 'week', 'equipment', 'care'].map((id) => [id, check(id)])))
  expect(new Set(seen).size).toBe(6)
  await expect(page.getByTestId('setup-reveal')).toBeVisible()
  await toStart.click()
  await welcome.getByRole('button', { name: 'I already have an account' }).click()
  await expect(page.getByText('Sign in to pick up where you left off.')).toBeVisible()
  // Changed their mind again: the plan is where they left it.
  await page.getByRole('button', { name: 'New here? Start with a few questions' }).click()
  await expect(page.getByTestId('setup-reveal')).toBeVisible()
})

// Moving around setup: whichever way they go back and forth, Finish always brings the plan
// back, and every screen keeps its way back to the start. The answers are checked on the
// server (test_setup_every_answer.py); these check the screens.

test('back from the plan, then Finish, shows the plan again', async ({ page }) => {
  await asNewcomer(page)
  await toThePlan(page)
  const reveal = page.getByTestId('setup-reveal')
  const flow = page.getByTestId('setup-flow')
  await reveal.getByRole('button', { name: 'Back', exact: true }).click()
  await expect(flow).toHaveAttribute('data-screen', 'care')
  await expect(flow.getByRole('button', { name: 'Back to the start' })).toBeVisible()
  await expect(flow.getByRole('button', { name: 'Français' })).toBeVisible()
  await flow.getByRole('button', { name: 'Finish' }).click()
  await expect(reveal).toBeVisible()
  await expect(reveal.getByRole('heading', { level: 1 })).toHaveText(/^\d+ weeks, /)

  // Twice in a row, and with a changed answer on the way.
  await reveal.getByRole('button', { name: 'Back', exact: true }).click()
  await flow.getByRole('radio', { name: 'Yes, something' }).click()
  await flow.getByRole('button', { name: 'Knee' }).click()
  await flow.getByRole('button', { name: 'Finish' }).click()
  await expect(reveal).toBeVisible()
  await reveal.getByRole('button', { name: 'Back', exact: true }).click()
  await expect(flow.getByRole('button', { name: 'Knee' })).toHaveAttribute('aria-pressed', 'true')
  await flow.getByRole('button', { name: 'Finish' }).click()
  await expect(reveal).toBeVisible()
})

test('back through every screen and forward again reaches the plan', async ({ page }) => {
  await asNewcomer(page)
  await toThePlan(page)
  const reveal = page.getByTestId('setup-reveal')
  const flow = page.getByTestId('setup-flow')
  await reveal.getByRole('button', { name: 'Back', exact: true }).click()
  const order = ['care', 'equipment', 'week', 'about', 'experience', 'goal']
  for (const [i, id] of order.entries()) {
    await expect(flow).toHaveAttribute('data-screen', id)
    await expect(flow.getByRole('button', { name: 'Back to the start' })).toBeVisible()
    // What they picked is still picked.
    await expect(flow.locator('[aria-checked="true"], [aria-pressed="true"]').first()).toBeVisible()
    if (i < order.length - 1) await flow.getByRole('button', { name: 'Back', exact: true }).click()
  }
  // The first screen's back goes to the plan, as it was.
  await flow.getByRole('button', { name: 'Back', exact: true }).click()
  await expect(reveal).toBeVisible()

  // Back two screens, then forward by Continue (and by a tap where a tap moves on).
  await reveal.getByRole('button', { name: 'Back', exact: true }).click()
  await flow.getByRole('button', { name: 'Back', exact: true }).click()
  await expect(flow).toHaveAttribute('data-screen', 'equipment')
  await flow.getByRole('button', { name: 'Continue' }).click()
  await expect(flow).toHaveAttribute('data-screen', 'care')
  await flow.getByRole('button', { name: 'Finish' }).click()
  await expect(reveal).toBeVisible()

  await reveal.getByRole('button', { name: 'Change answers' }).click()
  await expect(flow).toHaveAttribute('data-screen', 'goal')
  await fillSetupFlow(page)
  await expect(reveal).toBeVisible()
})

test('the X, then Get started, comes back to where they were', async ({ page }) => {
  await asNewcomer(page)
  await toThePlan(page)
  const reveal = page.getByTestId('setup-reveal')
  const flow = page.getByTestId('setup-flow')
  // From the plan.
  await reveal.getByRole('button', { name: 'Back to the start' }).click()
  await page.getByRole('button', { name: 'Get started' }).click()
  await expect(reveal).toBeVisible()
  // From a setup screen after going back: Finish still works.
  await reveal.getByRole('button', { name: 'Back', exact: true }).click()
  await flow.getByRole('button', { name: 'Back to the start' }).click()
  await expect(page.getByTestId('welcome')).toBeVisible()
  await page.getByRole('button', { name: 'Get started' }).click()
  await expect(reveal).toBeVisible()
  await reveal.getByRole('button', { name: 'Back', exact: true }).click()
  await flow.getByRole('button', { name: 'Finish' }).click()
  await expect(reveal).toBeVisible()
})

test('switching language after going back, then Finish, shows the plan in that language', async ({ page }) => {
  await asNewcomer(page)
  await toThePlan(page)
  const reveal = page.getByTestId('setup-reveal')
  const flow = page.getByTestId('setup-flow')
  await reveal.getByRole('button', { name: 'Back', exact: true }).click()
  await flow.getByRole('button', { name: 'Français' }).click()
  await expect(flow.getByRole('button', { name: 'Terminer' })).toBeVisible()
  await flow.getByRole('button', { name: 'Terminer' }).click()
  await expect(reveal).toBeVisible()
  await expect(reveal.getByRole('button', { name: 'Garder ma semaine' })).toBeVisible()
  await expect(reveal.getByRole('heading', { level: 1 })).toHaveText(/^\d+ semaines/)
  // And back to English on the plan screen.
  await reveal.getByRole('button', { name: 'English' }).click()
  await expect(reveal.getByRole('button', { name: 'Save my week' })).toBeVisible()
})

test('after a reload, back from the plan, then Finish, shows the plan again', async ({ page }) => {
  await asNewcomer(page)
  await toThePlan(page)
  await page.reload()
  const reveal = page.getByTestId('setup-reveal')
  const flow = page.getByTestId('setup-flow')
  await expect(reveal).toBeVisible()
  await reveal.getByRole('button', { name: 'Back', exact: true }).click()
  await expect(flow).toHaveAttribute('data-screen', 'care')
  await expect(flow.getByRole('button', { name: 'Back to the start' })).toBeVisible()
  await flow.getByRole('button', { name: 'Finish' }).click()
  await expect(reveal).toBeVisible()
})

test('Finish with an earlier screen missing an answer opens that screen', async ({ page }) => {
  await asNewcomer(page)
  // Saved on this device by an older version: "Something else" as the goal, its words lost.
  await page.addInitScript(() => localStorage.setItem('coach.pending-setup', JSON.stringify({
    answers: { goal: ['other'], experience: ['new'], age: ['under_30'], sex: ['male'], days_per_week: ['2'],
      training_days: ['any'], session_minutes: ['30'], kit: ['none'], injuries: ['none'] },
    note: '', at: Date.now(),
  })))
  await page.goto('/')
  const reveal = page.getByTestId('setup-reveal')
  const flow = page.getByTestId('setup-flow')
  await expect(reveal).toBeVisible()
  await reveal.getByRole('button', { name: 'Back', exact: true }).click()
  await expect(flow).toHaveAttribute('data-screen', 'care')
  await flow.getByRole('button', { name: 'Finish' }).click()
  // Never a Finish that does nothing: the screen still to answer opens.
  await expect(flow).toHaveAttribute('data-screen', 'goal')
  await flow.getByLabel('What you want from training').fill('Ski all day in February')
  await flow.getByRole('button', { name: 'Continue' }).click()
  await fillSetupFlow(page)
  await agree(page)
})
