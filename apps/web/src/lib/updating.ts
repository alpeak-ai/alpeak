import { t } from '@lingui/core/macro'

/** Riding out a deploy (zero-downtime deploys, plan 2026-11-29, PR 2).
 *
 *  While a new release starts, the API can be unreachable for a few seconds: the web
 *  server or the hosting proxy then answers 502, 503 (not the API's own JSON) or 504. A read (GET/HEAD) is retried with a growing pause for up to about
 *  a minute, and the app shows "updating" meanwhile instead of an error. A write is never
 *  repeated on its own (it may have reached the server): it fails at once with
 *  `UpdatingError`, whose message tells the athlete to try again in a moment. */

/** Pauses between tries of a read: about a minute in all. */
export const RETRY_DELAYS_MS = [500, 1000, 2000, 3000, 4000, 5000, 5000, 8000, 10000, 10000, 10000]

/** In the app's language, read when the error is made. */
export const updatingMessage = () => t`Alpeak is updating. Try again in a few seconds.`

/** A write refused while the API restarts; nothing was saved by this attempt. */
export class UpdatingError extends Error {
  constructor() {
    super(updatingMessage())
    this.name = 'UpdatingError'
  }
}

type Listener = (updating: boolean) => void
const listeners = new Set<Listener>()
let waiting = 0

/** Is a request waiting for the API to come back right now? */
export function isUpdating(): boolean {
  return waiting > 0
}

export function onUpdatingChange(listener: Listener): () => void {
  listeners.add(listener)
  return () => listeners.delete(listener)
}

function setWaiting(delta: number) {
  const before = waiting > 0
  waiting = Math.max(0, waiting + delta)
  if (before !== waiting > 0) listeners.forEach((l) => l(waiting > 0))
}

/** The API isn't there (restarting), as opposed to the API answering with an error. The
 *  web server marks its own stand-in answer; a 503 the API sends itself is JSON without
 *  that mark (the coach offline, the database down) and is passed on as it is. */
export function apiUnreachable(res: Response): boolean {
  if (res.status === 502 || res.status === 504) return true
  if (res.status !== 503) return false
  if (res.headers.get('x-alpeak-updating')) return true
  return !(res.headers.get('content-type') ?? '').includes('application/json')
}

const sleep = (ms: number) => new Promise((resolve) => setTimeout(resolve, ms))

/** `fetch`, riding out a restarting API (see the file comment). */
export async function retryingFetch(input: string, init: RequestInit = {}, delays = RETRY_DELAYS_MS): Promise<Response> {
  const method = (init.method ?? 'GET').toUpperCase()
  const read = method === 'GET' || method === 'HEAD'
  let counted = false
  try {
    for (let attempt = 0; ; attempt++) {
      // A failed connection (no network) is the offline path (queued logs, cached
      // screens), not a deploy: during one, the web server and the hosting proxy still
      // answer, with the codes below.
      const res = await fetch(input, init)
      if (!apiUnreachable(res)) return res
      if (!read) throw new UpdatingError()
      if (attempt >= delays.length) return res
      if (!counted) { counted = true; setWaiting(1) }
      await sleep(delays[attempt])
    }
  } finally {
    if (counted) setWaiting(-1)
  }
}

const RELOADED_KEY = 'alpeak.reloadedForUpdate'

/** An open tab that asks for a file of the previous release (a screen loaded later) after
 *  a deploy: reload once onto the new one instead of showing a broken screen. */
export function reloadOnStaleBuild(): void {
  window.addEventListener('vite:preloadError', (event) => {
    let reloaded = false
    try { reloaded = sessionStorage.getItem(RELOADED_KEY) === '1' } catch { /* private mode */ }
    if (reloaded) return // already tried once this tab: let the error show
    event.preventDefault()
    try { sessionStorage.setItem(RELOADED_KEY, '1') } catch { /* private mode */ }
    window.location.reload()
  })
  // A page that loaded fine clears the mark, so the next deploy may reload again.
  window.addEventListener('load', () => {
    setTimeout(() => { try { sessionStorage.removeItem(RELOADED_KEY) } catch { /* private mode */ } }, 10_000)
  })
}
