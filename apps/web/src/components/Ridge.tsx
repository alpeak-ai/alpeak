import { useMemo } from 'react'
import { t } from '@lingui/core/macro'
import type { Plan, Prescription } from '../types'
import { planWeeks, weekStart } from '../lib/plan'

/** How hard a lift is that week: its sets, a little more for each rep less left in the
 *  tank. Only the shape matters (the ridge is drawn relative to the plan's hardest week). */
function effort(p: Prescription): number {
  const rir = p.intensity_type === 'rir' && p.intensity_value != null ? Math.max(0, Math.min(5, p.intensity_value)) : 2
  return p.sets * (1 + 0.12 * (4 - rir))
}

const W = 320
const H = 76
const TOP = 10
const BASE = H - 6

/** The plan as a mountain ridge: each week a point, as high as the week is hard. The
 *  lighter week is the dip before the next climb, and the dot is where you are now. A week
 *  tapped on the ridge opens in the list below. */
export function Ridge({ plan, today, onWeek }: { plan: Plan; today: string; onWeek: (ordinal: number) => void }) {
  const weeks = planWeeks(plan)
  const shape = useMemo(() => {
    const load = weeks.map(({ week }) => week.sessions.reduce((n, s) => n + s.prescriptions.reduce((m, p) => m + effort(p), 0), 0))
    const max = Math.max(...load, 1)
    const min = Math.min(...load)
    const step = W / weeks.length
    // Heights from 25% to 100% of the box: even a lighter week stays a hill, not a valley floor.
    const pts = load.map((v, i) => ({
      x: step * (i + 0.5),
      y: BASE - (BASE - TOP) * (max === min ? 0.75 : 0.25 + 0.75 * ((v - min) / (max - min))),
    }))
    // Start and end at the foot of the ridge, so it reads as a mountain, not a chart.
    const all = [{ x: 0, y: BASE }, ...pts, { x: W, y: BASE }]
    let d = `M ${all[0].x} ${all[0].y}`
    for (let i = 1; i < all.length; i++) {
      const a = all[i - 1]
      const b = all[i]
      const mx = (a.x + b.x) / 2
      d += ` C ${mx} ${a.y}, ${mx} ${b.y}, ${b.x} ${b.y}`
    }
    return { pts, d, step }
  }, [plan])
  if (weeks.length < 2) return null

  // Where today sits: through the weeks already past, and part way through this one.
  let at = -1
  weeks.forEach(({ week }, i) => {
    const first = week.sessions.map((s) => s.date).sort()[0]
    if (first && weekStart(first) <= today) at = i
  })
  // Not started yet: at the foot of the ridge, ready to climb.
  const now = at >= 0 ? shape.pts[at] : { x: 6, y: BASE }
  const doneX = at >= 0 ? now.x : 0
  const summit = shape.pts.reduce((a, b) => (b.y < a.y ? b : a))
  const id = `ridge-${plan.id}`

  return (
    <figure className="ridge" data-testid="ridge">
      <svg viewBox={`0 0 ${W} ${H}`} preserveAspectRatio="none" role="img"
        aria-label={t`Your plan as a climb: week ${Math.max(at + 1, 1)} of ${weeks.length}`}>
        <defs>
          <linearGradient id={`${id}-fill`} x1="0" y1="0" x2="0" y2="1">
            <stop offset="0" stopColor="var(--accent)" stopOpacity=".32" />
            <stop offset="1" stopColor="var(--accent)" stopOpacity=".04" />
          </linearGradient>
          <clipPath id={`${id}-done`}><rect x="0" y="0" width={doneX} height={H} /></clipPath>
        </defs>
        <path className="ridge-land" d={`${shape.d} L ${W} ${H} L 0 ${H} Z`} fill={`url(#${id}-fill)`} />
        <path className="ridge-line ahead" d={shape.d} />
        <path className="ridge-line climbed" d={shape.d} clipPath={`url(#${id}-done)`} />
        <path className="ridge-flag" d={`M ${summit.x} ${summit.y - 2} V ${summit.y - 14} l 8 3 l -8 3`} />
        {shape.pts.map((_, i) => (
          <rect key={i} className="ridge-hit" x={shape.step * i} y={0} width={shape.step} height={H}
            onClick={() => onWeek(weeks[i].ordinal)} />
        ))}
      </svg>
      <span className="ridge-you" style={{ left: `${(now.x / W) * 100}%`, top: `${(now.y / H) * 76}px` }} aria-hidden="true" />
      <figcaption className="ridge-weeks">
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
