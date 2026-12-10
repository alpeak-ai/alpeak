/** The Alpeak mark: a solid peak "A" on the teal tile. The crossbar is the snow line, a clean cut
 *  with the white summit above it and the ice-blue mountain below. Drawn in code; every icon file
 *  (public/icon*.png, the phone app icons and splash screens) is made from this by
 *  scripts/brand-icons.ts, and public/icon.svg is written by it too. */
export const BRAND = {
  tile: '#0e5e74',
  snow: '#ffffff',
  ice: '#9fd4de',
  /** The summit, above the snow line. */
  cap: '50,21.9 62.4,45.3 37.6,45.3',
  /** The mountain below the snow line; the notch at the bottom is the A's counter. */
  body: '35.2,50 64.8,50 79.6,78.1 60.1,78.1 50,60.1 39.9,78.1 20.4,78.1',
}

/** The mark as an SVG document: on the rounded tile, or `tile: 'square' | 'none'` for the phone icons. */
export function brandSvg({ tile = 'rounded', size, tileColor = BRAND.tile, scale = 1 }: {
  tile?: 'rounded' | 'square' | 'circle' | 'none'; size?: number; tileColor?: string; scale?: number
} = {}): string {
  const dims = size ? ` width="${size}" height="${size}"` : ''
  const bg = tile === 'rounded' ? `<rect width="100" height="100" rx="22" fill="${tileColor}"/>`
    : tile === 'square' ? `<rect width="100" height="100" fill="${tileColor}"/>`
    : tile === 'circle' ? `<circle cx="50" cy="50" r="50" fill="${tileColor}"/>` : ''
  const t = scale === 1 ? '' : ` transform="translate(${50 - 50 * scale} ${50 - 50 * scale}) scale(${scale})"`
  return `<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 100 100"${dims}>${bg}` +
    `<g${t}><polygon points="${BRAND.cap}" fill="${BRAND.snow}"/><polygon points="${BRAND.body}" fill="${BRAND.ice}"/></g></svg>`
}
