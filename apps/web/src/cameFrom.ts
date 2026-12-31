/** Where a new member came from (server: app/coach/came_from.py). A link or an ad can
 *  carry `?ref=ig-a`: it's kept for this visit only (session storage, gone when the tab
 *  closes) and sent once the person has an account and agreed to the privacy notice,
 *  with the app they joined in. Someone who just agreed to the notice or just finished
 *  setup on this device is sent too, without a code, so "came straight to the app" is
 *  counted for everyone who joins, whatever the order they did things in. The server
 *  keeps it once, for new accounts only. A friend's invite (`i-…`,
 *  app/billing/invites.py) is kept on the device until then instead: someone who finishes
 *  setup the next day still gets the free month they were promised. No tracker, no device id. Kept free of Lingui. */
import { postCameFrom, postSetupStep } from './api'
import { nativePlatform } from './native'
import { readPendingSetup } from './pendingSetup'

const KEY = 'alpeak.ref'
const INVITE = 'i-'
const STEPS = 'alpeak.ref.steps'
const MINUTES = 'alpeak.ref.minutes'
const REF = /^[a-z0-9][a-z0-9_-]{0,31}$/

/** At start: remember the link's code for this visit, and the workout length an ad
 *  promised (`minutes=20`), which setup then starts with. */
export function noteRef(search: string = window.location.search): void {
  const params = new URLSearchParams(search)
  const minutes = params.get('minutes')
  try { if (minutes && /^\d{2}$/.test(minutes)) sessionStorage.setItem(MINUTES, minutes) } catch { /* nothing picked for them */ }
  const ref = params.get('ref')?.trim().toLowerCase()
  if (!ref || !REF.test(ref)) return
  try { (ref.startsWith(INVITE) ? localStorage : sessionStorage).setItem(KEY, ref) } catch { /* private mode: not counted */ }
}

function storedRef(): string | null {
  try { return localStorage.getItem(KEY) ?? sessionStorage.getItem(KEY) } catch { return null }
}

/** The workout length the link they followed promised, if any. */
export function promisedMinutes(): string | null {
  try { return sessionStorage.getItem(MINUTES) } catch { return null }
}

/** The friend's invite this person opened, if any. */
export function inviteCode(): string | null {
  const ref = storedRef()
  return ref?.startsWith(INVITE) ? ref : null
}

/** A step of setup before joining, counted for the link they followed, once a visit: how
 *  far an ad's visitors get. Website only; nobody without a link's code and no friend's
 *  invite is counted. Fire and forget (an older server doesn't know it). */
export function countStep(step: 'opened' | 'answered' | 'saw_week'): void {
  const ref = storedRef()
  if (nativePlatform || !ref || ref.startsWith(INVITE)) return
  try {
    const seen = sessionStorage.getItem(STEPS)?.split(',') ?? []
    if (seen.includes(step)) return
    sessionStorage.setItem(STEPS, [...seen, step].join(','))
  } catch { return }
  postSetupStep(ref, step).catch(() => { /* not counted */ })
}

/** Right after the privacy agreement is in place (Consent.tsx), before setup answers
 *  are sent and cleared. `justAgreed`: the person agreed just now, which every new
 *  member does once, so it is always sent then (the server ignores anyone who isn't
 *  new). An app start of someone who agreed before sends only with a link code or a
 *  setup made before signing in. Fire and forget: nothing on screen depends on it. */
export function sendCameFrom(justAgreed = false): void {
  const ref = storedRef()
  if (!justAgreed && ref === null && readPendingSetup() === null) return
  try { sessionStorage.removeItem(KEY); localStorage.removeItem(KEY) } catch { /* nothing stored */ }
  postCameFrom(ref, nativePlatform ?? 'web').catch(() => { /* an older server: not counted */ })
}
