/** PR previews open as a fresh new member (services/api/app/coach/test_member.py).
 *
 *  A preview runs on the shared token, so whoever opens it is the owner. When the server
 *  says `new_member` (GET /auth/config), the app asks it for a throwaway member at start,
 *  keeps its id here and sends it as `X-Test-Member` on every call: consent, setup and the
 *  first plan look exactly as they do for someone new. "Start over" ends it and the next
 *  load starts another. `?as=owner` in the address opens the preview as the owner again
 *  (Admin, owner settings); `?as=member` goes back. Kept free of Lingui macros: e2e specs
 *  import it. */

const KEY = 'coach.test-member'
const OWNER_KEY = 'coach.preview-owner'

export const TEST_MEMBER_HEADER = 'X-Test-Member'
export const TEST_MEMBER_ENDED = 'test_member_ended'

function read(key: string): string | null {
  try {
    return localStorage.getItem(key)
  } catch {
    return null
  }
}

function write(key: string, value: string | null): void {
  try {
    if (value === null) localStorage.removeItem(key)
    else localStorage.setItem(key, value)
  } catch { /* private mode: lasts this page only */ }
}

// Without storage (private mode) the id lasts this page only.
let memo: string | null = null
let stored = true

/** The test member this browser acts as, or null. Read fresh each time, so every tab
 *  follows the one another tab just started. */
export function testMemberId(): string | null {
  if (!stored) return memo
  try {
    return localStorage.getItem(KEY)
  } catch {
    return memo
  }
}

export function setTestMember(id: string | null): void {
  memo = id
  try {
    if (id === null) localStorage.removeItem(KEY)
    else localStorage.setItem(KEY, id)
    stored = true
  } catch {
    stored = false
  }
}

/** `?as=owner` / `?as=member` in the address: remembered, then taken out of it. */
export function wantsOwner(): boolean {
  const params = new URLSearchParams(window.location.search)
  const as = params.get('as')
  if (as === 'owner' || as === 'member') {
    write(OWNER_KEY, as === 'owner' ? '1' : null)
    params.delete('as')
    const rest = params.toString()
    window.history.replaceState(null, '', window.location.pathname + (rest ? `?${rest}` : '') + window.location.hash)
  }
  return read(OWNER_KEY) === '1'
}
