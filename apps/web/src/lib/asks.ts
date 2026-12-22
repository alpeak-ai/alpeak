/** The live workout's questions (how a weight or an exercise felt), on or off on this device,
 *  for the phone and a watch following it. */
import { useSyncExternalStore } from 'react'

const KEY = 'alpeak.asks'
const heard = new Set<() => void>()
let on = (() => { try { return localStorage.getItem(KEY) !== 'off' } catch { return true } })()

export function setAsks(to: boolean) {
  on = to
  try {
    if (to) localStorage.removeItem(KEY)
    else localStorage.setItem(KEY, 'off')
  } catch { /* private mode: it lasts this visit only */ }
  heard.forEach((f) => f())
}

export const useAsks = () => useSyncExternalStore((f) => { heard.add(f); return () => { heard.delete(f) } }, () => on)
