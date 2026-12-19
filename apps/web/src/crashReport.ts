/** Crashes in the app reach us like the server's own errors: POST /app-errors logs them
 *  on the server, where error tracking and the alert email pick them up. Only what broke
 *  and where (message, the first lines of the stack, the screen's path, version): never
 *  what was on screen or typed. The server cleans it again like every log line. */
import { reportAppError } from './api'
import { nativePlatform } from './native'

const MAX_PER_PAGE = 5
// Not crashes: offline, a stale build (lib/updating reloads), a browser quirk.
const NOT_OURS = /Failed to fetch|NetworkError|Load failed|dynamically imported module|ResizeObserver loop/i

const sent = new Set<string>()

function stackOf(error: Error, message: string): string {
  const lines = (error.stack ?? '').split('\n')
  // Chrome repeats the message as the stack's first line; Safari doesn't.
  return lines
    .slice(lines[0] === message ? 1 : 0)
    .slice(0, 8)
    .map((line) => line.replaceAll(window.location.origin, '').replace(/\?[^\s:)]*/g, ''))
    .join('\n')
}

export function report(error: unknown): void {
  if (!(error instanceof Error)) return
  const message = `${error.name}: ${error.message}`.slice(0, 300)
  // Only our own code: an extension or a third-party script in the page isn't ours.
  if (NOT_OURS.test(message) || !error.stack?.includes(window.location.origin)) return
  if (sent.has(message) || sent.size >= MAX_PER_PAGE) return
  sent.add(message)
  reportAppError({
    message,
    stack: stackOf(error, message).slice(0, 1500),
    where: window.location.pathname.slice(0, 100),
    platform: nativePlatform ?? 'web',
    version: __APP_VERSION__,
  })
}

export function reportCrashes(): void {
  window.addEventListener('error', (e) => report(e.error))
  window.addEventListener('unhandledrejection', (e) => report(e.reason))
}
