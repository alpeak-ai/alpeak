/** Checks that keep every figure physically sensible: run by e2e/figure.spec.ts over every
 *  movement, so a typo in a joint angle can't show someone a broken knee. */
import { DEFAULT_BOX, FLOOR, loopLength, poseAt, solve, turnPoint, type Joint, type Movement, type Pt } from './skeleton'

const norm = (a: number) => ((((a + 180) % 360) + 360) % 360) - 180
const angle = (p: Pt, q: Pt) => (Math.atan2(q[0] - p[0], -(q[1] - p[1])) * 180) / Math.PI

/** Every problem found in one movement, in words; empty when it is fine. */
export function problems(m: Movement): string[] {
  const out = new Set<string>()
  const view = m.view ?? 'side'
  const box = m.box ?? DEFAULT_BOX
  const total = loopLength(m)
  const steps = total > 0 ? 120 : 1
  const first: Partial<Record<Joint, Pt>> = {}
  let worst = 0
  for (let i = 0; i < steps; i++) {
    let s, pose
    try {
      pose = poseAt(m, (total * i) / steps)
      s = solve(pose, view)
    } catch (e) {
      out.add(String(e))
      break
    }
    const { body, short } = s
    worst = Math.max(worst, short)
    for (const [name, p] of Object.entries(body) as [Joint, Pt][]) {
      // Seen from above (`turn`) there is no floor, and the picture is turned.
      if (!m.turn && p[1] > FLOOR + 1) out.add(`${name} goes through the floor`)
      const [x, y] = m.turn ? turnPoint(p, m.turn) : p
      if (x < box[0] || x > box[0] + box[2] || y < box[1] || y > box[1] + box[3]) out.add(`${name} leaves the picture`)
    }
    for (const side of ['N', 'F'] as const) {
      const hip = body[`hip${side}`], knee = body[`knee${side}`], ankle = body[`ankle${side}`]
      const sh = body[`shoulder${side}`], elbow = body[`elbow${side}`], hand = body[`hand${side}`]
      if (view === 'side') {
        // Knees only bend one way: the shin turns back relative to the thigh.
        const flex = norm(angle(knee, ankle) - angle(hip, knee))
        if (!pose[`leg${side}`].out && (flex < -8 || flex > 165)) out.add(`knee ${side} bends the wrong way (${flex.toFixed(0)}°)`)
        // Hips fold forward; backwards, back and hip together only arch so far.
        const arch = norm(angle(knee, hip) - angle(hip, body.neck))
        // Past 160 it is a deep fold forward (a toe touch), measured the long way round.
        if (arch > 50 && arch < 160) out.add(`the back bends backwards (${arch.toFixed(0)}°)`)
      }
      const elbowFlex = Math.abs(norm(angle(sh, elbow) - angle(elbow, hand)))
      if (!pose[`arm${side}`].out && elbowFlex > 165) out.add(`elbow ${side} folds too far`)
      if (view === 'side' && !pose[`arm${side}`].out) {
        // Elbows only bend one way too: the forearm turns toward the front of the upper arm
        // (arm hanging, the hand comes forward). Bent the other way, the elbow juts out
        // in front with the hand folded back under it, which no arm can do.
        const bent = norm(angle(elbow, hand) - angle(sh, elbow))
        if (bent > 12) out.add(`elbow ${side} bends the wrong way`)
      }
    }
    const neck = norm(angle(body.neck, body.head) - angle(body.hip, body.neck))
    if (Math.abs(neck) > 50) out.add('head is turned too far from the body')
    for (const j of m.planted ?? []) {
      const was = first[j]
      if (!was) first[j] = body[j]
      else if (Math.hypot(was[0] - body[j][0], was[1] - body[j][1]) > 1.5) out.add(`${j} should stay put but moves`)
    }
  }
  // A foot that stays down while the body goes on stays where it is on the floor.
  if (m.travel && m.travel.length !== m.frames.length) out.add('travel needs one distance for each frame')
  m.travel?.forEach((by, i) => {
    const from = solve(m.frames[i], view).body, to = solve(m.frames[(i + 1) % m.frames.length], view).body
    const slips = (['N', 'F'] as const).filter((s) => Math.min(from[`toe${s}`][1], to[`toe${s}`][1]) > FLOOR - 6)
      .map((s) => Math.min(...(['ankle', 'toe'] as const).map((p) => Math.abs(to[`${p}${s}`][0] - from[`${p}${s}`][0] + by))))
    if (slips.length && Math.min(...slips) > 3) out.add(`the foot on the floor slides (${Math.min(...slips).toFixed(1)} from frame ${i})`)
  })
  if (worst > 0.6) out.add(`a limb can't reach its target (up to ${worst.toFixed(1)} short)`)
  return [...out]
}
