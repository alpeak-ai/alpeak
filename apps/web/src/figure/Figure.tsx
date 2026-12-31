import { useEffect, useRef, useState } from 'react'
import { t } from '@lingui/core/macro'
import { useFeatureState } from '../lib/features'
import { DEFAULT_BOX, FLOOR, LEN, TURN_CENTER, poseAt, restTime, solve, travelled, type Body, type Movement, type Part, type Prop, type Pt } from './skeleton'

/** `paused`: stopped by the screen around it (a routine on pause). */
interface Shown { movement: Movement; second?: Movement; bare?: boolean; paused?: boolean }

/** The 3D figure's code, loaded the first time it's wanted; 'flat' when it can't be. */
type Kit = typeof import('./Solid')
let kit: Kit | 'flat' | null = null

/** The 3D figure for someone who has the new look: null while it loads, 'flat' for the
 *  stick figure. */
function useKit(): Kit | 'flat' | null {
  const on = useFeatureState('new_look')
  const [, loaded] = useState(0)
  useEffect(() => {
    if (!on || kit) return
    let live = true
    import('./Solid').then((k) => { kit = k }, () => { kit = 'flat' }).finally(() => { if (live) loaded((n) => n + 1) })
    return () => { live = false }
  }, [on])
  return on === false ? 'flat' : on ? kit : null
}

/** An exercise's moving figure. `id`: the exercise, for the 3D figure (new look), which needs
 *  to know what is held and how; without it, always the stick figure. */
export function Figure({ id, ...shown }: Shown & { id?: string }) {
  return id ? <Moving id={id} {...shown} /> : <Flat {...shown} />
}
/** The figure's place, kept while it loads. */
export function FigureSpace({ bare = false }: { bare?: boolean }) {
  return <div className="fig solid" data-testid={bare ? undefined : 'how-to-figure'} />
}
function Moving({ id, ...shown }: Shown & { id: string }) {
  const k = useKit()
  if (!k) return <FigureSpace bare={shown.bare} />
  return k === 'flat' ? <Flat {...shown} /> : <Solid k={k} id={id} {...shown} />
}
function Solid({ k, ...shown }: Shown & { k: Kit; id: string }) {
  return k.useSolid(shown.movement) ? <k.SolidFigure {...shown} /> : <Flat {...shown} />
}

/** An exercise's still picture, for the rows of a workout; `id` as in Figure. */
export function FigureThumb({ id, movement }: { id?: string; movement: Movement }) {
  return id ? <Still id={id} movement={movement} /> : <FlatThumb movement={movement} />
}
function Still({ id, movement }: { id: string; movement: Movement }) {
  const k = useKit()
  if (!k) return null
  return k === 'flat' ? <FlatThumb movement={movement} /> : <SolidStill k={k} id={id} movement={movement} />
}
function SolidStill({ k, id, movement }: { k: Kit; id: string; movement: Movement }) {
  return k.useSolid(movement) ? <k.SolidThumb id={id} movement={movement} /> : <FlatThumb movement={movement} />
}

/** The hand on what it holds, up close, beside the words that say which way the palms face.
 *  Nothing with the stick figure: it has no hands. */
export function GripPicture(shown: { id: string; movement: Movement }) {
  const k = useKit()
  return k && k !== 'flat' ? <SolidGrip k={k} {...shown} /> : null
}
function SolidGrip({ k, ...shown }: { k: Kit; id: string; movement: Movement }) {
  return k.useSolid(shown.movement) ? <k.SolidGrip {...shown} /> : null
}

/** The stick figure: plays on a loop, with pause and slow.
 *  When the phone asks for less motion it starts paused on the deepest position. */
function Flat({ movement, second, bare = false, paused = false }: Shown) {
  const reduce = typeof window !== 'undefined' && window.matchMedia?.('(prefers-reduced-motion: reduce)').matches
  // Nothing for a stick to show when only the palms turn: it has no hands.
  const still = movement.frames.every((f) => f === movement.frames[0])
  const [playing, setPlaying] = useState(!reduce && !still)
  const [slow, setSlow] = useState(false)
  const [time, setTime] = useState(() => (reduce ? restTime(movement) : 0))
  const last = useRef<number | null>(null)

  useEffect(() => {
    if (!playing || paused) { last.current = null; return }
    let raf = 0
    const tick = (now: number) => {
      const dt = last.current === null ? 0 : Math.min(0.05, (now - last.current) / 1000)
      last.current = now
      setTime((x) => x + dt * (slow ? 0.4 : 1))
      raf = requestAnimationFrame(tick)
    }
    raf = requestAnimationFrame(tick)
    return () => cancelAnimationFrame(raf)
  }, [playing, slow, paused])

  return (
    <div className="fig" data-testid={bare ? undefined : 'how-to-figure'}>
      {second ? (
        <div className="fig-angles">
          {[movement, second].map((m, i) => (
            <figure key={i}>
              <Drawing movement={m} time={time} still={still} />
              <figcaption>{m.turn ? t`From above` : m.view === 'front' ? t`From the front` : t`From the side`}</figcaption>
            </figure>
          ))}
        </div>
      ) : <Drawing movement={movement} time={time} still={still} bare={bare} />}
      {!still && !bare && (
        <div className="fig-ctrl">
          <button type="button" onClick={() => setPlaying((x) => !x)}>{playing ? t`Pause` : t`Play`}</button>
          <button type="button" aria-pressed={slow} onClick={() => setSlow((x) => !x)}>{t`Slow`}</button>
        </div>
      )}
    </div>
  )
}

/** One view of the movement at `time`. */
function Drawing({ movement, time, still, bare = false }: { movement: Movement; time: number; still: boolean; bare?: boolean }) {
  const view = movement.view ?? 'side'
  const box = movement.box ?? DEFAULT_BOX
  const { body } = solve(poseAt(movement, time), view)
  const ghostAt = movement.ghost === undefined ? (movement.frames.length === 2 ? 1 : null) : movement.ghost
  const ghost = ghostAt === null || still ? null : solve(movement.frames[ghostAt], view).body
  const [cx, cy] = TURN_CENTER
  return (
    <svg viewBox={box.join(' ')} style={{ aspectRatio: `${box[2]} / ${box[3]}` }} preserveAspectRatio="xMidYMid meet" role={bare ? undefined : 'img'} aria-hidden={bare || undefined} aria-label={bare ? undefined : t`How the movement looks`}>
      {/* Going somewhere: marks on the floor pass under the figure. */}
      {!movement.turn && <line className="fig-floor" x1={box[0] + 8} y1={FLOOR} x2={box[0] + box[2] - 8} y2={FLOOR} {...(movement.travel ? { strokeDasharray: '30 10', strokeDashoffset: travelled(movement, time) } : {})} />}
      <g transform={movement.turn ? `rotate(${movement.turn} ${cx} ${cy})` : undefined}>
        {(movement.props ?? []).map((p, i) => <FixedProp key={i} prop={p} />)}
        {ghost && <BodyLines body={ghost} work={[]} className="fig-ghost" />}
        <BodyLines body={body} work={movement.work} view={view} />
        {(movement.props ?? []).map((p, i) => <HeldProp key={i} prop={p} body={body} />)}
      </g>
    </svg>
  )
}

/** A small still of the movement at its deepest position, for the exercise rows of a
 *  workout: shows at a glance that the row opens the how-to. */
function FlatThumb({ movement }: { movement: Movement }) {
  const view = movement.view ?? 'side'
  const box = movement.box ?? DEFAULT_BOX
  const { body } = solve(poseAt(movement, restTime(movement)), view)
  // Cropped to the body (plus room for what it holds), so the figure fills the small box.
  const pts = Object.values(body)
  const pad = 24
  let x0 = Math.min(...pts.map((p) => p[0])) - pad, x1 = Math.max(...pts.map((p) => p[0])) + pad
  let y0 = Math.min(...pts.map((p) => p[1])) - pad, y1 = Math.max(FLOOR, ...pts.map((p) => p[1])) + 4
  const aspect = 52 / 44
  if ((x1 - x0) / (y1 - y0) < aspect) { const w = (y1 - y0) * aspect, cx = (x0 + x1) / 2; x0 = cx - w / 2; x1 = cx + w / 2 }
  else { const h = (x1 - x0) / aspect; y0 = y1 - h }
  return (
    <svg className="fig-thumb" viewBox={`${x0} ${y0} ${x1 - x0} ${y1 - y0}`} preserveAspectRatio="xMidYMid meet" aria-hidden="true">
      <line className="fig-floor" x1={Math.min(x0, box[0])} y1={FLOOR} x2={Math.max(x1, box[0] + box[2])} y2={FLOOR} />
      {(movement.props ?? []).map((p, i) => <FixedProp key={i} prop={p} />)}
      <BodyLines body={body} work={movement.work} view={view} />
      {(movement.props ?? []).map((p, i) => <HeldProp key={i} prop={p} body={body} />)}
    </svg>
  )
}

function Seg({ a, b, cls, w }: { a: Pt; b: Pt; cls: string; w: number }) {
  return <line className={cls} x1={a[0]} y1={a[1]} x2={b[0]} y2={b[1]} strokeWidth={w} />
}

function BodyLines({ body: j, work, className, view = 'side' }: { body: Body; work: Part[]; className?: string; view?: 'side' | 'front' }) {
  const c = (part: Part | null, far = false) =>
    className ?? `fig-limb${far && view === 'side' ? ' fig-far' : ''}${part && work.includes(part) ? ' fig-work' : ''}`
  return (
    <g>
      <Seg a={j.ankleF} b={j.toeF} cls={c(null, true)} w={5} />
      <Seg a={j.kneeF} b={j.ankleF} cls={c('shins', true)} w={6} />
      <Seg a={j.hipF} b={j.kneeF} cls={c('thighs', true)} w={7} />
      <Seg a={j.shoulderF} b={j.elbowF} cls={c('upperArms', true)} w={5.5} />
      <Seg a={j.elbowF} b={j.handF} cls={c('forearms', true)} w={5} />
      {view === 'front' && <Seg a={j.hipN} b={j.hipF} cls={c('torso')} w={7} />}
      {view === 'front' && <Seg a={j.shoulderN} b={j.shoulderF} cls={c('torso')} w={7} />}
      <Seg a={j.hip} b={j.neck} cls={c('torso')} w={view === 'front' ? 10 : 9} />
      {work.includes('waist') && <Seg a={j.hip} b={[(j.hip[0] + j.neck[0]) / 2, (j.hip[1] + j.neck[1]) / 2]} cls={c('waist')} w={view === 'front' ? 10 : 9} />}
      {work.includes('neck') && <Seg a={j.neck} b={j.head} cls={c('neck')} w={6} />}
      <circle className={className ?? 'fig-head'} cx={j.head[0]} cy={j.head[1]} r={LEN.head + 1} />
      <Seg a={j.ankleN} b={j.toeN} cls={c(null)} w={5} />
      <Seg a={j.kneeN} b={j.ankleN} cls={c('shins')} w={6} />
      <Seg a={j.hipN} b={j.kneeN} cls={c('thighs')} w={7} />
      <Seg a={j.shoulderN} b={j.elbowN} cls={c('upperArms')} w={5.5} />
      <Seg a={j.elbowN} b={j.handN} cls={c('forearms')} w={5} />
    </g>
  )
}

function FixedProp({ prop: p }: { prop: Prop }) {
  switch (p.kind) {
    case 'bench':
    case 'box':
      return (
        <g className="fig-prop">
          <rect x={p.x} y={p.y} width={p.w} height={p.kind === 'box' ? p.h ?? FLOOR - p.y : 7} rx={2} />
          {p.kind === 'bench' && <rect x={p.x + p.w / 2 - 3} y={p.y} width={6} height={FLOOR - p.y} />}
        </g>
      )
    case 'wall':
      return <rect className="fig-prop" x={p.x} y={20} width={8} height={FLOOR - 20} />
    case 'bar':
      return <circle className="fig-prop" cx={p.at[0]} cy={p.at[1]} r={5} />
    case 'post':
      return <rect className="fig-prop" x={p.x - 5} y={p.top} width={10} height={FLOOR - p.top} rx={2} />
    case 'wheel':
      return <circle className="fig-prop-line" cx={p.at[0]} cy={p.at[1]} r={p.r} />
    case 'pad':
      return <line className="fig-prop-line" x1={p.from[0]} y1={p.from[1]} x2={p.to[0]} y2={p.to[1]} strokeWidth={8} />
    case 'rail':
      return <rect className="fig-prop" x={p.x} y={FLOOR - 6} width={p.w} height={6} rx={2} />
    case 'footplate':
      return p.rail ? <line className="fig-prop-line" x1={p.rail[0][0]} y1={p.rail[0][1]} x2={p.rail[1][0]} y2={p.rail[1][1]} /> : null
    default:
      return null
  }
}

function HeldProp({ prop: p, body }: { prop: Prop; body: Body }) {
  if (p.kind === 'footplate') {
    const a = body.ankleN, b = body.toeN
    const mx = (a[0] + b[0]) / 2, my = (a[1] + b[1]) / 2
    const dx = b[0] - a[0], dy = b[1] - a[1], len = Math.hypot(dx, dy) || 1
    const ox = (dx / len) * 22, oy = (dy / len) * 22
    return <line className="fig-prop-line" x1={mx - ox} y1={my - oy} x2={mx + ox} y2={my + oy} strokeWidth={5} transform={`translate(${-dy / len * 4} ${dx / len * 4})`} />
  }
  if (!('hand' in p)) return null
  const [x, y] = p.hand === 'N' ? body.handN : body.handF
  switch (p.kind) {
    case 'dumbbell':
      return (
        <g className="fig-prop">
          <rect x={x - 11} y={y - 2} width={22} height={4} rx={2} />
          <rect x={x - 14} y={y - 6} width={6} height={12} rx={2} />
          <rect x={x + 8} y={y - 6} width={6} height={12} rx={2} />
        </g>
      )
    case 'kettlebell':
      return <g><circle className="fig-prop" cx={x} cy={y + 9} r={7.5} /><circle className="fig-prop-line" cx={x} cy={y + 1} r={4} strokeWidth={2.5} /></g>
    case 'barbell':
      return <circle className="fig-plate" cx={x} cy={y} r={13} />
    case 'ball':
      return <circle className="fig-prop" cx={x} cy={y} r={12} />
    case 'stick':
      return <circle className="fig-prop" cx={x} cy={y} r={3} />
    case 'towel':
      return <rect className="fig-prop" x={x - 4} y={y - 4} width={8} height={8} rx={4} />
    case 'jar':
      return <rect className="fig-prop" x={x - 5} y={y - 8} width={11} height={15} rx={2} />
    case 'handle':
      return <rect className="fig-prop" x={x - 2.5} y={y - 8} width={5} height={16} rx={2} />
    case 'roller':
      return <g><line className="fig-cable" x1={x} y1={y} x2={x} y2={y + 36} /><circle className="fig-prop" cx={x} cy={y + 42} r={8} /></g>
    case 'cable':
    case 'band':
      // From the side it would point straight at the viewer.
      return p.aside ? null : <line className={p.kind === 'band' ? 'fig-band' : 'fig-cable'} x1={p.from[0]} y1={p.from[1]} x2={x} y2={y} />
    default:
      return null
  }
}
