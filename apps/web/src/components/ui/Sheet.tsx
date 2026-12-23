import { useEffect, useLayoutEffect, useRef, useState } from 'react'
import type { PointerEvent as ReactPointerEvent, ReactNode } from 'react'
import { useBack } from '../../lib/back'
import { Icon } from './Icon'
import { t } from '@lingui/core/macro'

/** How long the sheet takes to slide away (styles.css .sheet.leaving). */
const LEAVE_MS = 220
/** Dragged this far down (px), or flicked down, the sheet goes. */
const DISMISS_PX = 90
const FLICK = 0.6 // px per ms

/** Where a sheet was scrolled to when it went, and the one it had taken the place of. */
interface Place { title: string; top: number; under: Place | null }

/** The sheet that went in this very update: one that appears now takes its place. */
let gone: Place | null = null

/** A sheet opened from another takes its place, and going back draws the first one anew: it
 *  opens where it was left. One opened afresh starts at its top. */
function useKeptPlace(title: string) {
  const body = useRef<HTMLDivElement>(null)
  const name = useRef(title)
  name.current = title
  useLayoutEffect(() => {
    const el = body.current
    if (!el) return
    let back = gone?.under ?? null
    while (back && back.title !== title) back = back.under
    if (back) el.scrollTop = back.top
    const under = back ? back.under : gone
    return () => {
      const place = { title: name.current, top: el.scrollTop, under }
      gone = place
      queueMicrotask(() => { if (gone === place) gone = null })
    }
  }, []) // eslint-disable-line react-hooks/exhaustive-deps
  return body
}

const reducedMotion = () => window.matchMedia?.('(prefers-reduced-motion: reduce)').matches ?? false

/** Bottom sheet (modal on desktop widths). It rises from the bottom like the phone's own
 *  sheets, follows a finger dragging its top down and goes past a short pull or a flick.
 *  Closes on backdrop tap and Escape, sliding away first. */
/** `look` (new look): nearly the whole screen, its title large at the top of what scrolls,
 *  under `hero`, a picture that runs behind the buttons; `small` is a word above it all. */
/** `onBack`: a sheet opened from another sheet. Back returns to that one; Close (and the
 *  backdrop, and Escape) close them both, so one tap always gets out. The phone's back
 *  button does what Back does. */
export function Sheet({ title, look, onClose, onBack, children, footer }: { title: string; look?: { title: string; small?: string; hero?: ReactNode }; onClose: () => void; onBack?: () => void; children: ReactNode; footer?: ReactNode }) {
  const [leaving, setLeaving] = useState(false)
  const [dy, setDy] = useState(0)
  const drag = useRef<{ y: number; t: number } | null>(null)
  const close = () => {
    if (leaving) return
    if (reducedMotion()) return onClose()
    setLeaving(true)
    window.setTimeout(onClose, LEAVE_MS)
  }
  useBack({ back: onBack ?? close, close })
  const body = useKeptPlace(title)
  // A keyboard or screen reader starts inside the sheet, and returns to what opened it.
  const box = useRef<HTMLDivElement>(null)
  useEffect(() => {
    const opener = document.activeElement
    if (!box.current?.contains(opener)) box.current?.focus({ preventScroll: true })
    return () => { if (opener instanceof HTMLButtonElement && opener.isConnected) opener.focus({ preventScroll: true }) }
  }, [])

  const down = (e: ReactPointerEvent) => {
    if ((e.target as HTMLElement).closest('button')) return
    drag.current = { y: e.clientY, t: e.timeStamp }
    e.currentTarget.setPointerCapture(e.pointerId)
  }
  const move = (e: ReactPointerEvent) => { if (drag.current) setDy(Math.max(0, e.clientY - drag.current.y)) }
  const up = (e: ReactPointerEvent) => {
    if (!drag.current) return
    const moved = Math.max(0, e.clientY - drag.current.y)
    const speed = moved / Math.max(1, e.timeStamp - drag.current.t)
    drag.current = null
    if (moved > DISMISS_PX || (moved > 20 && speed > FLICK)) close()
    else setDy(0)
  }

  return (
    <div className={`sheet-backdrop${leaving ? ' leaving' : ''}`} onClick={close}>
      <div ref={box} tabIndex={-1} className={`sheet${look ? ' look' : ''}${look?.hero ? ' has-hero' : ''}${leaving ? ' leaving' : ''}${dy ? ' dragging' : ''}`} role="dialog" aria-modal="true" aria-label={title}
        onClick={(e) => e.stopPropagation()} style={dy && !leaving ? { transform: `translateY(${dy}px)` } : undefined}>
        <div className="sheet-head" onPointerDown={down} onPointerMove={move} onPointerUp={up} onPointerCancel={up}>
          <span className="sheet-grabber" aria-hidden="true" />
          {onBack && (
            <button className="icon-btn sheet-back" onClick={onBack} aria-label={t`Back`}>
              <Icon name="back" />
            </button>
          )}
          {look ? <span className="sheet-small">{look.small}</span> : <h2>{title}</h2>}
          <button className="icon-btn" onClick={close} aria-label={t`Close`}>
            <Icon name="close" />
          </button>
        </div>
        <div ref={body} className="sheet-body">
          {look?.hero && <div className="sheet-hero">{look.hero}</div>}
          {look && <h2 className="sheet-title">{look.title}</h2>}
          {children}
        </div>
        {footer && <div className="sheet-foot">{footer}</div>}
      </div>
    </div>
  )
}

/** Action menu rendered as a sheet of full-width rows. */
export function ActionSheet({ title, onClose, actions }: {
  title: string
  onClose: () => void
  actions: { label: string; onClick: () => void; danger?: boolean; disabled?: boolean; keepOpen?: boolean }[]
}) {
  return (
    <Sheet title={title} onClose={onClose}>
      <div className="action-list">
        {actions.map((a) => (
          <button
            key={a.label}
            className={`action-row${a.danger ? ' danger' : ''}`}
            disabled={a.disabled}
            onClick={() => { if (!a.keepOpen) onClose(); a.onClick() }}
          >
            {a.label}
          </button>
        ))}
      </div>
    </Sheet>
  )
}
