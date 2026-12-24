import type { SetupPreview } from './types'

/** Setup answered before signing in (GuestSetup.tsx), kept on this device until the new
 *  account can take it: right after sign-in (and the privacy agreement) the app sends it as
 *  the normal setup answers and builds the programme (Coach.tsx). It belongs to no account,
 *  so signing out or another account taking it drops it, and it goes stale after a week.
 *  Kept free of Lingui macros. */

export interface PendingSetup {
  answers: Record<string, string[]>
  dumbbell_max_kg?: number
  /** Their own words (a goal of their own, what hurts): sent to the coach after sign-in. */
  note: string
  /** The same words as typed (a goal of their own, what to work around), to show them
   *  again in the questions after a reload. */
  words?: { goal?: string; care?: string }
  /** The first week the coach picked for these answers, in the language it was written in:
   *  shown again after a reload, and the programme starts with it. */
  shown?: { locale: string; preview: SetupPreview }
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
      words: typeof p.words === 'object' && p.words !== null ? p.words : undefined,
      shown: p.shown?.preview?.first_week ? p.shown : undefined, at: p.at,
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

/** Agreed to the privacy notice before signing in (the "Save your plan" sheet): the
 *  version they agreed to. Right after sign-in the app records it on the new account
 *  (Consent.tsx), so they aren't asked twice. Same lifetime as the setup answers. */
const AGREED_KEY = 'coach.pending-agreement'

export function readPendingAgreement(): string | null {
  try {
    const raw = localStorage.getItem(AGREED_KEY)
    if (!raw) return null
    const a = JSON.parse(raw) as { version?: unknown; at?: unknown }
    if (typeof a.version !== 'string' || typeof a.at !== 'number' || Date.now() - a.at > MAX_AGE_MS) {
      localStorage.removeItem(AGREED_KEY)
      return null
    }
    return a.version
  } catch {
    return null
  }
}

export function savePendingAgreement(version: string): void {
  try {
    localStorage.setItem(AGREED_KEY, JSON.stringify({ version, at: Date.now() }))
  } catch { /* private mode: asked again after sign-in */ }
}

export function clearPendingAgreement(): void {
  try { localStorage.removeItem(AGREED_KEY) } catch { /* nothing stored */ }
}

export function signedInBefore(): boolean {
  try { return localStorage.getItem(SEEN_KEY) === '1' } catch { return false }
}

export function markSignedIn(): void {
  try { localStorage.setItem(SEEN_KEY, '1') } catch { /* private mode */ }
}
