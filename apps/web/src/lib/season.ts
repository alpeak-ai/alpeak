/** Winter: from 1 December to 6 January a little snow settles on the Alpeak mark, then it goes
 *  back to normal on its own. Same window as the public pages (public/welcome/season.js).
 *  `?season=winter` or `?season=off` forces it, for previews. */
export function isWinter(now: Date = new Date(), search: string = typeof location === 'undefined' ? '' : location.search): boolean {
  const forced = /[?&]season=(winter|off)\b/.exec(search)?.[1]
  if (forced) return forced === 'winter'
  const m = now.getMonth()
  return m === 11 || (m === 0 && now.getDate() <= 6)
}

/** Snow resting on the top of the 100x100 tile: deeper over the middle, thin at the corners. */
export const SNOW_DRIFT =
  'M0 0H100V8.4C96 10 92 11.6 87 11.1C82 10.5 79 8.9 73 9.5C67 10 63 13.5 57 13.8C51 14 47 11.9 41 11.9C35 11.9 31 13.8 25 13.2C19 12.7 15 9.7 10 9.7C6 9.7 3 10.5 0 10.3Z'

const TILE = '<rect width="100" height="100" rx="22" fill="#0e5e74"/>'
const PEAK =
  '<path d="M22 72 L50 28 L78 72" fill="none" stroke="#fff" stroke-width="9" stroke-linejoin="round" stroke-linecap="round"/>' +
  '<path d="M35.5 55 L64.5 55" stroke="#fff" stroke-width="6.5" stroke-linecap="round"/>'

/** The browser tab icon wears the same snow in winter (the drawn icon, no picture file). */
export function applyWinterIcon(): void {
  if (!isWinter()) return
  const link = document.querySelector<HTMLLinkElement>('link[rel="icon"]')
  if (!link) return
  const snow =
    '<clipPath id="t"><rect width="100" height="100" rx="22"/></clipPath><g clip-path="url(#t)">' +
    `<path d="${SNOW_DRIFT}" fill="#c6dbe4" transform="translate(0 1.8)"/><path d="${SNOW_DRIFT}" fill="#fff"/></g>`
  const svg = `<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 100 100">${TILE}${PEAK}${snow}</svg>`
  link.href = `data:image/svg+xml,${encodeURIComponent(svg)}`
}
