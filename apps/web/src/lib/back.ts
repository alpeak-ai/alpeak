/** What the phone's back button (or gesture; on iPhone a swipe from the left edge) and
 *  Escape do: they leave the thing on top, one at a time, as in any phone app. A sheet, the
 *  live workout, the coach over it or a setup question says it is open with `useBack`; with
 *  nothing open, Android's back goes to the screen before, then out of the app. */
import { useEffect, useRef } from 'react'
import { App } from '@capacitor/app'
import { nativePlatform } from '../native'

interface Layer {
  /** The phone's back: one step back. */
  back: () => void
  /** Escape on a keyboard; none where Escape does nothing. */
  close?: () => void
}

/** What is open now, the one on top last. */
const layers: { current: Layer }[] = []

/** While `on`, the phone's back runs `back` and Escape runs `close`, when this is on top. */
export function useBack(layer: Layer, on = true): void {
  const ref = useRef(layer)
  ref.current = layer
  useEffect(() => {
    if (!on) return
    layers.push(ref)
    return () => { layers.splice(layers.indexOf(ref), 1) }
  }, [on])
}

/** The phone's back button. True when something was open and took it. */
export function goBack(): boolean {
  const top = layers[layers.length - 1]
  top?.current.back()
  return !!top
}

/** A sheet, the live workout, a setup question… is over the tabs. */
export const somethingOpen = () => layers.length > 0

/** A swipe counts as back when it starts this close to the left edge (px) and goes this far. */
export const EDGE = 24
const SWIPE = 60

/** iPhone has no back button: people swipe in from the left edge. The web view leaves that
 *  gesture to us. With nothing open it is a swipe between tabs like any other (swipe.ts). */
function startEdgeSwipe(): void {
  let from: { x: number; y: number } | null = null
  window.addEventListener('touchstart', (e) => {
    const f = e.touches[0]
    from = e.touches.length === 1 && f.clientX <= EDGE ? { x: f.clientX, y: f.clientY } : null
  }, { passive: true })
  window.addEventListener('touchcancel', () => { from = null })
  window.addEventListener('touchend', (e) => {
    if (!from) return
    const f = e.changedTouches[0]
    const dx = f.clientX - from.x
    const across = dx > SWIPE && dx > 2 * Math.abs(f.clientY - from.y)
    from = null
    if (across) goBack()
  })
}

/** Once, as the app starts. */
export function startBack(): void {
  window.addEventListener('keydown', (e) => {
    if (e.key === 'Escape') layers[layers.length - 1]?.current.close?.()
  })
  if (nativePlatform === 'ios') startEdgeSwipe()
  if (nativePlatform !== 'android') return
  void App.addListener('backButton', ({ canGoBack }) => {
    if (goBack()) return
    if (canGoBack) window.history.back()
    else void App.minimizeApp()
  })
}
