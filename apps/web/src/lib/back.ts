/** What the phone's back button (or back gesture) and Escape do: they leave the thing on
 *  top, one at a time, as in any phone app. A sheet, the live workout, the coach over it
 *  or a setup question says it is open with `useBack`; with nothing open, back goes to the
 *  screen before, then out of the app. */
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

/** Once, as the app starts. */
export function startBack(): void {
  window.addEventListener('keydown', (e) => {
    if (e.key === 'Escape') layers[layers.length - 1]?.current.close?.()
  })
  if (nativePlatform !== 'android') return
  void App.addListener('backButton', ({ canGoBack }) => {
    if (goBack()) return
    if (canGoBack) window.history.back()
    else void App.minimizeApp()
  })
}
