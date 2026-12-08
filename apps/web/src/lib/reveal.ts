import { useEffect, useRef, type RefObject } from 'react'

const GAP = 12

function scrollParent(el: HTMLElement): HTMLElement | null {
  for (let p = el.parentElement; p; p = p.parentElement) {
    const oy = getComputedStyle(p).overflowY
    if ((oy === 'auto' || oy === 'scroll') && p.scrollHeight > p.clientHeight) return p
  }
  return null
}

/** Scroll just enough to show an element that has opened below the fold: its whole box if it
 *  fits, otherwise its top (the header the person tapped stays in view). Does nothing when it
 *  is already in view. Works for the page (under the fixed tab bar) and for scrolling sheets. */
export function reveal(el: HTMLElement) {
  const box = el.getBoundingClientRect()
  const parent = scrollParent(el)
  let top: number
  let bottom: number
  if (parent) {
    const r = parent.getBoundingClientRect()
    top = r.top
    bottom = r.bottom
  } else {
    top = 0
    bottom = window.innerHeight
    const bar = document.querySelector('.tabbar')
    if (bar) {
      const b = bar.getBoundingClientRect()
      if (b.height > 0 && b.top < bottom) bottom = b.top
    }
  }
  const below = box.bottom - (bottom - GAP)
  if (below <= 0) return
  const room = box.top - (top + GAP)
  const by = Math.min(below, room)
  if (by <= 0) return
  const still = window.matchMedia?.('(prefers-reduced-motion: reduce)').matches
  const behavior: ScrollBehavior = still ? 'auto' : 'smooth'
  if (parent) parent.scrollBy({ top: by, behavior })
  else window.scrollBy({ top: by, behavior })
}

/** Reveal `el` on the next frame, once the content that just opened inside it is drawn. */
export function revealSoon(el: Element | null | undefined) {
  if (el instanceof HTMLElement) requestAnimationFrame(() => reveal(el))
}

/** Reveal `ref` each time `open` turns true after the first render (an expand the person tapped). */
export function useRevealOnOpen<T extends HTMLElement>(open: boolean, ref?: RefObject<T | null>) {
  const own = useRef<T>(null)
  const target = ref ?? own
  const first = useRef(true)
  useEffect(() => {
    if (first.current) { first.current = false; return }
    if (!open) return
    const el = target.current
    if (!el) return
    const id = requestAnimationFrame(() => reveal(el))
    return () => cancelAnimationFrame(id)
  }, [open, target])
  return own
}
