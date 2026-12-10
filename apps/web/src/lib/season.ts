/** Winter: from 1 December to 6 January a little snow settles on the A of the Alpeak mark, then
 *  it goes back to normal on its own. Same window and drawing as the public pages
 *  (the public site draws the same snow). `?season=winter` or `?season=off` forces it, for previews. */
import { BRAND } from './brand'

export function isWinter(now: Date = new Date(), search: string = typeof location === 'undefined' ? '' : location.search): boolean {
  const forced = /[?&]season=(winter|off)\b/.exec(search)?.[1]
  if (forced) return forced === 'winter'
  const m = now.getMonth()
  return m === 11 || (m === 0 && now.getDate() <= 6)
}

export const SNOW = {
  /** In winter snow settles below the crossbar too, with a wavy edge and two drips. Drawn inside
   *  the mountain shape (BRAND.body). */
  band: 'M0 40H100V55C80 55 70 55.4 66 55.5C63 55.6 62.2 58.2 60.2 57.9C58.2 57.6 58 55.4 55 55.4C52 55.4 48 55.7 45 55.5C42.6 55.4 42 58.4 40 58.2C38 58 37.6 55.6 34 55.4C30 55.2 20 55 0 55Z',
}

/** The browser tab icon wears the same snow in winter (the drawn icon, no picture file). */
export function applyWinterIcon(): void {
  if (!isWinter()) return
  const link = document.querySelector<HTMLLinkElement>('link[rel="icon"]')
  if (!link) return
  const svg =
    `<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 100 100"><rect width="100" height="100" rx="22" fill="${BRAND.tile}"/>` +
    `<clipPath id="m"><polygon points="${BRAND.body}"/></clipPath>` +
    `<polygon points="${BRAND.cap}" fill="#fff"/><polygon points="${BRAND.body}" fill="${BRAND.ice}"/>` +
    `<path d="${SNOW.band}" fill="#fff" clip-path="url(#m)"/></svg>`
  link.href = `data:image/svg+xml,${encodeURIComponent(svg)}`
}
