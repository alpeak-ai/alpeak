/** The last membership read in this app session. Kept here, and read when the app opens
 *  (prefetchMembership), so Settings shows its Membership row at once instead of it
 *  popping in a moment after the screen. Signing out or in reloads the app, so it never
 *  outlives an account. */
import { getMembership } from '../api'
import type { Membership } from '../types'

let cached: Membership | null = null
let inflight: Promise<Membership | null> | null = null

/** What was last read, or null before the first read. */
export function cachedMembership(): Membership | null {
  return cached
}

/** Fresh from the server (one request at a time); null when it can't be read. */
export function fetchMembership(): Promise<Membership | null> {
  inflight ??= getMembership()
    .then((next) => { cached = next; return next })
    .catch(() => null)
    .finally(() => { inflight = null })
  return inflight
}

/** Read it ahead of time (the app's first load), so it's there when Settings opens. */
export function prefetchMembership(): void {
  void fetchMembership()
}
