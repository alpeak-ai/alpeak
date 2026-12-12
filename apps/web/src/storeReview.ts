/** The App Store / Play Store rating prompt, in the phone app only. Shown once, on the
 *  workout after the "How do you like Alpeak so far?" ask (Feedback.tsx), whatever the
 *  answer was: the stores don't allow asking only people who liked it. At most every 120
 *  days from this device; Apple and Google also decide whether it appears at all (Apple:
 *  3 times a year at most). An older phone app without the plugin (a live-updated web
 *  bundle) simply skips it. Kept free of Lingui macros. */
import { Capacitor } from '@capacitor/core'
import { InAppReview } from '@capacitor-community/in-app-review'
import { isNative } from './native'

const READY_KEY = 'alpeak.store-review-ready'
const ASKED_KEY = 'alpeak.store-review-asked'
const EVERY_MS = 120 * 24 * 3600 * 1000

function read(key: string): number | null {
  try {
    const v = Number(localStorage.getItem(key))
    return Number.isFinite(v) && v > 0 ? v : null
  } catch { return null }
}

function write(key: string, value: number): void {
  try { localStorage.setItem(key, String(value)) } catch { /* private mode: never asked */ }
}

/** The in-app ask was just shown: the store prompt may come after the next workout. */
export function storeReviewReady(now: number = Date.now()): void {
  if (isNative) write(READY_KEY, now)
}

/** Should the store prompt show now? (Exported for tests.) */
export function storeReviewDue(ready: number | null, asked: number | null, now: number): boolean {
  if (ready === null) return false
  if (asked !== null && now - asked < EVERY_MS) return false
  return asked === null || ready > asked
}

/** A workout was just saved and the in-app ask isn't showing this time. */
export function maybeAskStoreReview(now: number = Date.now()): void {
  if (!isNative || !Capacitor.isPluginAvailable('InAppReview')) return
  if (!storeReviewDue(read(READY_KEY), read(ASKED_KEY), now)) return
  write(ASKED_KEY, now)
  // Once the "Workout logged" toast is gone (store.tsx: 2.6 s).
  window.setTimeout(() => { InAppReview.requestReview().catch(() => { /* not shown */ }) }, 2800)
}
