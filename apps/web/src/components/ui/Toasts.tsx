import { useRef, useState, type PointerEvent as ReactPointerEvent } from 'react'
import { t } from '@lingui/core/macro'
import { reducedMotion } from '../../lib/motion'
import { useStore, type Toast } from '../../store'
import { Icon } from './Icon'

/** Let go past this (px), or flicked, it goes; short of it, back to its place. */
const FAR = 80
const FLICK = 0.4 // px per ms
const LEAVE_MS = 180

/** A toast's button does its thing once, and the toast goes with the tap. One with a button
 *  can be swiped away to either side; one that stays has a cross too. */
function ToastCard({ toast }: { toast: Toast }) {
  const { dismissToast } = useStore()
  const [dx, setDx] = useState(0)
  const [dragging, setDragging] = useState(false)
  const from = useRef<{ x: number; t: number } | null>(null)
  const { id, text, kind, action, stays } = toast

  const down = (e: ReactPointerEvent) => {
    if (!action || (e.target as HTMLElement).closest('button')) return
    from.current = { x: e.clientX, t: e.timeStamp }
    setDragging(true)
    e.currentTarget.setPointerCapture(e.pointerId)
  }
  const move = (e: ReactPointerEvent) => { if (from.current) setDx(e.clientX - from.current.x) }
  const up = (e: ReactPointerEvent) => {
    if (!from.current) return
    const by = e.clientX - from.current.x
    const far = Math.abs(by)
    const speed = far / Math.max(1, e.timeStamp - from.current.t)
    from.current = null
    setDragging(false)
    if (e.type === 'pointercancel' || (far < FAR && (far < 20 || speed < FLICK))) return setDx(0)
    if (reducedMotion()) return dismissToast(id)
    setDx(Math.sign(by) * window.innerWidth)
    window.setTimeout(() => dismissToast(id), LEAVE_MS)
  }

  return (
    <div className={`toast ${kind}${action ? ' has-action' : ''}${stays ? ' stays' : ''}${dragging ? ' dragging' : ''}`}
      style={dx ? { translate: `${dx}px 0` } : undefined}
      onPointerDown={down} onPointerMove={move} onPointerUp={up} onPointerCancel={up}>
      <span>{text}</span>
      {action && <button type="button" className="toast-action" onClick={() => { dismissToast(id); action.run() }}>{action.label}</button>}
      {stays && <button type="button" className="icon-btn" onClick={() => dismissToast(id)} aria-label={t`Close`}><Icon name="close" /></button>}
    </div>
  )
}

export function Toasts() {
  const { toasts } = useStore()
  return (
    <div className="toasts" aria-live="polite">
      {toasts.map((x) => <ToastCard key={x.id} toast={x} />)}
    </div>
  )
}
