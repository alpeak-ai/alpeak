/** Winter: from 1 December to 6 January a little snow settles on the A of the Alpeak mark, then
 *  it goes back to normal on its own. Same window and drawing as the public pages
 *  (the public site draws the same snow). `?season=winter` or `?season=off` forces it, for previews. */
export function isWinter(now: Date = new Date(), search: string = typeof location === 'undefined' ? '' : location.search): boolean {
  const forced = /[?&]season=(winter|off)\b/.exec(search)?.[1]
  if (forced) return forced === 'winter'
  const m = now.getMonth()
  return m === 11 || (m === 0 && now.getDate() <= 6)
}

export const SNOW = {
  /** The A below the snow line: a cold, pale blue. */
  ice: '#d3e5ec',
  legs: 'M22 72 L50 28 L78 72',
  bar: 'M35.5 55 L64.5 55',
  /** Everything above this wavy line on the A's legs is snow (two drips on each leg). */
  line: 'M0 0H100V39.5C70 39.5 66 40 64.2 41.6C62.6 43 61.4 45.2 60 44.6C58.6 44 58.4 41.8 57 41.2C55.6 40.6 54 41.4 50 41.4C46 41.4 45 41 43.8 41.8C42.6 42.6 42.2 45.8 40.6 45.6C39 45.4 38.6 42.8 37.2 41.6C36 40.6 32 39.5 0 39.5Z',
  /** The upper half of the crossbar is snow, with a soft mound on top. */
  barTop: 'M30 44H70V55.2C66 55.6 63 54.8 60 55.2C57 55.6 56 54.8 54 55.2C52 55.6 50.4 54.8 48.4 55.2C46.4 55.6 44.6 54.8 42.6 55.2C38 55.6 34 54.8 30 55.2Z',
  mound: 'M41.2 52C41.8 50.2 43.4 49.6 45.2 49.9C47 50.2 48.2 49 50.2 49.1C52.2 49.2 53.2 50.2 55 49.9C56.8 49.6 58.2 50.2 58.8 52Z',
}

/** The browser tab icon wears the same snow in winter (the drawn icon, no picture file). */
export function applyWinterIcon(): void {
  if (!isWinter()) return
  const link = document.querySelector<HTMLLinkElement>('link[rel="icon"]')
  if (!link) return
  const legs = (c: string) => `<path d="${SNOW.legs}" fill="none" stroke="${c}" stroke-width="9" stroke-linejoin="round" stroke-linecap="round"/>`
  const bar = (c: string) => `<path d="${SNOW.bar}" stroke="${c}" stroke-width="6.5" stroke-linecap="round"/>`
  const svg =
    '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 100 100"><rect width="100" height="100" rx="22" fill="#0e5e74"/>' +
    `<clipPath id="b"><path d="${SNOW.barTop}"/></clipPath><clipPath id="p"><path d="${SNOW.line}"/></clipPath>` +
    `${bar(SNOW.ice)}<g clip-path="url(#b)">${bar('#fff')}</g><path d="${SNOW.mound}" fill="#fff"/>` +
    `${legs(SNOW.ice)}<g clip-path="url(#p)">${legs('#fff')}</g></svg>`
  link.href = `data:image/svg+xml,${encodeURIComponent(svg)}`
}
