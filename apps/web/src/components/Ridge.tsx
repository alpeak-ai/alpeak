import { useMemo } from 'react'
import { t } from '@lingui/core/macro'
import type { Plan } from '../types'
import { planWeeks, weekStart } from '../lib/plan'
import { climbed, effort, toTheTop } from '../lib/climb'

const W = 320
const H = 76
const TOP = 10
const BASE = H - 6
/** With `climb`, where the top stands: the last workout, a little before the right edge. */
const PEAK = W * 0.8
/** The climb is drawn taller than the ridge: it's a mountain, not a strip. */
const CH = 128

/** The plan as a mountain ridge: each week a point, as high as the week is hard. The
 *  lighter week is the dip before the next climb, and the dot is where you are now. A week
 *  tapped on the ridge opens in the list below.
 *
 *  With `climb`, the programme is one climb to its last workout: the dot moves up with the
 *  workouts done (not the calendar) and the flag at the top opens how far it still is
 *  (`onSummit`). */
export function Ridge({ plan, today, onWeek, climb = false, onSummit }: {
  plan: Plan; today: string; onWeek: (ordinal: number) => void; climb?: boolean; onSummit?: () => void
}) {
  const weeks = planWeeks(plan)
  const shape = useMemo(() => {
    // The climb leaves room above its top for the flag and the next climb behind it.
    const T = climb ? 30 : TOP
    const h = climb ? CH : H
    const B = h - 6
    const load = weeks.map(({ week }) => week.sessions.reduce((n, s) => n + s.prescriptions.reduce((m, p) => m + effort(p), 0), 0))
    let all: { x: number; y: number }[]
    let pts: { x: number; y: number }[]
    let step: number
    if (climb) {
      // A climb to the end of the programme: each week takes you higher, harder weeks more
      // than lighter ones, and like a real mountain it gets steeper near the top. The top (and
      // the flag) is the last workout.
      const total = load.reduce((a, b) => a + b, 0) || 1
      const floor = total / weeks.length / 4
      step = PEAK / weeks.length
      const ups = load.map((v) => v || floor)
      const sum = ups.reduce((a, b) => a + b, 0)
      let upTo = 0
      const rise = (f: number) => B - (B - T) * (0.03 + 0.97 * f ** 2.3)
      pts = ups.map((v, i) => {
        upTo += v
        return { x: step * (i + 1), y: rise(upTo / sum) }
      })
      // Rock, not a chart: ledges between the weeks (the same every time for a plan), a
      // sharp top and a broken way down on the far side.
      all = [{ x: 0, y: B }]
      pts.forEach((q, i) => {
        const a = all[all.length - 1]
        const j = (k: number) => [3, -4, 4.5, -2.5][(i + k) % 4]
        all.push({ x: a.x + (q.x - a.x) * 0.3, y: a.y + (q.y - a.y) * 0.45 + j(0) })
        all.push({ x: a.x + (q.x - a.x) * 0.62, y: a.y + (q.y - a.y) * 0.55 + j(1) })
        all.push(q)
      })
      all.push({ x: PEAK + 9, y: T + 20 }, { x: PEAK + 16, y: T + 15 }, { x: PEAK + 34, y: T + 46 }, { x: PEAK + 44, y: T + 42 }, { x: W, y: B - 14 })
    } else {
      const max = Math.max(...load, 1)
      const min = Math.min(...load)
      step = W / weeks.length
      // Heights from 25% to 100% of the box: even a lighter week stays a hill, not a valley floor.
      pts = load.map((v, i) => ({
        x: step * (i + 0.5),
        y: B - (B - T) * (max === min ? 0.75 : 0.25 + 0.75 * ((v - min) / (max - min))),
      }))
      // Start and end at the foot of the ridge, so it reads as a mountain, not a chart.
      all = [{ x: 0, y: B }, ...pts, { x: W, y: B }]
    }
    // Each piece is a cubic from a to b. The ridge keeps flat handles (a soft hill top at every
    // week); the climb uses the slope through its neighbours, so it rises as one smooth line.
    const handles = all.slice(1).map((b, k) => {
      const a = all[k]
      const dx = (b.x - a.x) / 3
      if (!climb) return { a, b, c1: { x: a.x + (b.x - a.x) / 2, y: a.y }, c2: { x: a.x + (b.x - a.x) / 2, y: b.y } }
      const slope = (i: number) => {
        const p = all[Math.max(0, i - 1)]
        const n = all[Math.min(all.length - 1, i + 1)]
        // The top stays a top: flat there.
        return all[i] === pts[pts.length - 1] ? 0 : (n.y - p.y) / (n.x - p.x)
      }
      return { a, b, c1: { x: a.x + dx, y: a.y + slope(k) * dx }, c2: { x: b.x - dx, y: b.y - slope(k + 1) * dx } }
    })
    let d = `M ${all[0].x} ${all[0].y}`
    if (climb) for (const q of all.slice(1)) d += ` L ${q.x.toFixed(1)} ${q.y.toFixed(1)}`
    else for (const h of handles) d += ` C ${h.c1.x} ${h.c1.y}, ${h.c2.x} ${h.c2.y}, ${h.b.x} ${h.b.y}`
    // The line's height at `x` (x grows with t on every piece; found by halving).
    const yAt = (x: number) => {
      if (climb) {
        const k = Math.max(1, all.findIndex((q) => q.x >= x))
        const a = all[k - 1]
        const b = all[k] ?? a
        return b.x === a.x ? b.y : a.y + ((b.y - a.y) * (x - a.x)) / (b.x - a.x)
      }
      const h = handles.find((q) => q.b.x >= x) ?? handles[handles.length - 1]
      const bez = (t: number, p0: number, p1: number, p2: number, p3: number) =>
        (1 - t) ** 3 * p0 + 3 * (1 - t) ** 2 * t * p1 + 3 * (1 - t) * t ** 2 * p2 + t ** 3 * p3
      let lo = 0
      let hi = 1
      for (let n = 0; n < 24; n++) {
        const mid = (lo + hi) / 2
        if (bez(mid, h.a.x, h.c1.x, h.c2.x, h.b.x) < x) lo = mid; else hi = mid
      }
      return bez((lo + hi) / 2, h.a.y, h.c1.y, h.c2.y, h.b.y)
    }
    // Behind the climb: a fainter range for depth, and the next climb (a higher top past the
    // flag) that shows once the last week has started.
    const back = climb
      ? `M 0 ${B - 8} L ${W * 0.14} ${B - 26} L ${W * 0.22} ${B - 18} L ${W * 0.42} ${B - 44} L ${W * 0.52} ${B - 36} L ${W * 0.66} ${T + 52} L ${W * 0.74} ${T + 60} L ${W} ${T + 44} L ${W} ${h} L 0 ${h} Z`
      : ''
    const next = climb
      ? `M ${PEAK + 4} ${h} L ${W - 22} ${T - 24} L ${W - 14} ${T - 18} L ${W + 30} ${h} Z`
      : ''
    // Snow on the top, with a broken edge.
    const line = T + (B - T) * 0.2
    const sx = PEAK
    let snow = `M ${sx - 40} ${line} L ${sx - 40} 0 L ${sx + 30} 0 L ${sx + 30} ${line}`
    for (let x = sx + 30, k = 0; x >= sx - 40; x -= 6, k++) snow += ` L ${x} ${line + (k % 2 ? 5 : -3)}`
    snow += ' Z'
    return { pts, d, step, yAt, back, next, snow, h }
  }, [plan, climb])
  if (weeks.length < 2) return null

  // Where today sits: through the weeks already past, and part way through this one.
  let at = -1
  weeks.forEach(({ week }, i) => {
    const first = week.sessions.map((s) => s.date).sort()[0]
    if (first && weekStart(first) <= today) at = i
  })
  // The next climb shows behind the flag once the last week has started.
  const lastWeek = climb && at === weeks.length - 1
  // Not started yet: at the foot of the ridge, ready to climb.
  const up = climb ? climbed(plan) : 0
  const climbX = Math.min(PEAK, Math.max(6, shape.step * up))
  const now = climb ? { x: climbX, y: shape.yAt(climbX) } : at >= 0 ? shape.pts[at] : { x: 6, y: BASE }
  const doneX = climb ? (up > 0 ? climbX : 0) : at >= 0 ? now.x : 0
  const summit = climb ? shape.pts[shape.pts.length - 1] : shape.pts.reduce((a, b) => (b.y < a.y ? b : a))
  const top = climb ? toTheTop(plan) : null
  const id = `ridge-${plan.id}`

  return (
    <figure className={`ridge${climb ? ' climb' : ''}`} data-testid="ridge">
      <svg viewBox={`0 0 ${W} ${shape.h}`} preserveAspectRatio="none" role="img"
        aria-label={t`Your plan as a climb: week ${Math.max(at + 1, 1)} of ${weeks.length}`}>
        <defs>
          <linearGradient id={`${id}-fill`} x1="0" y1="0" x2="0" y2="1">
            <stop offset="0" stopColor="var(--accent)" stopOpacity=".32" />
            <stop offset="1" stopColor="var(--accent)" stopOpacity=".04" />
          </linearGradient>
          <clipPath id={`${id}-done`}><rect x="0" y="0" width={doneX} height={shape.h} /></clipPath>
        </defs>
        {climb && <path className="ridge-back" d={shape.back} />}
        {climb && lastWeek && <path className="ridge-next" data-testid="ridge-next" d={shape.next} />}
        <path className="ridge-land" d={`${shape.d} L ${W} ${shape.h} L 0 ${shape.h} Z`} fill={`url(#${id}-fill)`} />
        {climb && (
          <>
            <clipPath id={`${id}-snow`}><path d={`${shape.d} L ${W} ${shape.h} L 0 ${shape.h} Z`} /></clipPath>
            <path className="ridge-snow" d={shape.snow} clipPath={`url(#${id}-snow)`} />
          </>
        )}
        <path className="ridge-line ahead" d={shape.d} />
        <path className="ridge-line climbed" d={shape.d} clipPath={`url(#${id}-done)`} />
        <path className={`ridge-flag${top ? (top.reached ? ' reached' : ' open') : ''}`} d={`M ${summit.x} ${summit.y - 2} V ${summit.y - 14} l 8 3 l -8 3`} />
        {shape.pts.map((_, i) => (
          <rect key={i} className="ridge-hit" x={shape.step * i} y={0} width={shape.step} height={shape.h}
            onClick={() => onWeek(weeks[i].ordinal)} />
        ))}
      </svg>
      {climb && onSummit && (
        <button className="ridge-flag-btn" data-testid="ridge-flag" onClick={onSummit} aria-label={t`The top`}
          style={{ left: `${(summit.x / W) * 100}%`, top: `${summit.y - 8}px` }} />
      )}
      <span className="ridge-you" style={{ left: `${(now.x / W) * 100}%`, top: `${now.y}px` }} aria-hidden="true" />
      <figcaption className="ridge-weeks" style={climb ? { paddingRight: `${((W - PEAK) / W) * 100}%` } : undefined}>
        {weeks.map(({ week, ordinal }, i) => (
          <button key={ordinal} className={`${i === at ? 'now' : ''}${week.is_deload ? ' light' : ''}`}
            onClick={() => onWeek(ordinal)} aria-label={week.is_deload ? t`Week ${i + 1}, lighter week` : t`Week ${i + 1}`}>
            {i + 1}
          </button>
        ))}
      </figcaption>
    </figure>
  )
}
