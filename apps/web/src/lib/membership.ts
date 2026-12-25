/** The membership this account last read, kept in memory and on the device so Settings
 *  opens with its Membership row already there, instead of the row popping in a moment
 *  after the screen. Read again when the app opens (prefetchMembership) and each time
 *  Settings opens, so it's never stale for long. Carries the account it belongs to, like
 *  the cached plan and the feature switches: someone else's is never shown, and signing
 *  out forgets it (localData.ts). */
import { getMembership } from '../api'
import { accountId } from '../auth'
import { isNative } from '../native'
import type { Membership } from '../types'

const KEY = 'alpeak.membership'
type Cached = { owner: string; membership: Membership }
let memory: Cached | null = null
let inflight: Promise<Membership | null> | null = null
// When it was last read fresh: screens opened right after don't read it again.
let readAt = 0

/** What this account last read, or null before its first read on this device. */
export function cachedMembership(): Membership | null {
  const owner = accountId()
  if (memory?.owner === owner) return memory.membership
  try {
    const raw = localStorage.getItem(KEY)
    const c = raw ? (JSON.parse(raw) as Partial<Cached>) : null
    if (c && c.owner === owner && c.membership && typeof c.membership === 'object') {
      memory = { owner, membership: c.membership }
      return c.membership
    }
  } catch { /* storage blocked or damaged: read from the server */ }
  return null
}

function remember(membership: Membership): void {
  memory = { owner: accountId(), membership }
  try { localStorage.setItem(KEY, JSON.stringify(memory)) } catch { /* storage full or blocked */ }
}

/** Forget what's kept (sign-out, start over). */
export function forgetMembership(): void {
  memory = null
  readAt = 0
  try { localStorage.removeItem(KEY) } catch { /* storage blocked */ }
}

/** Fresh from the server (one request at a time); null when it can't be read.
 *  `maxAgeMs`: what was read that recently is fresh enough (Today opening right after the
 *  app's first read). */
export function fetchMembership(maxAgeMs = 0): Promise<Membership | null> {
  if (maxAgeMs > 0 && memory && memory.owner === accountId() && Date.now() - readAt < maxAgeMs) {
    return Promise.resolve(memory.membership)
  }
  inflight ??= getMembership()
    .then((next) => { remember(next); readAt = Date.now(); void prefetchStore(next); return next })
    .catch(() => null)
    .finally(() => { inflight = null })
  return inflight
}

/** In the phone app, what the store sells is read ahead too: asking Google or Apple takes
 *  a few seconds, so the Membership sheet would open with its options missing. */
async function prefetchStore(m: Membership): Promise<void> {
  if (!isNative || !m.payments || !m.store_user_id || m.tier === 'included' || m.tier === 'owner') return
  try {
    const { prefetchStoreOptions } = await import('../storePurchases')
    prefetchStoreOptions(m.store_user_id)
  } catch { /* the sheet reads them itself */ }
}

/** Read it ahead of time (the app's first load), so it's there when Settings opens. */
export function prefetchMembership(): void {
  void fetchMembership()
}

/** Days from `from` to `to` (ISO dates), whole days. */
function daysBetween(from: string, to: string): number {
  return Math.round((Date.parse(to + 'T12:00:00Z') - Date.parse(from + 'T12:00:00Z')) / 86_400_000)
}

/** How many days before its end the trial's last days start: the Settings row and a line
 *  on Today then say when it ends, so it never ends unnoticed. */
export const TRIAL_ENDING_DAYS = 5
/** How long after the trial ended Today still says so (then only Settings does, so
 *  someone who stays on Free isn't asked every day). */
export const TRIAL_ENDED_DAYS = 7

/** The trial's end, worth a line: its last days ("ending") or just over ("ended"). Only
 *  where this server sells memberships. */
export function trialNudge(m: Membership | null, today: string):
  { kind: 'ending'; on: string } | { kind: 'ended'; on: string } | null {
  // A free month from an invite follows by itself (app/billing/invites.py).
  if (!m?.payments || m.free_months) return null
  if (m.tier === 'trial' && m.trial_ends_on) {
    const left = daysBetween(today, m.trial_ends_on)
    return left >= 0 && left <= TRIAL_ENDING_DAYS ? { kind: 'ending', on: m.trial_ends_on } : null
  }
  if (m.tier === 'free' && m.trial_ended_on) {
    const since = daysBetween(m.trial_ended_on, today)
    return since >= 0 && since <= TRIAL_ENDED_DAYS ? { kind: 'ended', on: m.trial_ended_on } : null
  }
  return null
}
