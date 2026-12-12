/** Where a new member came from (server: app/coach/came_from.py). A link or an ad can
 *  carry `?ref=ig-a`: it's kept for this visit only (session storage, gone when the tab
 *  closes) and sent once the person has an account and agreed to the privacy notice,
 *  with the app they joined in. Someone who just finished setup on this device is sent
 *  too, without a code, so "came straight to the app" is counted as well. The server
 *  keeps it once, for new accounts only. No tracker, no device id. Kept free of Lingui. */
import { postCameFrom } from './api'
import { nativePlatform } from './native'
import { readPendingSetup } from './pendingSetup'

const KEY = 'alpeak.ref'
const REF = /^[a-z0-9][a-z0-9_-]{0,31}$/

/** At start: remember the link's code for this visit. */
export function noteRef(search: string = window.location.search): void {
  const ref = new URLSearchParams(search).get('ref')?.trim().toLowerCase()
  if (!ref || !REF.test(ref)) return
  try { sessionStorage.setItem(KEY, ref) } catch { /* private mode: not counted */ }
}

function storedRef(): string | null {
  try { return sessionStorage.getItem(KEY) } catch { return null }
}

/** Right after the privacy agreement is in place (Consent.tsx), before setup answers
 *  are sent and cleared. Fire and forget: nothing on screen depends on it. */
export function sendCameFrom(): void {
  const ref = storedRef()
  if (ref === null && readPendingSetup() === null) return
  try { sessionStorage.removeItem(KEY) } catch { /* nothing stored */ }
  postCameFrom(ref, nativePlatform ?? 'web').catch(() => { /* an older server: not counted */ })
}
