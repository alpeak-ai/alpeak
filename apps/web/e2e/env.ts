/** Ports and clock shared by playwright.config.ts and the tests. */
export const API_PORT = Number(process.env.E2E_API_PORT ?? 8180)
export const WEB_PORT = Number(process.env.E2E_WEB_PORT ?? 4180)
export const API_URL = `http://localhost:${API_PORT}`
// One clock for the browser and the API, so "today" is the same day on both sides.
export const TZ = 'Europe/Paris'

/** The day both sides call today (the API reads it as ALPEAK_TODAY, the browser's clock is
 *  set to it in fixtures.ts): this week's Wednesday in TZ, or the weekday TEST_WEEKDAY names
 *  (mon..sun; CI runs all seven), so a run never depends on the day it happens to run. */
export const TODAY = (() => {
  const days = ['mon', 'tue', 'wed', 'thu', 'fri', 'sat', 'sun']
  const wanted = days.indexOf((process.env.TEST_WEEKDAY ?? 'wed').trim().toLowerCase().slice(0, 3))
  if (wanted < 0) throw new Error(`TEST_WEEKDAY must be one of ${days.join(', ')}`)
  const real = new Date().toLocaleDateString('en-CA', { timeZone: TZ }) // YYYY-MM-DD
  const d = new Date(`${real}T12:00:00Z`)
  d.setUTCDate(d.getUTCDate() + wanted - ((d.getUTCDay() + 6) % 7))
  return d.toISOString().slice(0, 10)
})()

/** Days between the real date and TODAY: the browser's clock moves by this much. */
export const DAY_SHIFT_MS = new Date(`${TODAY}T12:00:00Z`).getTime()
  - new Date(`${new Date().toLocaleDateString('en-CA', { timeZone: TZ })}T12:00:00Z`).getTime()

/** The day `days` after TODAY, as YYYY-MM-DD. Count days from TODAY, never from a Date's
 *  local getters: the test runner's own time zone (UTC on CI) is a day behind TZ near
 *  midnight. */
export const appDay = (days: number): string => {
  const d = new Date(`${TODAY}T12:00:00Z`)
  d.setUTCDate(d.getUTCDate() + days)
  return d.toISOString().slice(0, 10)
}

/** Now, on the day both sides call today. */
export const appNow = (): Date => new Date(Date.now() + DAY_SHIFT_MS)
