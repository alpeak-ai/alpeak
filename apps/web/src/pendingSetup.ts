/** Setup answered before signing in (GuestSetup.tsx), kept on this device until the new
 *  account can take it: right after sign-in (and the privacy question) the app sends it as
 *  the normal setup answers and builds the programme (Coach.tsx). It belongs to no account,
 *  so signing out or another account taking it drops it, and it goes stale after a week.
 *  Kept free of Lingui macros. */

export interface PendingSetup {
  answers: Record<string, string[]>
  dumbbell_max_kg?: number
  /** Their own words (a goal of their own, what hurts): sent to the coach after sign-in. */
  note: string
  /** What they tapped on the programme screen: build it, or tell the coach something
   *  first (the starter's words go in the message box). */
  then: 'build' | 'talk'
  starter?: string
  at: number
}

const KEY = 'coach.pending-setup'
/** Someone has signed in on this device before: the first screen offers signing in. */
const SEEN_KEY = 'coach.signed-in-before'
const MAX_AGE_MS = 7 * 24 * 3600 * 1000

export function readPendingSetup(): PendingSetup | null {
  try {
    const raw = localStorage.getItem(KEY)
    if (!raw) return null
    const p = JSON.parse(raw) as Partial<PendingSetup>
    if (!p || typeof p.answers !== 'object' || p.answers === null || typeof p.at !== 'number'
      || Date.now() - p.at > MAX_AGE_MS) {
      localStorage.removeItem(KEY)
      return null
    }
    return {
      answers: p.answers, dumbbell_max_kg: p.dumbbell_max_kg, note: p.note ?? '',
      then: p.then === 'talk' ? 'talk' : 'build', starter: p.starter, at: p.at,
    }
  } catch {
    return null
  }
}

export function savePendingSetup(p: Omit<PendingSetup, 'at'>): void {
  try {
    localStorage.setItem(KEY, JSON.stringify({ ...p, at: Date.now() } satisfies PendingSetup))
  } catch { /* private mode: lasts this page only (the sign-in redirect loses it) */ }
}

export function clearPendingSetup(): void {
  try { localStorage.removeItem(KEY) } catch { /* nothing stored */ }
}

export function signedInBefore(): boolean {
  try { return localStorage.getItem(SEEN_KEY) === '1' } catch { return false }
}

export function markSignedIn(): void {
  try { localStorage.setItem(SEEN_KEY, '1') } catch { /* private mode */ }
}
