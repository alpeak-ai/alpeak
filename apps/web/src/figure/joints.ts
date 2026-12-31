/** What the joints of a real body can do, for the 3D figure. The shoulder turns the whole arm
 *  and the elbow is only a hinge: where the hand is decides how far the elbow bends, but not
 *  every way of getting there is one a shoulder can turn to.
 *
 *  Limits are a supple person's, a little past the usual clinical ranges, since exercises use
 *  the ends of them. */
import { across, add, cross, dot, len, mul, spin, sub, unit, type V3 } from './vec'

/** The way the body faces, as seen from one side of it: `out` is away from the middle. */
export interface Frame { up: V3; front: V3; out: V3 }

const deg = (r: number) => (r * 180) / Math.PI
export const between = (a: V3, b: V3) => deg(Math.acos(Math.max(-1, Math.min(1, dot(unit(a), unit(b))))))

/** How far the upper arm turns in the shoulder, inwards (a little more lifted to the side,
 *  where the shoulder blade helps) and outwards. */
const TURN_IN = 95, TURN_OUT = 115

/** Which way the forearm folds from an upper arm pointing along `u` when it is turned neither
 *  in nor out: ahead with the arm down, up with it out in front, back over the head with it up. */
function rest(u: V3, { up, front, out }: Frame): V3 {
  const f = dot(u, front), h = dot(u, up), o = dot(u, out)
  const ahead = 0.9 * Math.max(0, o) - h, rise = (f < 0 ? f * Math.min(1, Math.max(0, -2 * h)) : f) + 0.3 * Math.max(0, o) + Math.max(0, -o)
  return unit(across(add(add(mul(front, ahead), up, rise), out, -0.6 * Math.max(0, h)), u))
}

/** One arm at one moment. */
export interface Arm { shoulder: V3; elbow: V3; hand: V3; frame: Frame }

/** How bent an elbow has to be to show which way it folds: 0 (straight) to 1. */
const shows = (bent: number) => Math.min(1, Math.max(0, (bent - 8) / 20))

/** How far past what a shoulder and an elbow can do an arm is, in degrees; 0 when it can. */
export function strain({ shoulder, elbow, hand, frame: f }: Arm): number {
  const u = unit(sub(elbow, shoulder)), fore = unit(sub(hand, elbow)), back = -dot(u, f.front), high = dot(u, f.up)
  // Behind the back an arm only goes low down, across the chest only in front of it.
  const past = (x: number, most: number) => Math.max(0, deg(Math.asin(Math.min(1, Math.max(-1, x)))) - most)
  const swing = past(back, 32 + 36 * Math.max(0, -high)) + past(-dot(u, f.out), 15 + 40 * Math.max(0, -back) + 15 * Math.max(0, high))
  const fold = across(fore, u), easy = rest(u, f)
  const inwards = dot(cross(easy, fold), u) * dot(cross(f.up, f.front), f.out) > 0
  const turn = Math.max(0, between(fold, easy) - (inwards ? TURN_IN + 15 * Math.max(0, dot(u, f.out)) : TURN_OUT))
  return swing + turn * shows(between(u, fore))
}

/** The elbow gone `by` round the line from shoulder to hand: every place it can be while the
 *  hand stays where it is. */
const round = ({ shoulder, elbow, hand }: Arm, by: number): V3 => add(shoulder, spin(sub(elbow, shoulder), unit(sub(hand, shoulder)), by))

/** How many places round that line are tried. */
const PLACES = 24
/** How much a steady elbow counts against one that stays where it is drawn. */
const SMOOTH = 8

/** Where the elbow goes all through a loop, from the shoulder: where it is drawn as far as an
 *  arm can do that, and else the smoothest way round that it can. The whole loop is solved
 *  at once, so an elbow never jumps from one side to the other. Null when it can stay as drawn. */
export function elbowPath(arms: Arm[]): V3[] | null {
  if (arms.every((a) => strain(a) < 1)) return null
  // Near where it is drawn, within what the shoulder can do (though it may brush past that
  // on its way through a fast turn, rather than jump), rather low than high, and never in
  // front of the chest when it can go round the outside.
  const spot = (a: Arm, by: number) => {
    const elbow = round(a, by), at = sub(elbow, a.shoulder), past = strain({ ...a, elbow })
    return { at, by, cost: 0.3 * len(sub(elbow, a.elbow)) ** 2 + 5 * past * Math.min(past, 15) + 6 * Math.max(0, dot(at, a.frame.up)) + 30 * Math.max(0, -4 - dot(at, a.frame.out)) }
  }
  const step = (2 * Math.PI) / PLACES, spots = arms.map((a) => Array.from({ length: PLACES }, (_, i) => spot(a, i * step)))
  // The cheapest way through the loop, starting and ending at the same place.
  const through = (from?: number) => {
    let costs = spots[0].map((p, i) => (from === undefined || i === from ? p.cost : Infinity))
    const came = spots.map((here, n) => {
      const before = costs, last = spots[(n || spots.length) - 1]
      if (!n) return []
      const best = here.map((p) => {
        let least = Infinity, k = 0
        for (let i = 0; i < PLACES; i++) {
          const q = last[i].at, c = before[i] + SMOOTH * ((p.at[0] - q[0]) ** 2 + (p.at[1] - q[1]) ** 2 + (p.at[2] - q[2]) ** 2)
          if (c < least) { least = c; k = i }
        }
        return [least + p.cost, k]
      })
      costs = best.map((x) => x[0])
      return best.map((x) => x[1])
    })
    let k = from ?? costs.indexOf(Math.min(...costs))
    const way = [k]
    for (let n = spots.length - 1; n > 0; n--) way.unshift((k = came[n][k]))
    return way
  }
  const middle = spots.length >> 1, free = through()
  spots.push(...spots.splice(0, middle))
  const way = through(free[middle])
  const path = spots.map((s, n) => s[way[n]]), n = path.length
  path.unshift(...path.splice(n - middle, middle))
  // Then finer and finer, so the steps between places don't show.
  const far = (a: V3, b: V3) => SMOOTH * len(sub(a, b)) ** 2
  for (let fine = step / 2; fine > 0.01; fine /= 2) for (let again = 0; again < 3; again++) path.forEach((p, i) => {
    const before = path[(i + n - 1) % n].at, after = path[(i + 1) % n].at
    const all = [p, spot(arms[i], p.by - fine), spot(arms[i], p.by + fine)].map((q) => ({ q, c: q.cost + far(q.at, before) + far(q.at, after) }))
    path[i] = all.reduce((x, y) => (y.c < x.c ? y : x)).q
  })
  return path.map((p) => p.at)
}

/** The elbow turned to the side `way` points to, the hand staying where it is. */
export function elbowTowards({ shoulder, elbow, hand }: Arm, way: V3): V3 {
  const line = unit(sub(hand, shoulder)), arm = sub(elbow, shoulder), side = across(way, line)
  return len(side) < 0.5 ? elbow : add(add(shoulder, line, dot(arm, line)), unit(side), len(across(arm, line)))
}
