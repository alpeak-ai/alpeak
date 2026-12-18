/** The membership this account last read, kept in memory and on the device so Settings
 *  opens with its Membership row already there, instead of the row popping in a moment
 *  after the screen. Read again when the app opens (prefetchMembership) and each time
 *  Settings opens, so it's never stale for long. Carries the account it belongs to, like
 *  the cached plan and the feature switches: someone else's is never shown, and signing
 *  out forgets it (localData.ts). */
import { getMembership } from '../api'
import { accountId } from '../auth'
import type { Membership } from '../types'

const KEY = 'alpeak.membership'
type Cached = { owner: string; membership: Membership }
let memory: Cached | null = null
let inflight: Promise<Membership | null> | null = null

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
  try { localStorage.removeItem(KEY) } catch { /* storage blocked */ }
}

/** Fresh from the server (one request at a time); null when it can't be read. */
export function fetchMembership(): Promise<Membership | null> {
  inflight ??= getMembership()
    .then((next) => { remember(next); return next })
    .catch(() => null)
    .finally(() => { inflight = null })
  return inflight
}

/** Read it ahead of time (the app's first load), so it's there when Settings opens. */
export function prefetchMembership(): void {
  void fetchMembership()
}
