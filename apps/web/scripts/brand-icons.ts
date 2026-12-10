/** Writes every Alpeak icon file from the mark drawn in src/lib/brand.ts: public/icon.svg, the
 *  web app icons, the orange preview icons, and the phone app icons and splash screens.
 *  Run from apps/web: `node scripts/brand-icons.ts` (needs the Playwright browser:
 *  `npx playwright install chromium`, or PLAYWRIGHT_CHROMIUM=<path to a Chromium>). */
import { writeFileSync } from 'node:fs'
import { chromium } from '@playwright/test'
import { brandSvg } from '../src/lib/brand.ts'

const PREVIEW = '#c2410c'
const SPLASH_BG = '#f4f7f9'
const res = 'android/app/src/main/res'
const ios = 'ios/App/App/Assets.xcassets'

type Shot = { file: string; w: number; h: number; html: string }
const page = (w: number, h: number, body: string, bg = 'transparent') =>
  `<html><body style="margin:0;width:${w}px;height:${h}px;background:${bg};display:grid;place-items:center">${body}</body></html>`
const square = (file: string, size: number, svg: string): Shot =>
  ({ file, w: size, h: size, html: page(size, size, svg.replace('<svg ', `<svg width="${size}" height="${size}" `)) })

const shots: Shot[] = []
for (const [prefix, color] of [['', undefined], ['preview-', PREVIEW]] as const) {
  writeFileSync(`public/${prefix}icon.svg`, brandSvg({ tileColor: color }))
  shots.push(square(`public/${prefix}icon-192.png`, 192, brandSvg({ tile: 'rounded', tileColor: color })))
  shots.push(square(`public/${prefix}icon-512.png`, 512, brandSvg({ tile: 'square', tileColor: color })))
  // Maskable: the system cuts its own shape, so a full tile and the mark inside the safe circle.
  shots.push(square(`public/${prefix}icon-maskable-512.png`, 512, brandSvg({ tile: 'square', tileColor: color, scale: 0.8 })))
  shots.push(square(`public/${prefix}apple-touch-icon.png`, 180, brandSvg({ tile: 'square', tileColor: color })))
}
shots.push(square(`${ios}/AppIcon.appiconset/AppIcon-512@2x.png`, 1024, brandSvg({ tile: 'square' })))
for (const [dpi, n] of [['mdpi', 48], ['hdpi', 72], ['xhdpi', 96], ['xxhdpi', 144], ['xxxhdpi', 192]] as const) {
  shots.push(square(`${res}/mipmap-${dpi}/ic_launcher.png`, n, brandSvg({ tile: 'square' })))
  shots.push(square(`${res}/mipmap-${dpi}/ic_launcher_round.png`, n, brandSvg({ tile: 'circle' })))
  // Adaptive icon foreground: 108 dp with a 66 dp safe zone; the tile colour is the background layer.
  shots.push(square(`${res}/mipmap-${dpi}/ic_launcher_foreground.png`, (n * 9) / 4, brandSvg({ tile: 'none', scale: 0.62 })))
}
const splash = (file: string, w: number, h: number): Shot => {
  const s = Math.round(Math.min(w, h) * 0.26)
  return { file, w, h, html: page(w, h, brandSvg({ size: s }), SPLASH_BG) }
}
for (const [dpi, w, h] of [['mdpi', 320, 480], ['hdpi', 480, 800], ['xhdpi', 720, 1280], ['xxhdpi', 960, 1600], ['xxxhdpi', 1280, 1920]] as const) {
  shots.push(splash(`${res}/drawable-port-${dpi}/splash.png`, w, h))
  shots.push(splash(`${res}/drawable-land-${dpi}/splash.png`, h, w))
}
shots.push(splash(`${res}/drawable/splash.png`, 480, 320))
for (const f of ['splash-2732x2732.png', 'splash-2732x2732-1.png', 'splash-2732x2732-2.png'])
  shots.push(splash(`${ios}/Splash.imageset/${f}`, 2732, 2732))

const browser = await chromium.launch(process.env.PLAYWRIGHT_CHROMIUM ? { executablePath: process.env.PLAYWRIGHT_CHROMIUM } : {})
for (const s of shots) {
  const p = await browser.newPage({ viewport: { width: s.w, height: s.h } })
  await p.setContent(s.html)
  // Only the rounded and round icons and the adaptive foreground have see-through parts.
  const opaque = !/foreground|_round|icon-192/.test(s.file)
  await p.screenshot({ path: s.file, omitBackground: !opaque })
  await p.close()
}
await browser.close()
console.log(`wrote ${shots.length} icons`)
