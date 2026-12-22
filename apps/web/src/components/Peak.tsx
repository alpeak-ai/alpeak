import { useEffect, useRef, useState } from 'react'
import type { ReactNode } from 'react'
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

/** The top of a screen as the mountain: the way up is the plan, the dot is how far they are
 *  (`climbed`, 0 to 1), the flag its last workout. The screen's words (`children`) start under
 *  the dot and push the picture's foot down when they run long, so they never cover it. */
export function Peak({ climbed, label, onLabel, head, covered, children }: {
  climbed: number
  /** What the dot stands for ("Workout 5 of 9"), next to it, under "Your plan". */
  label: string | null
  onLabel: () => void
  head: ReactNode
  /** Something else fills the screen over it (the live workout). */
  covered: boolean
  children?: ReactNode
}) {
  const [hour] = useState(() => new Date().getHours())
  const [first] = useState(() => !shown)
  const [loaded, setLoaded] = useState(false)
  const [atTop, setAtTop] = useState(true)
  const box = useRef<HTMLElement>(null)
  useEffect(() => { shown = true }, [])
  // Is the picture what lies under the phone's clock and battery? Their colour follows.
  useEffect(() => {
    const el = box.current
    if (!el || typeof IntersectionObserver === 'undefined') return
    const seen = new IntersectionObserver(([e]) => setAtTop(e.isIntersecting), { rootMargin: '0px 0px -98% 0px' })
    seen.observe(el)
    return () => seen.disconnect()
  }, [])
  useEffect(() => {
    overPicture(atTop && !covered)
    return () => overPicture(false)
  }, [atTop, covered])

  const way = wayTo(climbed)
  const [x, y] = way[way.length - 1]
  const at = light(hour)
  return (
    <section ref={box} className={`peak${first ? ' first' : ''}`} data-light={at} data-testid="peak">
      <div className="peak-picture">
        <img src={PICTURES[at]} alt="" className={loaded ? 'in' : ''} onLoad={() => setLoaded(true)} />
        <svg viewBox={`0 0 ${W} ${H}`} aria-hidden="true">
          <path className="peak-way" d={line(WAY)} />
          <path className="peak-climbed-edge" d={line(way)} pathLength={1} />
          <path className="peak-climbed" d={line(way)} pathLength={1} />
          <path className="peak-flag" d="M193.3 149V126l13 5-13 5" />
          <g className="peak-you">
            <circle cx={x} cy={y} r="13" fillOpacity=".28" />
            <circle cx={x} cy={y} r="7" />
            <circle className="core" cx={x} cy={y} r="4" />
          </g>
        </svg>
        {label && (
          <button className="peak-label" style={{ left: `${((x + 18) / W) * 100}%`, top: `${(y / H) * 100}%` }} onClick={onLabel}>
            <span><small><Trans>Your plan</Trans></small>{label}</span>
          </button>
        )}
      </div>
      <header className="peak-head">{head}</header>
      <div className="peak-words">{children}</div>
    </section>
  )
}
