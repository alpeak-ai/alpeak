/** A finger across the page goes to the tab beside it, as in the tab bar's order: the page
 *  gives with the finger and shows where it leads; let go, and that tab slides in. */
import { useEffect, useRef } from 'react'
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

/** The page on screen: the coach stays mounted under the other tabs, hidden. */
const pageShown = () => document.querySelector<HTMLElement>('.main > .screen, .coach-host:not([hidden]) > .coach')

/** Move the page this far (px), and say in the space it opens which tab is there (App.tsx). */
function pull(page: HTMLElement, px: number): void {
  page.style.translate = px ? `${px}px 0` : ''
  for (const el of document.querySelectorAll<HTMLElement>('.beside')) {
    el.style.opacity = String(Math.min(1, Math.max(0, (-px * Number(el.dataset.way) - 24) / 40)))
  }
}

/** Something under the finger that uses a sideways drag itself: a row that scrolls, a text box. */
function dragsItself(target: EventTarget | null): boolean {
  for (let el = target instanceof Element ? target : null; el; el = el.parentElement) {
    if (el.matches('input, textarea, select')) return true
    if (el.scrollWidth > el.clientWidth && /auto|scroll/.test(getComputedStyle(el).overflowX)) return true
  }
  return false
}

/** The page just opened by a swipe comes in from the side the finger pulled it from. */
export function slideIn(way: Way): void {
  if (!reducedMotion()) pageShown()?.animate([{ translate: `${way * 30}% 0` }, { translate: '0 0' }], SLIDE)
}

/** While `on`, `go(way)` runs after a swipe towards a tab that `has` one on that side. */
export function useSwipe(on: boolean, has: (way: Way) => boolean, go: (way: Way) => void): void {
  const now = useRef({ has, go })
  now.current = { has, go }
  useEffect(() => {
    if (!on) return
    let from: { x: number; y: number; at: number; page: HTMLElement; across: boolean } | null = null
    const start = (e: TouchEvent) => {
      drop()
      const f = e.touches[0]
      // The edges belong to the phone (back); in the iPhone app they are ours (back.ts).
      const edge = nativePlatform !== 'ios' && (f.clientX <= EDGE || f.clientX >= window.innerWidth - EDGE)
      if (e.touches.length !== 1 || edge || somethingOpen() || dragsItself(e.target) || !window.getSelection()?.isCollapsed) return
      const page = pageShown()
      if (page) from = { x: f.clientX, y: f.clientY, at: e.timeStamp, page, across: false }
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
      // It gives half as far as the finger goes; barely, with no tab on that side.
      if (!reducedMotion()) pull(from.page, dx / (now.current.has(dx < 0 ? 1 : -1) ? 2 : 10))
    }
    /** Not a swipe after all: the page goes back to its place. */
    const drop = () => {
      const page = from?.page
      from = null
      if (!page?.style.translate) return
      page.animate([{ translate: page.style.translate }, { translate: '0 0' }], SLIDE)
      pull(page, 0)
    }
    const end = (e: TouchEvent) => {
      if (!from?.across) { from = null; return }
      const dx = e.changedTouches[0].clientX - from.x
      const way = dx < 0 ? 1 : -1
      const far = Math.abs(dx)
      const speed = far / Math.max(1, e.timeStamp - from.at)
      if (!now.current.has(way) || (far < FAR * window.innerWidth && (far < 3 * SLOP || speed < FLICK))) return drop()
      pull(from.page, 0)
      from = null
      now.current.go(way)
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
  }, [on])
}
