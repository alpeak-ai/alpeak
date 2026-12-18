/** The App Store pictures, in the order the store shows them, in English and French. A
 *  new athlete sets up with taps (no model needed), then each screen is photographed on the
 *  plan's first workout day. Each picture is saved plain (out/<lang>/raw) and framed with
 *  its caption (out/<lang>), at 1320 × 2868. Run from apps/web:
 *  `npx playwright test -c store-screenshots`. */
import { readFileSync } from 'node:fs'
import { mkdirSync } from 'node:fs'

import { API_URL } from '../e2e/env'
import { expect, onboard, pickLanguage, test, type Page } from '../e2e/fixtures'

type Lang = 'en' | 'fr'
type Plan = { blocks: { weeks: { sessions: { date: string }[] }[] }[] }

/** The caption over each picture. Short: the store shows them small. */
const CAPTIONS: Record<Lang, Record<string, string>> = {
  en: {
    '1-today': 'Training that fits you',
    '2-lighter': 'Rough night? Today gets lighter',
    '3-workout': 'Every workout fits your goal and your time',
    '4-how-to': 'See how each move is done',
    '5-live': 'Weights that adjust, set after set',
    '6-plan': 'Weeks that adapt as you go',
  },
  fr: {
    '1-today': 'Le sport qui prend ta forme',
    '2-lighter': 'Mal dormi\u00a0? La séance s’allège',
    '3-workout': 'Chaque séance colle à ton objectif et à ton temps',
    '4-how-to': 'Vois comment faire chaque mouvement',
    '5-live': 'Les poids s’ajustent, série après série',
    '6-plan': 'Des semaines qui s’adaptent',
  },
}

const WORDS: Record<Lang, { details: RegExp; howTo: RegExp; close: string; checkIn: string; sleep: string; energy: string; star: string; save: string; next: RegExp; start: string; skipWarm: string; skipLighter: string }> = {
  en: { details: /details$/, howTo: /^How to do /, close: 'Close', checkIn: 'Check in', sleep: 'Sleep', energy: 'Energy', star: '1 star', save: 'Save', next: /^(Your first workout: |Next · )/, start: 'Start workout', skipWarm: 'Skip warm-up', skipLighter: 'Skip lighter sets' },
  fr: { details: /^Détails /, howTo: /^Comment faire /, close: 'Fermer', checkIn: 'Faire le point', sleep: 'Sommeil', energy: 'Énergie', star: '1 étoile', save: 'Enregistrer', next: /^(Ta première séance\u00a0: |Prochaine · |Ensuite · )/, start: 'Commencer', skipWarm: 'Passer l’échauffement', skipLighter: 'Passer les séries légères' },
}

async function shot(page: Page, lang: Lang, name: string) {
  await page.waitForTimeout(900) // animations and figures settle
  mkdirSync(`store-screenshots/out/${lang}/raw`, { recursive: true })
  await page.screenshot({ path: `store-screenshots/out/${lang}/raw/${name}.png` })
}

async function shoot(page: Page, lang: Lang) {
  const w = WORDS[lang]
  // Setup is tapped through in English (the shared steps know its English labels), but what
  // the server writes when it builds the plan (its summary) comes back in the picture's
  // language, as it would for someone setting up in that language.
  if (lang === 'fr') {
    // The setup answers go in with POST /chat, which builds the plan.
    await page.route(`${API_URL}/chat`, (route) =>
      route.continue({ headers: { ...route.request().headers(), 'accept-language': 'fr' } }))
  }
  await onboard(page)
  if (lang === 'fr') await pickLanguage(page, 'Français')
  const plans: Plan[] = await (await page.request.get(`${API_URL}/plans`)).json()
  const first = plans[0].blocks.flatMap((b) => b.weeks.flatMap((x) => x.sessions)).map((s) => s.date).sort()[0]
  await page.clock.install({ time: new Date(`${first}T08:30:00+01:00`) })
  await page.clock.resume()
  await page.goto('/')
  await expect(page.getByText(w.next).first()).toBeVisible()
  await shot(page, lang, '1-today')

  await page.getByRole('button', { name: w.details }).first().click()
  const workout = page.getByRole('dialog')
  await expect(workout.getByRole('button', { name: w.howTo }).first()).toBeVisible()
  await shot(page, lang, '3-workout')
  await workout.getByRole('button', { name: w.howTo }).first().click()
  await expect(page.getByTestId('how-to')).toBeVisible()
  await shot(page, lang, '4-how-to')
  await page.goto('/')

  await page.getByRole('button', { name: w.checkIn }).click()
  for (const label of [w.sleep, w.energy]) {
    await page.getByRole('radiogroup', { name: label }).getByRole('radio', { name: w.star }).click()
  }
  await page.locator('button.btn.primary', { hasText: new RegExp(`^${w.save}$`) }).click()
  await expect(page.getByTestId('eased-note')).toBeVisible()
  await shot(page, lang, '2-lighter')

  // Past the warm-up and the first lift's lighter sets: the first working set.
  await page.getByRole('button', { name: w.start, exact: true }).click()
  const warm = page.getByTestId('live-warm-up')
  const lighter = page.getByTestId('live-lighter')
  await expect(warm.or(page.getByTestId('live-workout')).or(lighter)).toBeVisible()
  if (await warm.isVisible()) await warm.getByRole('button', { name: w.skipWarm }).click()
  if (await lighter.isVisible()) await lighter.getByRole('button', { name: w.skipLighter }).click()
  await expect(page.getByTestId('live-workout')).toBeVisible()
  await shot(page, lang, '5-live')

  await page.goto('/plan')
  await page.waitForLoadState('networkidle')
  await shot(page, lang, '6-plan')
}

/** The picture framed for the store: the caption on the app's background, the screen below. */
async function frame(page: Page, lang: Lang) {
  const font = readFileSync('node_modules/@fontsource-variable/bricolage-grotesque/files/bricolage-grotesque-latin-wght-normal.woff2').toString('base64')
  await page.setViewportSize({ width: 440, height: 956 })
  for (const [name, caption] of Object.entries(CAPTIONS[lang])) {
    const img = readFileSync(`store-screenshots/out/${lang}/raw/${name}.png`).toString('base64')
    await page.setContent(`<!doctype html><html><head><style>
      @font-face { font-family: B; src: url(data:font/woff2;base64,${font}); font-weight: 200 800; }
      html,body { margin:0; width:440px; height:956px; overflow:hidden; background:#e3edf1; }
      h1 { font-family: B, sans-serif; font-weight: 700; color:#0b4f62; font-size: 33px; line-height: 1.12;
           letter-spacing: -0.01em; text-align:center; text-wrap: balance; margin: 0; padding: 62px 34px 0; height: 150px;
           display:flex; align-items:center; justify-content:center; box-sizing: content-box; }
      .phone { position:absolute; left:50%; top:236px; width:356px; transform:translateX(-50%);
               border-radius: 34px; overflow:hidden; box-shadow: 0 18px 50px rgba(11,79,98,.22); border: 6px solid #0f161b; }
      .phone img { display:block; width:100%; }
    </style></head><body><h1>${caption}</h1><div class="phone"><img src="data:image/png;base64,${img}"></div></body></html>`)
    await page.evaluate(() => document.fonts.ready)
    await page.screenshot({ path: `store-screenshots/out/${lang}/${name}.png` })
  }
  // Google Play: 9:16 at 1080 × 1920 (360 × 640 at 3×), the phone running off the bottom.
  mkdirSync(`store-screenshots/out/${lang}/play`, { recursive: true })
  await page.setViewportSize({ width: 360, height: 640 })
  for (const [name, caption] of Object.entries(CAPTIONS[lang])) {
    const img = readFileSync(`store-screenshots/out/${lang}/raw/${name}.png`).toString('base64')
    await page.setContent(`<!doctype html><html><head><style>
      @font-face { font-family: B; src: url(data:font/woff2;base64,${font}); font-weight: 200 800; }
      html,body { margin:0; width:360px; height:640px; overflow:hidden; background:#e3edf1; }
      h1 { font-family: B, sans-serif; font-weight: 700; color:#0b4f62; font-size: 26px; line-height: 0.95;
           letter-spacing: -0.01em; text-align:center; text-wrap: balance; margin: 0; padding: 44px 26px 0; height: 98px;
           display:flex; align-items:center; justify-content:center; box-sizing: content-box; }
      .phone { position:absolute; left:50%; top:158px; width:246px; transform:translateX(-50%);
               border-radius: 26px; overflow:hidden; box-shadow: 0 14px 40px rgba(11,79,98,.22); border: 4px solid #0f161b; }
      .phone img { display:block; width:100%; }
    </style></head><body><h1>${caption}</h1><div class="phone"><img src="data:image/png;base64,${img}"></div></body></html>`)
    await page.evaluate(() => document.fonts.ready)
    await page.screenshot({ path: `store-screenshots/out/${lang}/play/${name}.png` })
  }
}

for (const lang of ['en', 'fr'] as Lang[]) {
  test(`store screenshots (${lang})`, async ({ page }) => {
    await shoot(page, lang)
    await frame(page, lang)
  })
}
