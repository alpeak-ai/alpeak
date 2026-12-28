/** A finger across the page goes to the tab beside it, as in the tab bar's order: the two
 *  pages move with the finger, side by side; let go, and they slide on to their places. */
import { useEffect, useLayoutEffect, useRef, useState } from 'react'
import { nativePlatform } from '../native'
import { EDGE, somethingOpen } from './back'
import { reducedMotion } from './motion'

/** 1: the tab to the right (finger to the left); -1: the one to the left. */
export type Way = 1 | -1

/** Before this (px) it could still be a tap or a scroll. */
const SLOP = 10
/** Let go past this share of the width, or flicked, it goes to the next tab. */
const FAR = 0.3
const FLICK = 0.4 // px per ms
const SLIDE = { duration: 220, easing: 'cubic-bezier(0.2, 0.8, 0.2, 1)' }

/** Something under the finger that uses a sideways drag itself: a row that scrolls, a text
 *  box, a message swiped away. */
function dragsItself(target: EventTarget | null): boolean {
  for (let el = target instanceof Element ? target : null; el; el = el.parentElement) {
    if (el.matches('input, textarea, select, .toast')) return true
    if (el.scrollWidth > el.clientWidth && /auto|scroll/.test(getComputedStyle(el).overflowX)) return true
  }
  return false
}

/** The page beside the one on screen, there only while a swipe moves them. */
export interface Beside<T> { tab: T; way: Way }

/** While `on`, a swipe opens the tab beside `tab`: `next(way)` says which, `open` opens it, and
 *  `place` is how far down a tab was left. Returns the page to show beside this one (App.tsx
 *  puts it there), and the tab a swipe opened, whose page is on screen already. */
export function useSwipe<T extends string>({ on, tab, next, open, place }: {
  on: boolean
  tab: T
  next: (way: Way) => T | undefined
  open: (tab: T) => void
  place: (tab: T) => number
}): { beside: Beside<T> | null; came: T | null } {
  const [beside, setBeside] = useState<Beside<T> | null>(null)
  const [came, setCame] = useState<T | null>(null)
  /** How far (px) the page on screen is from its place; the one beside it is a screen further. */
  const x = useRef(0)
  /** The slide to their places after the finger lets go. */
  const slide = useRef<Animation[]>([])
  const now = useRef({ tab, next, open, beside })
  now.current = { tab, next, open, beside }

  const pages = () => {
    const at = (t: T) => document.querySelector<HTMLElement>(`[data-page="${t}"]`)
    const b = now.current.beside
    return [[at(now.current.tab), 0], [b && at(b.tab), b ? b.way * window.innerWidth : 0]] as const
  }
  const lay = () => {
    for (const [el, off] of pages()) if (el) el.style.translate = x.current + off ? `${x.current + off}px 0` : ''
  }
  const stop = () => {
    for (const a of slide.current) a.cancel()
    slide.current = []
  }
  /** Both pages slide until the one on screen is in its place; the other then goes. */
  const settle = () => {
    stop()
    const by = x.current
    x.current = 0
    lay()
    slide.current = pages().flatMap(([el, off]) => (el ? [el.animate([{ translate: `${by + off}px 0` }, { translate: `${off}px 0` }], SLIDE)] : []))
    if (slide.current[0]) slide.current[0].onfinish = () => { slide.current = []; setBeside(null) }
  }

  const letGo = useRef(false)
  useLayoutEffect(() => {
    const page = beside && document.querySelector<HTMLElement>(`[data-page="${beside.tab}"]`)
    page?.scrollTo({ top: place(beside!.tab) })
    if (letGo.current) settle()
    else lay()
    letGo.current = false
    // No longer beside: back in its place. The coach's page stays mounted, and opens over the
    // live workout too.
    return () => { if (page) page.style.translate = '' }
  }, [beside]) // eslint-disable-line react-hooks/exhaustive-deps

  useEffect(() => {
    if (!on) return
    let from: { x: number; y: number; at: number; across: boolean } | null = null
    const start = (e: TouchEvent) => {
      if (from) return drop()
      if (slide.current.length) { stop(); setBeside(null) }
      const f = e.touches[0]
      // The edges belong to the phone (back); in the iPhone app they are ours (back.ts).
      const edge = nativePlatform !== 'ios' && (f.clientX <= EDGE || f.clientX >= window.innerWidth - EDGE)
      if (e.touches.length !== 1 || edge || somethingOpen() || dragsItself(e.target) || !window.getSelection()?.isCollapsed) return
      from = { x: f.clientX, y: f.clientY, at: e.timeStamp, across: false }
    }
    const move = (e: TouchEvent) => {
      if (!from) return
      const dx = e.touches[0].clientX - from.x
      const dy = Math.abs(e.touches[0].clientY - from.y)
      if (!from.across) {
        if (Math.max(Math.abs(dx), dy) < SLOP) return
        // Up or down first: they are scrolling, whatever the finger does next.
        if (Math.abs(dx) < 1.5 * dy) { from = null; return }
        from.across = true
      }
      if (reducedMotion()) return
      const way = dx < 0 ? 1 : -1
      const to = now.current.next(way)
      // With no tab on that side the page barely gives.
      x.current = to ? dx : dx / 10
      if (to !== now.current.beside?.tab) setBeside(to ? { tab: to, way } : null)
      lay()
    }
    /** Not a swipe after all: the page goes back to its place. */
    const drop = () => {
      from = null
      if (x.current || now.current.beside) settle()
    }
    const end = (e: TouchEvent) => {
      if (!from?.across) { from = null; return }
      const dx = e.changedTouches[0].clientX - from.x
      const way = dx < 0 ? 1 : -1
      const far = Math.abs(dx)
      const speed = far / Math.max(1, e.timeStamp - from.at)
      const to = now.current.next(way)
      if (!to || (far < FAR * window.innerWidth && (far < 3 * SLOP || speed < FLICK))) return drop()
      from = null
      // The two change places: the page beside is now the one on screen, still where the
      // finger left it, and both slide on from there.
      if (!reducedMotion()) {
        x.current = dx + way * window.innerWidth
        letGo.current = true
        setBeside({ tab: now.current.tab, way: way === 1 ? -1 : 1 })
        setCame(to)
      }
      now.current.open(to)
    }
    const passive = { passive: true }
    window.addEventListener('touchstart', start, passive)
    window.addEventListener('touchmove', move, passive)
    window.addEventListener('touchend', end)
    window.addEventListener('touchcancel', drop)
    return () => {
      drop()
      window.removeEventListener('touchstart', start)
      window.removeEventListener('touchmove', move)
      window.removeEventListener('touchend', end)
      window.removeEventListener('touchcancel', drop)
    }
  }, [on]) // eslint-disable-line react-hooks/exhaustive-deps
  return { beside, came: came === tab ? came : null }
}
