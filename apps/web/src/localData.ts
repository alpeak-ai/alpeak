/** What the app keeps on this device for the signed-in account: the last plan (so Today
 *  opens instantly and offline) and workout logs waiting to be sent (offlineQueue.ts).
 *
 *  Both carry the account they belong to, so on a shared phone or laptop the next person
 *  to sign in never sees the previous one's plan, and logs queued by one account are never
 *  sent under another. Signing out removes both (auth.ts). */
import { forgetRoutine } from './lib/routine'
import { accountId } from './auth'
import { forgetCalendarReadings } from './calendar'
import { forgetFeatures } from './lib/features'
import { forgetMembership } from './lib/membership'
import { clearQueue, dropOtherAccountsLogs } from './offlineQueue'
import { clearPendingAgreement, clearPendingSetup } from './pendingSetup'
import type { Plan } from './types'

const PLAN_CACHE = 'coach.plan'

type CachedPlan = { owner: string; plan: Plan }

/** The last plan this account saw on this device, or null (none, or someone else's). */
export function readCachedPlan(): Plan | null {
  try {
    const raw = localStorage.getItem(PLAN_CACHE)
    if (!raw) return null
    const cached = JSON.parse(raw) as Partial<CachedPlan>
    // An older cache without an owner is dropped too: the next load fetches it again.
    if (typeof cached.owner !== 'string' || cached.owner !== accountId() || !cached.plan) return null
    return cached.plan
  } catch {
    return null
  }
}

export function writeCachedPlan(plan: Plan | null): void {
  try {
    if (plan) localStorage.setItem(PLAN_CACHE, JSON.stringify({ owner: accountId(), plan } satisfies CachedPlan))
    else localStorage.removeItem(PLAN_CACHE)
  } catch { /* storage full or blocked */ }
}

/** Forget this account's data on the device (sign-out, account deletion, wipe). */
export async function forgetLocalData(): Promise<void> {
  writeCachedPlan(null)
  forgetFeatures()
  forgetMembership()
  clearPendingSetup()
  clearPendingAgreement()
  forgetCalendarReadings()
  forgetRoutine()
  await clearQueue().catch(() => { /* no IndexedDB (private mode): nothing stored */ })
}

/** Start over: the account stays signed in, but nothing it saw or did stays on this
 *  device either (cached plan, unsent logs, a workout in progress, the one-time hints),
 *  so the app opens as it does for someone new. */
export async function forgetTrainingOnDevice(): Promise<void> {
  await forgetLocalData()
  try {
    for (const key of Object.keys(localStorage)) {
      if (key.startsWith('alpeak.tabHint.') || ['alpeak.liveWorkout', 'alpeak.movesNudgeHidden', 'alpeak.openAway'].includes(key)) {
        localStorage.removeItem(key)
      }
    }
  } catch { /* storage blocked: nothing kept */ }
}

/** The session ended without the athlete asking (expired, refused, account deleted): the
 *  plan goes at once (it comes back from the server on the next sign-in). Unsent workout
 *  logs stay for that same account to send when it signs back in, and are dropped as
 *  soon as anyone else signs in on this device (forgetOtherAccounts). */
export function forgetOnForcedSignOut(): void {
  writeCachedPlan(null)
  forgetMembership()
}

/** Someone signed in: nothing another account left on this device stays. */
export async function forgetOtherAccounts(): Promise<void> {
  const cachedOwner = (() => {
    try {
      const raw = localStorage.getItem(PLAN_CACHE)
      return raw ? (JSON.parse(raw) as Partial<CachedPlan>).owner : undefined
    } catch {
      return undefined
    }
  })()
  if (cachedOwner !== undefined && cachedOwner !== accountId()) writeCachedPlan(null)
  await dropOtherAccountsLogs().catch(() => { /* no IndexedDB: nothing stored */ })
}
