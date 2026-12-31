/** From the drawn movements (flat, seen from the side or the front) to a body in space.
 *
 *  Space: x is where the body faces, y is up from the floor, z is the body's right (the near
 *  side, N, of a side view). A side view gives x and y of every joint and a front view gives
 *  y and z; a movement with a second angle gives all three. What a single view can't say
 *  (how far apart the hands are, how wide the elbows go) comes from what is held and the
 *  usual way to do it. Every limb is then bent to its real length, so nothing stretches. */
import { FLOOR, LEN, angleOf, loopLength, playhead, poseAt, solve, type Body, type Joint, type Movement, type Palm, type Pose, type Pt } from './skeleton'
import { elbowPath, elbowTowards, type Arm } from './joints'
import { across, add, cross, dot, len, mid, mul, spin, sub, unit, type V3 } from './vec'

export type Side = 'N' | 'F'
export const SIDES: readonly Side[] = ['N', 'F']
export const sign = (s: Side) => (s === 'N' ? 1 : -1)

/** The body in space: its joints, and which way the torso faces. */
export interface Body3 {
  j: Record<Joint, V3>
  up: V3
  front: V3
  right: V3
  /** Up the pelvis. The chest tilts further when the body bends sideways: the spine curves
   *  from this to `up`. */
  low: V3
  /** Which way each thumb points: along what the hand holds. */
  thumb: Record<Side, V3>
  /** Which way each hand points: on from the forearm, unless the wrist is bent. */
  hand: Record<Side, V3>
  /** Which way the face looks. */
  face: V3
  /** How far empty hands are closed, 0 to 1. */
  grasp: number
  /** Where the loop is, 0 to 1. */
  share: number
  /** How far a jar's lid is turned, in radians. */
  lid: number
}
type Limbs = Pick<Body3, 'j' | 'up' | 'front' | 'right' | 'low'>

/** From the wrist to the middle of what the hand holds. */
export const HAND = 5
/** How big a weight plate held in the hands is, from its middle to its edge. */
export const PLATE = 11
/** Which way the palm of a closed hand faces. */
export const inside = (thumb: V3, hand: V3, s: Side) => mul(cross(thumb, hand), sign(s))

/** Middle of the front-view drawing, left to right. */
const MIDDLE = 130
const SHOULDER = 15.5
const HIP = 8
const ARM = LEN.upper + LEN.fore - 0.4

/** What doesn't change while the movement plays: how wide the hands and feet are. */
export interface Lift {
  movement: Movement
  second?: Movement
  /** Both arms do the same thing (seen from the side they cover each other). */
  together: boolean
  legsTogether: boolean
  /** Two hands on one thing (a goblet hold, a rope, a medicine ball). */
  oneInTwo: boolean
  /** Hands on one straight bar (barbell, cable bar, pull-up bar). */
  onBar: boolean
  /** On some frame the bar lies on the upper back. */
  backBar: boolean
  grip: number
  flare: number
  stance: number
  /** The far arm rests on the hip: a one-armed exercise. */
  oneArm: boolean
  /** How a barbell lies: across the body, along it (held between the legs or at one side), or
   *  with its far end on the floor (landmine and T-bar work). */
  bar: 'across' | 'along' | 'behind' | 'ahead' | null
  /** What a flat drawing leaves out or can't tell apart. */
  extra: 'trap bar' | 'ab wheel' | 'big ball' | 'dip bars' | 'bike' | null
  /** Where each elbow goes through the loop, from its shoulder (ahead, up and to the right of
   *  the body), when an arm can't bend the way the flat drawing has it. */
  elbows?: Partial<Record<Side, V3[]>>
  /** Lying or propped on one side: the chest faces the viewer, not the floor. */
  onSide: boolean
  /** A dumbbell or kettlebell in each hand. */
  pair: boolean
  /** Hands closed all the way through: around what they hold (a machine's handles aren't drawn), or to punch. */
  fists: boolean
  /** Which way the palms are turned all the way through; null where it makes no difference. */
  palms: Record<Side, Palm> | null
  /** The long bar of a pulldown machine. */
  longBar: boolean
  /** Empty or not, this hand stays at the hip all through. A hand that only swings past isn't on it. */
  onHips: Record<Side, boolean>
  /** Hanging from a bar, feet off the floor. */
  hangs: boolean
}

/** How the hands hold on, from the exercise's name. The words on the how-to come from
 *  packages/exercise-db/grips.py; a test checks that the two say the same. */
export function palmOf(id: string, onBar: boolean): Palm | null {
  if (id === 'around_the_worlds') return 'open'
  if (/pull_apart|back_flyes_with_bands/.test(id)) return 'down'
  if (/fly(?!wheel)|iron_cross|crossover|rear_delt_raise|rear_lateral/.test(id)) return 'fly'
  if (/lateral(?!s_to)|scaption|pulley_deltoid_raise/.test(id)) return 'raise'
  if (/hammer|palms?_in(_|$)|facing_in|neutral|v_bar_pull|rope|straps|suspended|side_deadlift|sled_row|face_pull|(seated|elevated)_cable_rows?$|pulley_rows|dual_pulley_row|dumbbell_row|db_row|dumbbell_incline_row|kickback|trap_bar|close_grip_dumbbell_press|(kneeling|low)_cable_triceps/.test(id)) return 'neutral'
  if (/dumbbell/.test(id) && /shrug|tricep/.test(id) && !/pronated|supinated/.test(id) || id === 'middle_back_shrug') return 'neutral'
  if (/chin_up|chins|gorilla_chin|underhand|reverse_grip|reverse_triceps|supinated|palms_up_(?!barbell_behind)|palm_up|finger_curl/.test(id)) return id === 'side_to_side_chins' ? 'over' : 'under'
  if (/curl/.test(id) && !/reverse|palms_down|leg_curl|hamstring/.test(id)) return /behind_the_back/.test(id) ? 'over' : 'under'
  return onBar || /press(?!_sit)|raise|pulldown|curl|pronated|upright|high_pulley_row|cable_(deadlift|shrug)|dumbbell_deadlift|dumbbell_clean/.test(id) ? 'over' : null
}

export const smooth = (a: number, b: number, x: number) => { const t = Math.min(1, Math.max(0, (x - a) / (b - a))); return t * t * (3 - 2 * t) }
const near = (a: Pt, b: Pt, d: number) => Math.hypot(a[0] - b[0], a[1] - b[1]) < d

/** Times that cover the whole loop. */
export const samples = (m: Movement, n = 16) => Array.from({ length: n }, (_, i) => (loopLength(m) * i) / n)

export function lift(id: string, movement: Movement, second?: Movement): Lift {
  const view = movement.view ?? 'side'
  const flat = samples(movement).map((t) => solve(poseAt(movement, t), view).body)
  const together = view === 'side' && flat.every((b) => near(b.handN, b.handF, 3))
  const legsTogether = view === 'side' && flat.every((b) => near(b.ankleN, b.ankleF, 3))
  const props = movement.props ?? []
  const held = props.filter((p) => 'hand' in p)
  const has = (kind: string) => held.some((p) => p.kind === kind)
  const bar = props.find((p) => p.kind === 'bar')
  const hanging = !!bar && bar.kind === 'bar' && flat.every((b) => near(b.handN, bar.at, 7))
  const cable = held.find((p) => p.kind === 'cable')
  // A cable for each hand: two handles, no bar between them.
  const twoCables = held.filter((p) => p.kind === 'cable').length > 1
  // Side-on to the cable, both hands are on its one small handle.
  const sideOn = cable?.kind === 'cable' && !!cable.aside
  const oneArm = together && /one_arm|single_arm|dumbbell_wrist_curl_over/.test(id)
  const barbell = has('barbell') || (view === 'front' && /barbell|smith_machine/.test(id) && !/one_arm/.test(id)) || /long_bar_row/.test(id)
  const meeting = view === 'front' && held.length === 1 && flat.every((b) => near(b.handN, b.handF, 24))
  // A jar or a rolled towel is held close, one hand next to the other.
  const close = has('jar') || /russian_twist/.test(id) && !held.length || (has('towel') && together)
  const single = !oneArm && (held.length === 1 || !!cable)
  const oneInTwo = meeting || together && single && (
    sideOn || /landmine/.test(id) ||
    has('ball') || (has('dumbbell') && /goblet|pullover|plie|vertical_swing|seated_triceps_press|circus_bell/.test(id))
    || (has('kettlebell') && /goblet|kettlebell_swing|two_arm_kettlebell_row|overhead_triceps|figure_8|between_the_legs/.test(id) && !/one_arm/.test(id))
    || (has('handle') && /plate|svend|sledgehammer|(^|_)t_bar_|long_bar|v_bar|pull_through|seated_cable_row|rowing_machine/.test(id))
    || (has('cable') && !has('handle')) || /rope|close_grip|crunch/.test(id) && !!cable)
  const onBar = barbell || hanging || has('roller') || (!!cable && !sideOn && !twoCables && has('handle') && together && !/one_arm|single_arm|rope/.test(id))
  let grip = 19
  if (oneArm) grip = 17
  else if (movement.crossed) grip = -13
  else if (close) grip = has('jar') ? 6 : has('towel') ? 11 : 3
  else if (oneInTwo) grip = has('ball') ? 10 : /plate/.test(id) ? 12 : 5
  // Forearms resting on the thighs, or close together on a bench.
  else if (/wrist_curl/.test(id) && !/standing/.test(id)) grip = 13
  else if (/spell_caster/.test(id)) grip = 11
  else if (/chin_up/.test(id)) grip = 16
  else if (/close_grip|narrow(?!_stance)|v_bar|chin_(?!to)|chins/.test(id)) grip = 10
  else if (/wide|snatch|overhead_squat|full_range/.test(id) && !/wide_stance/.test(id)) grip = hanging || cable ? 41 : 36
  else if (has('barbell')) grip = /curl/.test(id) ? 18 : /thrust|bridge/.test(id) ? 24 : /sumo/.test(id) ? 9 : 23
  else if (hanging) grip = 23
  else if (/pulldown/.test(id) && !/straight|triceps|pushdown/.test(id)) grip = 28
  else if (/pushdown|cable_curl/.test(id)) grip = 11
  else if (has('handle') && !cable) grip = 21
  // A bar across the back is held wide.
  if (barbell && !oneArm && movement.frames.every((f) => f.armN.out) && flat.every((b) => b.handN[0] < b.neck[0] + 4)) grip = Math.max(grip, 31)
  // Hands on the floor or a wall stay there: as wide as both arms can reach all the way
  // through. On a bar they keep their width, and the bar comes closer instead (`fromSide`).
  if (together && !onBar) {
    const room = Math.min(...flat.map((b) => ARM ** 2 - (b.handN[0] - b.shoulderN[0]) ** 2 - (b.handN[1] - b.shoulderN[1] - 2) ** 2))
    grip = Math.min(grip, SHOULDER + Math.sqrt(Math.max(0, room)))
  }
  const pressing = movement.work.includes('upperArms') && (has('barbell') || has('dumbbell') || has('kettlebell') || has('handle'))
  const flare = /neutral|hammer|palms?_in|palms_facing|close_grip|curl|kickback|tate/.test(id) ? 0.15 : hanging || /pulldown/.test(id) ? 0.9 : pressing ? 0.75 : /row/.test(id) ? 0.3 : 0.45
  const deep = flat.some((b) => b.hip[1] > 128) && flat.some((b) => b.hip[1] < 95)
  const stance = /sumo|plie|wide_stance/.test(id) ? 27 : legsTogether ? (deep ? 15 : /wrist_curl/.test(id) ? 13 : 10) : 8
  const palm = oneInTwo && !cable && !/one_arm/.test(id) ? null : palmOf(id, onBar)
  const backBar = onBar && view === 'side' && movement.frames.some((f) => {
    if (!f.armN.out) return false
    const { hip, neck, handN } = solve(f).body, up = unit([neck[0] - hip[0], neck[1] - hip[1], 0]), at: V3 = [handN[0] - hip[0], handN[1] - hip[1], 0]
    return dot(at, up) > 40 && dot(at, [-up[1], up[0], 0]) < 2
  })
  const extra: Lift['extra'] = id === 'stationary_bike' ? 'bike' : id === 'trap_bar_deadlift' ? 'trap bar' : id === 'ab_roller' ? 'ab wheel' : /ball|downward_facing_balance/.test(id) ? 'big ball' : /dip|parallel_bars/.test(id) && !/bench|machine/.test(id) ? 'dip bars' : null
  const onHips = (s: Side) => !onBar && !oneInTwo && flat.every((b) => {
    const hand = b[`hand${s}`], up = angleOf(b.hip, b.neck) * Math.PI / 180, x = hand[0] - b.hip[0], y = b.hip[1] - hand[1]
    const u = x * Math.sin(up) + y * Math.cos(up)
    return u > -4 && u < 44 && Math.abs(x * Math.cos(up) - y * Math.sin(up)) < 9
  })
  const l: Lift = {
    onHips: { N: onHips('N'), F: onHips('F') },
    movement, second, legsTogether, oneInTwo, onBar, backBar, grip, flare, stance, oneArm,
    together: together && !oneArm,
    bar: !barbell || id === 'ab_roller' ? null : /jefferson|side_deadlift/.test(id) ? 'along' : /long_bar|(^|_)t_bar_/.test(id) ? 'behind' : /jammer|landmine/.test(id) ? 'ahead' : 'across',
    extra,
    fists: !!bar || barbell || held.length > 0 || extra === 'bike' || extra === 'dip bars' || /russian_twist|punch|boxing|leg_press|leg_extension|leg_curl|machine/.test(id),
    pair: held.filter((p) => p.kind === 'dumbbell' || p.kind === 'kettlebell').length === 2,
    palms: id === 'mixed_grip_chin' ? { N: 'under', F: 'over' } : palm && { N: palm, F: palm },
    longBar: !!cable && onBar && /pulldown/.test(id) && !/straight|v_bar/.test(id),
    hangs: hanging && flat.every((b) => Math.max(b.ankleN[1], b.ankleF[1]) < FLOOR - 6),
    onSide: /^side_(plank|bridge|lying_clam)$/.test(id),
  }
  const seconds = loopLength(movement), n = Math.max(1, Math.round(seconds * 30))
  const times = Array.from({ length: n }, (_, i) => (seconds * i) / n), limbs = times.map((t) => limbsAt(l, t))
  l.elbows = Object.fromEntries(SIDES.map((s) => [s, elbowPath(limbs.map((b) => armOf(b, s)))
    ?.map((v, i): V3 => [dot(v, limbs[i].front), dot(v, limbs[i].up), dot(v, limbs[i].right)])]))
  return l
}

export const armOf = ({ j, up, front, right }: Limbs, s: Side): Arm =>
  ({ shoulder: j[`shoulder${s}`], elbow: j[`elbow${s}`], hand: j[`hand${s}`], frame: { up, front, out: mul(right, sign(s)) } })

/** Two-joint reach in space, the middle joint pushed toward `pole`. */
function bend(base: V3, to: V3, l1: number, l2: number, pole: V3): { middle: V3; end: V3 } {
  const line = sub(to, base)
  const dist = len(line)
  const d = Math.min(Math.max(dist, Math.abs(l1 - l2) + 6), l1 + l2 - 0.05)
  const dir = dist > 0.01 ? unit(line) : ([0, -1, 0] as V3)
  const along = (l1 * l1 + d * d - l2 * l2) / (2 * d)
  const off = Math.sqrt(Math.max(0, l1 * l1 - along * along))
  let side = across(pole, dir)
  if (len(side) < 1e-3) side = across([0.3, -0.2, 0.5], dir)
  return { middle: add(add(base, dir, along), unit(side), off), end: add(base, dir, d) }
}

const depth = (l: Pose['armN'], i: 0 | 1, full: number) => ('a' in l && l.s ? full * Math.sqrt(Math.max(0, 1 - l.s[i] ** 2)) : 0)

/** The joints as they are drawn, `t` seconds into the loop. */
function limbsAt(l: Lift, t: number): Limbs {
  const front = l.movement.view === 'front', pose = poseAt(l.movement, t), b = solve(pose, front ? 'front' : 'side').body
  return front ? fromFront(l, pose, b) : fromSide(l, pose, b, l.second ? solve(poseAt(l.second, t), 'front').body : null)
}

/** The body `t` seconds into the loop. */
export function bodyAt(l: Lift, t: number): Body3 {
  const m = l.movement, total = loopLength(m)
  const { i, k } = playhead(m, t), n = m.frames.length, bends = m.wrists
  const now = (by?: number[]) => (by ? by[i] + (by[(i + 1) % n] - by[i]) * k : 0)
  const still = limbsAt(l, t)
  for (const s of SIDES) {
    // Between the two nearest moments worked out.
    const path = l.elbows?.[s]
    if (!path) continue
    const at = total ? ((((t % total) + total) % total) / total) * path.length : 0, n = Math.floor(at)
    const [f, u, r] = mid(path[n % path.length], path[(n + 1) % path.length], at - n)
    still.j[`elbow${s}`] = elbowTowards(armOf(still, s), add(add(mul(still.front, f), still.up, u), still.right, r))
  }
  const chest = now(m.turns?.chest) * Math.PI / 180
  const body = chest ? turned(still, chest) : still
  const out: Body3 = { ...body, thumb: { N: thumb(l, t, body, 'N'), F: thumb(l, t, body, 'F') }, hand: { N: fore(body, 'N'), F: fore(body, 'F') }, face: spin(body.front, body.up, now(m.turns?.head) * Math.PI / 180), grasp: now(m.grasp), share: (i + k) / n, lid: now(m.turns?.lid) * Math.PI / 180 }
  if (m.turns?.lid) openJar(out)
  if (m.turns?.wheel) steer(out, now(m.turns.wheel) * Math.PI / 180)
  if (bends) for (const s of SIDES) {
    const a = (bends[i] + (bends[(i + 1) % n] - bends[i]) * k) * (m.roll && s === 'F' ? -1 : 1) * Math.PI / 180
    const straight = out.hand[s], bent = add(mul(straight, Math.cos(a)), inside(out.thumb[s], straight, s), Math.sin(a))
    out.hand[s] = bent
    if (!m.roll) out.j[`hand${s}`] = add(add(out.j[`hand${s}`], straight, -HAND), bent, HAND)
  }
  return out
}
/** The near hand lies on the lid and goes round with it; the far one holds the jar, whose
 *  middle stays where the hands were drawn. */
function openJar({ j, hand, thumb, up, lid }: Body3) {
  const jar = mid(j.handN, j.handF)
  const hold = (s: Side, at: V3, reach: V3, along: V3) => {
    const arm = bend(j[`shoulder${s}`], add(at, reach, -HAND), LEN.upper, LEN.fore - HAND, sub(j[`elbow${s}`], mid(j[`shoulder${s}`], at)))
    j[`elbow${s}`] = arm.middle; j[`hand${s}`] = add(arm.end, reach, HAND)
    hand[s] = reach; thumb[s] = along
  }
  const over = spin(unit([1, 0, -0.7]), up, lid)
  // Turned open, the lid comes up a little.
  hold('N', add(jar, up, 10 - 2 * lid), over, cross(up, over))
  hold('F', add(jar, [0, -3, -7.5]), unit([1, 0, 0.1]), up)
}
/** Both hands go round the middle of the plate they hold, at its edge. */
function steer({ j, hand, front, right }: Body3, by: number) {
  const plate = mid(j.handN, j.handF)
  for (const s of SIDES) {
    const at = add(plate, spin(mul(right, sign(s)), front, by), PLATE)
    const arm = bend(j[`shoulder${s}`], add(at, front, -HAND), LEN.upper, LEN.fore - HAND, [0, -1, 0])
    j[`elbow${s}`] = arm.middle; j[`hand${s}`] = add(arm.end, front, HAND)
    hand[s] = front
  }
}
const fore = ({ j }: Limbs, s: Side) => unit(sub(j[`hand${s}`], j[`elbow${s}`]))

/** The chest turned over still hips: shoulders and arms go round, the legs stay. */
function turned({ j, up, front, right, low }: Limbs, by: number): Limbs {
  const about = (p: V3) => add(j.hip, spin(sub(p, j.hip), up, by))
  const at = { ...j, neck: about(j.neck), head: about(j.head) }
  for (const s of SIDES) for (const k of ['shoulder', 'elbow', 'hand'] as const) at[`${k}${s}`] = about(j[`${k}${s}`])
  return { j: at, up, front: spin(front, up, by), right: spin(right, up, by), low }
}

/** Which way a thumb points: along the bar or handle, square to the forearm. */
function thumb(l: Lift, t: number, body: Limbs, s: Side): V3 {
  const { up, front, right } = body, g = sign(s), reach = fore(body, s)
  const at = (p: Palm): V3 => unit(
    p === 'down' || p === 'open' ? cross(mul(reach, g), p === 'open' ? front : mul(up, -1))
    : p === 'neutral' ? cross(right, reach)
    : across(p === 'fly' ? up : p === 'raise' ? front : mul(right, p === 'over' ? -g : g), reach))
  const turning = l.movement.palms
  if (turning) {
    const { i, k } = playhead(l.movement, t), from = turning[i], to = turning[(i + 1) % turning.length]
    // Half a turn goes by way of the palms facing each other, as a forearm does.
    const half = from !== to && [from, to].every((p) => p === 'over' || p === 'under')
    const [a, b, x] = !half ? [from, to, k] : k < 0.5 ? [from, 'neutral' as const, k * 2] : ['neutral' as const, to, k * 2 - 1]
    return unit(mid(at(a), at(b), x))
  }
  if (l.palms) return at(l.palms[s])
  // Thumbs point ahead with the arms down, and to each other as they come up.
  const turned = smooth(-0.6, 0.25, reach[1])
  return unit(across(add(mul(front, 1 - turned), right, -g * turned + 0.02), reach))
}

function fromSide(l: Lift, pose: Pose, b: Body, other: Body | null): Limbs {
  const wide = (k: Joint) => (other ? MIDDLE - other[k][0] : null)
  // How far below the shoulder's height a hand this wide can still hold on: the arm goes out
  // to the side too. Hanging, the body comes up to a bar that stays where it is.
  const room = Math.sqrt(ARM ** 2 - Math.max(0, Math.abs(wide('handN') ?? l.grip) - SHOULDER) ** 2)
  const far = Math.hypot(b.handN[0] - b.shoulderN[0], b.handN[1] - b.shoulderN[1] - 3.5)
  const rise = l.hangs ? Math.max(0, far - room) : 0
  const at = (p: Pt, z: number): V3 => [p[0] - MIDDLE, FLOOR - p[1] + rise, z]
  const j = {} as Record<Joint, V3>
  j.hip = at(b.hip, 0); j.neck = at(b.neck, 0); j.head = at(b.head, 0)
  const trunk = unit(sub(j.neck, j.hip)), f: Omit<Limbs, 'j'> = { up: trunk, front: [trunk[1], -trunk[0], 0], right: [0, 0, 1], low: trunk }
  if (l.onSide) return onSide(j, b, f.up)
  const [lifted, ahead] = pose.shoulders ?? [0, 0]
  for (const s of SIDES) {
    const g = sign(s)
    j[`hip${s}`] = add(j.hip, f.right, HIP * g)
    let sh = (j[`shoulder${s}`] = add(add(add(j.neck, f.up, lifted - 3.5), f.front, ahead), f.right, SHOULDER * g))
    const footZ = wide(`ankle${s}`) ?? l.stance * g
    const ankle = at(b[`ankle${s}`], footZ)
    // Knees go where they are drawn, over the feet rather than straight ahead.
    const kneeDrawn = at(b[`knee${s}`], (footZ + HIP * g) / 2)
    const legLine = mid(j[`hip${s}`], ankle, LEN.thigh / (LEN.thigh + LEN.shin))
    const leg = bend(j[`hip${s}`], ankle, LEN.thigh, LEN.shin, add(sub(kneeDrawn, legLine), f.right, g * (l.stance > 20 ? 14 : 2)))
    j[`knee${s}`] = leg.middle; j[`ankle${s}`] = leg.end
    const toe = sub(at(b[`toe${s}`], 0), at(b[`ankle${s}`], 0))
    j[`toe${s}`] = add(leg.end, unit(add(toe, [0, 0, 1], g * (l.stance > 20 ? 8 : l.stance > 12 ? 4 : 1.5))), LEN.foot)

    const arm = pose[`arm${s}`]
    let flatHand = add(at(b[`hand${s}`], 0), [0, 1, 0], -rise)
    if (l.onBar && l.together) {
      const from: V3 = [sh[0], sh[1], 0], line = sub(flatHand, from)
      if (len(line) > room) flatHand = add(from, unit(line), room)
    }
    const u = dot(sub(flatHand, j.hip), f.up), v = dot(sub(flatHand, j.hip), f.front)
    const behindHead = arm.out && u > 52 && u < 74 && v < 6 && !l.onBar
    const onHips = l.onHips[s]
    let z = wide(`hand${s}`)
    if (z === null) {
      const reach = Math.sqrt(Math.max(0, ARM ** 2 - (flatHand[0] - sh[0]) ** 2 - (flatHand[1] - sh[1]) ** 2))
      z = g * Math.min(behindHead ? 8 : onHips ? Math.max(l.grip, 15) : l.together || l.onBar ? l.grip : 18, SHOULDER + reach)
    }
    let hand: V3 = [flatHand[0], flatHand[1], z]
    // A bar on the back or the front of the shoulders lies on them (flat drawings leave it
    // hovering nearby, because the arms can't be drawn turned out). Drawn at a point, it's
    // only passing by.
    if (arm.out && l.onBar && 'a' in arm) {
      const behind = l.backBar && v < 2
      const rest = add(add(j.neck, f.up, behind ? -3 : -1), f.front, behind ? -8.5 : 9)
      const gap = Math.hypot(rest[0] - hand[0], rest[1] - hand[1])
      const by = Math.min(1, Math.max(0, (34 - gap) / 14))
      hand = [hand[0] + (rest[0] - hand[0]) * by, hand[1] + (rest[1] - hand[1]) * by, z]
      // The shoulders come forward under a bar in front, or the elbows would have to cross.
      if (!behind) sh = j[`shoulder${s}`] = add(sh, f.front, 11 * by)
    }
    const elbowDrawn = at(b[`elbow${s}`], 0)
    if (l.oneArm && s === 'F') {
      const rest = add(add(add(j.hip, f.up, 9), f.front, 3), f.right, -14.5)
      // Lying on the back, the elbow lies out to the side, not down through the floor.
      const a = bend(sh, rest, LEN.upper, LEN.fore, add(mul(f.front, f.front[1] > 0.5 ? 6 : -14), f.right, -22))
      j.elbowF = a.middle; j.handF = a.end
      continue
    }
    const line = mid([sh[0], sh[1], 0], flatHand, 0.48)
    const drawn = sub(elbowDrawn, line)
    const eZ = wide(`elbow${s}`)
    const out = eZ !== null ? (eZ - sh[2]) : g * (arm.out ? (behindHead ? 30 : 12) : Math.max(len(drawn), 3) * (onHips ? 1.2 : l.flare))
    const a = bend(sh, hand, LEN.upper, LEN.fore, add(drawn, [0, 0, 1], out))
    j[`elbow${s}`] = a.middle; j[`hand${s}`] = a.end
  }
  return { j, ...f }
}

/** Propped on one side: one shoulder and hip above the other, chest to the viewer. The arm
 *  that reaches higher is the top one. Lying down, the head rests on the lower arm and the top
 *  hand on the floor. */
function onSide(j: Record<Joint, V3>, b: Body, up: V3): Limbs {
  const high: V3 = up[0] > 0 ? [-up[1], up[0], 0] : [up[1], -up[0], 0]
  const nIsTop = b.handN[1] < b.handF[1]
  const right = mul(high, nIsTop ? 1 : -1), front = cross(up, right), lying = j.neck[1] < 30
  for (const s of SIDES) {
    const top = (s === 'N') === nIsTop ? 1 : -1
    const hip = (j[`hip${s}`] = add(j.hip, high, 7 * top))
    const sh = (j[`shoulder${s}`] = add(add(j.neck, up, -3.5), high, 13 * top))
    const foot: V3 = [b[`ankle${s}`][0] - MIDDLE, FLOOR - b[`ankle${s}`][1] + (top > 0 ? 6 : 1), 0]
    // Bent knees point ahead, and open upward as far as they are drawn lifted.
    const lifted = (b[`hip${s}`][1] + b[`ankle${s}`][1]) / 2 - b[`knee${s}`][1]
    const leg = bend(hip, foot, LEN.thigh, LEN.shin, add(mul(front, 32), high, Math.max(0, lifted)))
    j[`knee${s}`] = leg.middle; j[`ankle${s}`] = leg.end
    j[`toe${s}`] = add(leg.end, unit(add(front, up, -0.2)), LEN.foot)
    if (lying) {
      const to = top > 0 ? add([sh[0], 3, sh[2]], front, 34) : add(j.head, high, -9)
      const arm = bend(sh, to, LEN.upper, LEN.fore, top > 0 ? high : front)
      j[`elbow${s}`] = arm.middle; j[`hand${s}`] = arm.end
    } else if (top > 0) {
      j[`elbow${s}`] = add(sh, high, LEN.upper); j[`hand${s}`] = add(j[`elbow${s}`], high, LEN.fore)
    } else {
      // The forearm lies on the floor, pointing ahead of the chest.
      j[`elbow${s}`] = [sh[0] + 2, 4, sh[2]]; j[`hand${s}`] = add(j[`elbow${s}`], front, LEN.fore)
    }
  }
  return { j, up, front, right, low: up }
}

function fromFront(l: Lift, pose: Pose, b: Body): Limbs {
  const at = (p: Pt, x: number): V3 => [x, FLOOR - p[1], MIDDLE - p[0]]
  const j = {} as Record<Joint, V3>
  // Bent knees come forward, so the hips sit back over the feet.
  const short = Math.min(...SIDES.map((s) => Math.hypot(b[`ankle${s}`][0] - b[`hip${s}`][0], b[`ankle${s}`][1] - b[`hip${s}`][1])))
  const legsDrawn = 'to' in pose.legN || 'to' in pose.legF
  const back = legsDrawn ? -Math.min(16, Math.max(0, 88 - short) * 0.45) : 0
  // Sat on the floor, soles together: knees fall out to the sides, feet a little ahead.
  const sat = legsDrawn && b.hip[1] > 150
  j.hip = at(b.hip, back); j.neck = at(b.neck, back * 0.4); j.head = at(b.head, back * 0.4 + 1)
  if (sat) for (const k of ['hip', 'neck', 'head'] as const) j[k] = add(j[k], [0, 1, 0], -11)
  const upFrom = (n: Pt, f: Pt) => unit([0, f[0] - n[0], n[1] - f[1]]), front: V3 = [1, 0, 0]
  const up = upFrom(b.shoulderN, b.shoulderF), f = { up, front, right: cross(front, up), low: upFrom(b.hipN, b.hipF) }
  const [lifted, ahead] = pose.shoulders ?? [0, 0]
  const level = cross(f.front, f.low)
  for (const s of SIDES) {
    const g = sign(s)
    j[`hip${s}`] = add(j.hip, level, HIP * g)
    const sh = (j[`shoulder${s}`] = add(add(add(j.neck, f.up, lifted - 3.5), f.front, ahead), f.right, SHOULDER * g))
    const leg = pose[`leg${s}`]
    const hip = j[`hip${s}`]
    if ('a' in leg) {
      const kx = hip[0] + depth(leg, 0, LEN.thigh)
      const knee = at(b[`knee${s}`], kx)
      // A thigh coming forward has its shin hanging or tucked under it, not pointing on ahead.
      const ankle = at(b[`ankle${s}`], kx + (depth(leg, 0, 1) > 0.3 ? -0.35 : 1) * depth(leg, 1, LEN.shin))
      const r = bend(hip, ankle, LEN.thigh, LEN.shin, add(sub(knee, mid(hip, ankle)), [1, 0, 0], 4))
      j[`knee${s}`] = r.middle; j[`ankle${s}`] = r.end
    } else {
      const ankle = sat ? add(hip, [30, -3, -HIP * g * 0.4]) : at(b[`ankle${s}`], 0)
      const drawn = sub(at(b[`knee${s}`], 0), mid(at(b[`hip${s}`], 0), ankle))
      const r = bend(hip, ankle, LEN.thigh, LEN.shin, sat ? [0.2, 0.25, g] : add(mul(drawn, 0.55), [1, 0, 0], Math.max(4, len(drawn) * 0.85)))
      j[`knee${s}`] = r.middle; j[`ankle${s}`] = r.end
    }
    const foot = pose[`foot${s}`]
    const down = foot === undefined ? 0 : (b[`toe${s}`][1] - b[`ankle${s}`][1]) / LEN.foot
    j[`toe${s}`] = add(j[`ankle${s}`], unit([Math.sqrt(Math.max(0.1, 1 - down * down)), -down, 0.22 * g]), LEN.foot)

    const arm = pose[`arm${s}`]
    const ex = sh[0] + depth(arm, 0, LEN.upper)
    // Drawn by its angles, an arm hangs from where the shoulder really is, as straight as drawn.
    const drop: V3 = 'a' in arm ? sub([0, sh[1], sh[2]], at(b[`shoulder${s}`], 0)) : [0, 0, 0]
    const elbow = add(at(b[`elbow${s}`], ex), drop)
    const hand = add(at(b[`hand${s}`], ex + depth(arm, 1, LEN.fore)), drop)
    // Hands and elbows in front of the body, never inside it.
    const clear = (p: V3, room: number): V3 => {
      const q = sub(p, j.hip), low = dot(q, f.up) < 27, u = dot(q, low ? f.low : f.up), z = dot(q, low ? level : f.right)
      if (u < -8 || u > 80) return p
      const half = u > 54 ? 9 : 15
      const need = Math.abs(z) >= half ? 0 : Math.sqrt(1 - (z / half) ** 2) * (u > 54 ? 10 : 9.5) + room
      return [Math.max(p[0], j.hip[0] + need), p[1], p[2]]
    }
    const to = sat ? add(j[`ankle${s}`], [2, 5, 0]) : arm.out && l.onBar ? add(hand, f.front, -8.5) : clear(hand, 5)
    // A weight in each hand: side by side in front of the chest, never through each other.
    if (l.pair && Math.abs(to[2]) < 13 && Math.abs(b.handN[1] - b.handF[1]) < 8) to[2] = 13 * g
    const r = bend(sh, to, LEN.upper, LEN.fore, add(sub(elbow, mid(sh, to, 0.48)), [1, 0, 0], 0.5))
    j[`elbow${s}`] = r.middle; j[`hand${s}`] = r.end
  }
  return { j, ...f }
}
