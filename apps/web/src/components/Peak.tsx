import { useEffect, useRef, useState } from 'react'
import type { ReactNode } from 'react'
import { t } from '@lingui/core/macro'
import { Trans } from '@lingui/react/macro'
import dawn from '../assets/peak-dawn.webp'
import day from '../assets/peak-day.webp'
import dusk from '../assets/peak-dusk.webp'
import night from '../assets/peak-night.webp'
import { overPicture } from '../theme'

/** The pictures are 390 x 560, and so is everything drawn on them. */
const W = 390
const H = 560
const PICTURES = { dawn, day, dusk, night }

/** The way up the mountain in the pictures, from its foot to the top. */
const WAY: [number, number][] = [
  [133.6, 310.9], [135.5, 303.6], [138.6, 294], [141.5, 287], [145.5, 278.1], [149, 271.6], [153.7, 263.3],
  [158.6, 256], [163.3, 249.3], [168, 242.9], [173.8, 235.4], [178.1, 227.8], [181.5, 220.1], [184.7, 212.3],
  [188.1, 204.9], [192.4, 196.3], [195.5, 187.8], [197.2, 179.5], [198.8, 171.6], [196.5, 159], [193.3, 149],
]
const FAR = WAY.reduce<number[]>((d, p, i) => [...d, i ? d[i - 1] + Math.hypot(p[0] - WAY[i - 1][0], p[1] - WAY[i - 1][1]) : 0], [])

/** The way from the foot to `share` (0 to 1) of the climb; its last point is where that is. */
function wayTo(share: number): [number, number][] {
  const far = Math.max(0, Math.min(1, share)) * FAR[FAR.length - 1]
  const k = Math.max(1, FAR.findIndex((d) => d >= far - 1e-6))
  const u = (far - FAR[k - 1]) / (FAR[k] - FAR[k - 1])
  const [a, b] = [WAY[k - 1], WAY[k]]
  return [...WAY.slice(0, k), [a[0] + (b[0] - a[0]) * u, a[1] + (b[1] - a[1]) * u]]
}

/** A smooth line through the points. */
function line(p: [number, number][]): string {
  let d = `M${p[0]}`
  for (let i = 1; i < p.length - 1; i++) d += ` Q${p[i]} ${(p[i][0] + p[i + 1][0]) / 2},${(p[i][1] + p[i + 1][1]) / 2}`
  return `${d} L${p[p.length - 1]}`
}

/** The light on the mountain follows the time of day. */
function light(hour: number): keyof typeof PICTURES {
  return hour < 6 || hour >= 21 ? 'night' : hour < 10 ? 'dawn' : hour < 17 ? 'day' : 'dusk'
}

/** The way up is drawn the first time it shows after the app opens, not on every visit. */
let shown = false

/** A week's camp on the way up. `name` is shown next to it when there is room. */
export interface Camp { at: number; name: string; passed: boolean; now?: boolean; onOpen: () => void }

/** Which camps get their name: this week's first, then from the foot up, never two so close
 *  that they'd touch (a twelve-week plan has more camps than the way up has room for). */
function named(camps: Camp[]): Set<Camp> {
  const y = (c: Camp) => wayTo(c.at).pop()![1]
  const out: Camp[] = []
  for (const c of [...camps.filter((c) => c.now), ...camps.filter((c) => !c.now)]) {
    if (out.every((o) => Math.abs(y(o) - y(c)) >= 26)) out.push(c)
  }
  return new Set(out)
}

const spot = (x: number, y: number) => ({ left: `${(x / W) * 100}%`, top: `${(y / H) * 100}%` })

/** The mountain itself. With `climbed` (0 to 1): the way up to the flag, and the dot at how
 *  far they are. */
export function PeakPicture({ climbed, label, onLabel, camps = [], onFlag, start, top }: {
  climbed?: number
  /** The way up as time instead of the plan: the first day at its foot, the last at its top. */
  start?: string
  top?: string
  /** What the dot stands for ("Workout 5 of 9"), next to it, under "Your plan" (not where the
   *  weeks are on the way up: that's the plan). */
  label?: string | null
  onLabel?: () => void
  camps?: Camp[]
  onFlag?: () => void
}) {
  const [hour] = useState(() => new Date().getHours())
  const [loaded, setLoaded] = useState(false)
  const at = light(hour)
  const way = climbed == null ? null : wayTo(climbed)
  const [x, y] = way ? way[way.length - 1] : [0, 0]
  const names = named(camps)
  const words = <span>{!camps.length && !start && <small><Trans>Your plan</Trans></small>}{label}</span>
  return (
    <div className="peak-picture" data-light={at}>
      <img src={PICTURES[at]} alt="" className={loaded ? 'in' : ''} ref={(el) => { if (el?.complete) setLoaded(true) }} onLoad={() => setLoaded(true)} />
      {way && (
        <svg viewBox={`0 0 ${W} ${H}`} aria-hidden="true">
          <path className="peak-way" d={line(WAY)} />
          <path className="peak-climbed-edge" d={line(way)} pathLength={1} />
          <path className="peak-climbed" d={line(way)} pathLength={1} />
          <path className="peak-flag" d="M193.3 149V126l13 5-13 5" />
          {camps.filter((c) => c.at < 1).map((c, i) => {
            const [cx, cy] = wayTo(c.at).pop()!
            return <circle key={i} className={`peak-camp${c.passed ? ' passed' : ''}`} cx={cx} cy={cy} r={names.has(c) ? 4.5 : 3} />
          })}
          <g className="peak-you">
            <circle cx={x} cy={y} r="13" fillOpacity=".28" />
            <circle cx={x} cy={y} r="7" />
            <circle className="core" cx={x} cy={y} r="4" />
          </g>
        </svg>
      )}
      {[...names].sort((a, b) => a.at - b.at).map((c) => {
        const [cx, cy] = wayTo(c.at).pop()!
        return (
          <button key={c.at} className={`peak-week${c.now ? ' now' : ''}${c.passed ? ' passed' : ''}`} data-testid="ridge-week-mark"
            style={{ right: `${((W - cx - 8) / W) * 100}%`, top: `${(cy / H) * 100}%` }} onClick={c.onOpen}>{c.name}</button>
        )
      })}
      {start && <div className="peak-label edge" style={{ right: `${((W - WAY[0][0] + 12) / W) * 100}%`, top: spot(0, WAY[0][1] - 4).top }}><span>{start}</span></div>}
      {top && <div className="peak-label edge" style={spot(212, 132)}><span>{top}</span></div>}
      {onFlag && <button className="peak-top" data-testid="ridge-flag" style={spot(199, 134)} onClick={onFlag} aria-label={t`The top`} />}
      {label && (onLabel
        ? <button className="peak-label" style={spot(x + 18, y)} onClick={onLabel}>{words}</button>
        : <div className="peak-label" style={spot(x + 18, y)}>{words}</div>)}
    </div>
  )
}

/** How far the sheet under the picture lies over its foot (styles.css, .peak-sheet). */
const SHEET_OVER = 40
/** The room between the phone's clock and the head (styles.css, .peak-head). */
const HEAD_GAP = 8

/** Is the picture what lies under the phone's clock and battery? Their colour follows.
 *  `covered`: something else fills the screen over it (the live workout). */
export function useUnderClock<T extends HTMLElement>(covered = false) {
  const box = useRef<T>(null)
  const [atTop, setAtTop] = useState(true)
  useEffect(() => {
    const el = box.current
    if (!el || typeof IntersectionObserver === 'undefined') return
    // Under the whole strip, not just its last pixels: the sheet that lies over the picture's
    // foot is under the clock well before the picture has left the screen.
    const strip = parseFloat(getComputedStyle(document.querySelector('.app') ?? el, '::before').height) || 0
    const seen = new IntersectionObserver(([e]) => setAtTop(e.isIntersecting), { rootMargin: `-${Math.ceil(strip) + SHEET_OVER}px 100% 0px 100%` })
    seen.observe(el)
    return () => seen.disconnect()
  }, [])
  useEffect(() => {
    if (atTop && !covered) return overPicture()
  }, [atTop, covered])
  return box
}

/** The top of a screen as the mountain: the way up is the plan, the flag its last workout.
 *  The screen's words (`children`) start under the way up and push the picture's foot down
 *  when they run long, so they never cover it. */
export function Peak({ head, covered, draw = false, children, ...picture }: {
  head: ReactNode
  covered?: boolean
  /** Draw the way up even if it already was, since the app opened (a workout just done). */
  draw?: boolean
  children?: ReactNode
} & Parameters<typeof PeakPicture>[0]) {
  const [first] = useState(() => draw || !shown)
  useEffect(() => { shown = true }, [])
  const box = useUnderClock<HTMLElement>(covered)
  // Scrolled as far as the head's own gap: from here its words would run through the clock.
  const [scrolled, setScrolled] = useState(false)
  useEffect(() => {
    const look = () => setScrolled((box.current?.getBoundingClientRect().top ?? 0) < -HEAD_GAP)
    look()
    // Capture: the page scrolls on Today and Plan, a box inside the screen after a workout.
    const how = { capture: true, passive: true }
    window.addEventListener('scroll', look, how)
    return () => window.removeEventListener('scroll', look, how)
  }, [box])
  return (
    <section ref={box} className={`peak${first ? ' first' : ''}${scrolled ? ' scrolled' : ''}`} data-testid="peak">
      <div className="peak-strip" aria-hidden="true" />
      <PeakPicture {...picture} />
      <header className="peak-head">{head}</header>
      <div className="peak-words">{children}</div>
    </section>
  )
}
