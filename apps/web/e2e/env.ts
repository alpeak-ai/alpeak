/** Ports and clock shared by playwright.config.ts and the tests. */
export const API_PORT = Number(process.env.E2E_API_PORT ?? 8180)
export const WEB_PORT = Number(process.env.E2E_WEB_PORT ?? 4180)
export const API_URL = `http://localhost:${API_PORT}`
// One clock for the browser and the API, so "today" is the same day on both sides.
export const TZ = 'Europe/Paris'
