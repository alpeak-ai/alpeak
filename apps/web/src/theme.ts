/** Light or dark, chosen in Settings (Appearance) and saved on this device only.
 *  public/theme.js applies it before the first paint and follows the device while it's
 *  'auto'; this module saves a new choice, re-applies it, and matches the phone app's
 *  status bar to it. */
import { SystemBars, SystemBarsStyle } from '@capacitor/core'

import { isNative } from './native'

export type Theme = 'auto' | 'light' | 'dark'
const STORED = 'alpeak.theme'

declare global {
  interface Window { alpeakTheme?: () => boolean }
}

export function currentTheme(): Theme {
  let saved: string | null = null
  try { saved = localStorage.getItem(STORED) } catch { /* storage blocked */ }
  return saved === 'light' || saved === 'dark' ? saved : 'auto'
}

function isDark(theme: Theme): boolean {
  if (theme !== 'auto') return theme === 'dark'
  return !!window.matchMedia?.('(prefers-color-scheme: dark)').matches
}

/** A picture is under the status bar (components/Peak.tsx). */
let picture = false

/** The status bar's icons: light on dark (or on a picture), dark on light; the device decides
 *  on 'auto'. */
function syncSystemBars(theme: Theme) {
  if (!isNative) return
  const style = picture ? SystemBarsStyle.Dark : theme === 'auto' ? SystemBarsStyle.Default : theme === 'dark' ? SystemBarsStyle.Dark : SystemBarsStyle.Light
  void SystemBars.setStyle({ style }).catch(() => { /* older shell: the device's style stays */ })
}

/** A picture fills the top of the screen, or no longer does: the strip under the status bar
 *  goes (styles.css), and its icons turn light. */
export function overPicture(on: boolean) {
  if (on === picture) return
  picture = on
  document.documentElement.toggleAttribute('data-picture', on)
  syncSystemBars(currentTheme())
}

export function setTheme(theme: Theme) {
  try {
    if (theme === 'auto') localStorage.removeItem(STORED)
    else localStorage.setItem(STORED, theme)
  } catch { /* storage blocked: still applies until the app reloads */ }
  if (window.alpeakTheme) window.alpeakTheme()
  else document.documentElement.setAttribute('data-theme', isDark(theme) ? 'dark' : 'light')
  syncSystemBars(theme)
}

/** At start-up: the phone app's status bar follows a saved choice. */
export function initTheme() {
  syncSystemBars(currentTheme())
}
