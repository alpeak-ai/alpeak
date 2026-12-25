/** Account sign-in (DESIGN.md §14).
 *
 *  The server says at `GET /auth/config` whether this deployment signs in with an account
 *  (OpenID Connect, ZITADEL) or runs on the shared token its proxy adds. With an account,
 *  the app signs in at the provider's own page (PKCE, no password ever reaches us), keeps
 *  the session in this browser and sends the access token on every API call.
 *
 *  In the store app (src/native.ts) the provider's page opens in the system browser and
 *  returns to the app's private scheme, under the provider's native client when the
 *  server names one (src/nativeAuth.ts). */
import { UserManager, WebStorageStateStore, type User } from 'oidc-client-ts'

import { API_URL } from './apiUrl'
import { currentLocale } from './i18n'
import { forgetLocalData, forgetOnForcedSignOut, forgetOtherAccounts } from './localData'
import { inAppBrowser } from './lib/inAppBrowser'
import { isNative, NATIVE_POST_LOGOUT_URI, NATIVE_REDIRECT_URI } from './native'
import { launchCallbackUrl, onLateReturn, SystemBrowserNavigator, untilAnswered, whenReachable } from './nativeAuth'
import { syncQueue } from './offlineQueue'
import { retryingFetch } from './lib/updating'
import { setTestMember, testMemberId, wantsOwner } from './testMember'

export type AuthConfig = {
  mode: 'oidc' | 'token'
  issuer: string
  client_id: string
  /** The provider's client for the store app (private-scheme redirect); '' = same as web. */
  native_client_id?: string
  /** One-tap buttons ("Continue with Apple"), each straight to that provider. */
  sign_in_options?: SignInOption[]
  /** A preview: open as a fresh new member (testMember.ts). */
  new_member?: boolean
  /** The server sends email (a "you're in" once someone waiting is let in). */
  emails?: boolean
  /** The new look is out for everyone: the first screen, seen with no account, has it too. */
  new_look?: boolean
}

export type SignInOption = { kind: 'apple' | 'google'; idp_id: string }

const BASE_SCOPE = 'openid profile email offline_access'

export const CALLBACK_PATH = '/auth/callback'
const CONFIG_CACHE = 'auth-config'

let manager: UserManager | null = null
let current: User | null = null
let onSignedOut: (() => void) | null = null
let onSignedIn: (() => void) | null = null
let options: SignInOption[] = []
let emails = false
let newLook = false
let previewGuest = false

function readCachedConfig(): AuthConfig | null {
  try {
    const raw = localStorage.getItem(CONFIG_CACHE)
    return raw ? (JSON.parse(raw) as AuthConfig) : null
  } catch {
    return null
  }
}

async function loadConfig(): Promise<AuthConfig> {
  try {
    const res = await retryingFetch(`${API_URL}/auth/config`)
    if (!res.ok) throw new Error(`HTTP ${res.status}`)
    const cfg = (await res.json()) as AuthConfig
    try { localStorage.setItem(CONFIG_CACHE, JSON.stringify(cfg)) } catch { /* private mode */ }
    return cfg
  } catch {
    // Offline start: keep the last known setup so a signed-in session still works.
    return readCachedConfig() ?? { mode: 'token', issuer: '', client_id: '' }
  }
}

/** Before signing in there is no one to look a switch up for: is new_look on for everyone? */
export const newLookForAll = (): boolean => newLook

/** `guest`: a preview not "signed in" yet as its throwaway member (testMember.ts). */
export type AuthState = { mode: 'token'; guest?: boolean } | { mode: 'oidc'; signedIn: boolean }

/** Start auth: finish a sign-in redirect if this is one, then report the state. */
export async function initAuth(): Promise<AuthState> {
  const cfg = await loadConfig()
  newLook = !!cfg.new_look
  if (cfg.mode !== 'oidc' || !cfg.issuer || !cfg.client_id) {
    // A preview opens like the real app for someone new: setup first, and "signing in"
    // at the end starts its throwaway member (signIn below).
    previewGuest = !!cfg.new_member && !wantsOwner()
    if (!previewGuest) setTestMember(null)
    return previewGuest && !testMemberId() ? { mode: 'token', guest: true } : { mode: 'token' }
  }
  emails = !!cfg.emails
  options = (cfg.sign_in_options ?? []).filter((o) => o.kind === 'apple' || (o.kind === 'google' && !inAppBrowser()))
  const origin = window.location.origin
  const settings = {
    authority: cfg.issuer,
    client_id: cfg.client_id,
    redirect_uri: origin + CALLBACK_PATH,
    // Exactly the origin, as registered at the provider (it matches post-logout URIs exactly).
    post_logout_redirect_uri: origin,
    response_type: 'code',
    scope: BASE_SCOPE,
    automaticSilentRenew: true,
    userStore: new WebStorageStateStore({ store: window.localStorage }),
  }
  manager = isNative
    ? new UserManager(
        {
          ...settings,
          client_id: cfg.native_client_id || cfg.client_id,
          redirect_uri: NATIVE_REDIRECT_URI,
          post_logout_redirect_uri: NATIVE_POST_LOGOUT_URI,
          popup_redirect_uri: NATIVE_REDIRECT_URI,
          popup_post_logout_redirect_uri: NATIVE_POST_LOGOUT_URI,
        },
        undefined,
        new SystemBrowserNavigator(cfg.issuer),
      )
    : new UserManager(settings)
  manager.events.addUserLoaded((u) => { current = u })
  manager.events.addUserSignedOut(() => { current = null; forgetOnForcedSignOut(); onSignedOut?.() })
  const m = manager
  /** The session can't be refreshed (expired, revoked): it is removed from this device,
   *  so a reload doesn't bring it back, and the app asks to sign in again. */
  const endSession = () => {
    current = null
    void m.removeUser()
    forgetOnForcedSignOut()
    onSignedOut?.()
  }
  manager.events.addSilentRenewError((err) => {
    if (renewRefused(err)) { endSession(); return }
    // Offline, or the provider didn't answer: the session is still good. One more try
    // in a little while instead of signing the person out of a working session.
    window.setTimeout(() => {
      void m.signinSilent().then((u) => { if (u) current = u }).catch((e) => { if (renewRefused(e)) endSession() })
    }, RENEW_RETRY_MS)
  })

  const coldStartCallback = isNative ? await launchCallbackUrl() : null
  if (coldStartCallback) {
    try {
      await whenReachable(cfg.issuer)
      current = await manager.signinRedirectCallback(coldStartCallback)
    } catch {
      current = await manager.getUser()
    }
  } else if (window.location.pathname === CALLBACK_PATH) {
    try {
      current = await manager.signinRedirectCallback()
    } catch {
      current = null
    }
    window.history.replaceState(null, '', safeReturnPath(current?.state))
  } else {
    current = await manager.getUser()
    if (current?.expired) {
      try {
        current = await manager.signinSilent()
      } catch {
        current = null
      }
    }
  }
  if (isNative) {
    onLateReturn((url) => {
      void whenReachable(cfg.issuer)
        .then(() => m.signinRedirectCallback(url))
        .then(signedInOnPhone)
        .catch(() => { /* used already, or an old one: the sign-in buttons are still there */ })
    })
  }
  const signedIn = !!current && !current.expired
  if (signedIn) await forgetOtherAccounts()
  return { mode: 'oidc', signedIn }
}

/** A preview's "sign in": a fresh throwaway member (testMember.ts) when there is none
 *  yet. Fails like a sign-in page that can't be reached. */
async function startNewMember(): Promise<void> {
  if (testMemberId()) return
  const res = await retryingFetch(`${API_URL}/admin/test-member`, { method: 'POST' })
  if (!res.ok) throw new Error(`HTTP ${res.status}`)
  setTestMember(((await res.json()) as { user_id: string }).user_id)
  await forgetOtherAccounts()
}

/** Whether this app has sign-in to offer someone signed out: an account server, or a
 *  preview standing in for one. */
export function canSignIn(): boolean {
  return manager !== null || previewGuest
}

/** The bearer token for API calls, or null (token mode: the proxy adds one). */
export function accessToken(): string | null {
  return current && !current.expired ? current.access_token : null
}

/** Which account the data on this device belongs to: the provider's subject when signed
 *  in, '' in shared-token mode (one athlete) or when signed out. */
export function accountId(): string {
  const test = testMemberId()
  if (test) return `test:${test}`
  return current?.profile.sub ?? ''
}

/** Whether the server emails people (the waiting screen promises a "you're in" email). */
export function serverSendsEmail(): boolean {
  return emails
}

export function signInEnabled(): boolean {
  return manager !== null
}

/** The one-tap providers this deployment offers (Apple first), [] without any. */
export function signInOptions(): SignInOption[] {
  return options
}

async function signedInOnPhone(user: User): Promise<void> {
  current = user
  await forgetOtherAccounts()
  onSignedIn?.()
}

/** Open the provider's sign-in page; with `idpId`, skip it and go straight to that
 *  provider (Apple, Google). ZITADEL reads the choice from a reserved scope. */
export async function signIn(idpId?: string): Promise<void> {
  if (!manager && previewGuest) {
    await startNewMember()
    onSignedIn?.()
    return
  }
  if (!manager) return
  const scope = idpId ? `${BASE_SCOPE} urn:zitadel:iam:org:idp:id:${idpId}` : undefined
  if (isNative) {
    // Resolves once the provider has sent the browser back to the app (or rejects when
    // the sheet is closed), then the app shows the signed-in screens.
    const m = manager
    await untilAnswered(() => m.metadataService.getMetadata())
    await signedInOnPhone(await m.signinPopup({ ui_locales: currentLocale(), ...(scope ? { scope } : {}) }))
    return
  }
  const here = window.location.pathname + window.location.search
  await manager.signinRedirect({ state: here === CALLBACK_PATH ? '/' : here, ui_locales: currentLocale(), ...(scope ? { scope } : {}) })
}

/** Start a fresh sign-in from the sign-in screen (/auth/login) when the one it was
 *  finishing is gone: back to the app's start page afterwards, straight to `idpId` when
 *  the person had picked one. Anything the app keeps on this device (setup answers, the
 *  agreement tick) stays where it is. */
export async function restartSignIn(idpId?: string): Promise<void> {
  if (!manager) await initAuth()
  if (!manager) {
    window.location.assign('/')
    return
  }
  const scope = idpId ? `${BASE_SCOPE} urn:zitadel:iam:org:idp:id:${idpId}` : undefined
  await manager.signinRedirect({ state: '/', ui_locales: currentLocale(), ...(scope ? { scope } : {}) })
}

const RENEW_RETRY_MS = 30_000

/** The provider answered the renew with a refusal (an OAuth error such as invalid_grant),
 *  as opposed to not answering at all. */
export function renewRefused(err: unknown): boolean {
  const code = (err as { error?: unknown } | null)?.error
  return typeof code === 'string' && code.length > 0
}

/** Where to go back to after signing in: a path on this site, nothing else (a value such
 *  as "//elsewhere.example" or "https://…" is not one). */
export function safeReturnPath(state: unknown): string {
  if (typeof state !== 'string' || !/^\/(?![/\\])/.test(state) || /[\u0000-\u001f\\]/.test(state)) return '/'
  return state === CALLBACK_PATH ? '/' : state
}

/** Ask the provider to cancel the refresh token, so a copy of it (a backup, another
 *  program on the device) stops working too. Best effort: offline it just expires. */
async function revokeRefreshToken(m: UserManager): Promise<void> {
  try {
    await m.revokeTokens(['refresh_token'])
  } catch { /* offline, or the provider has no revocation endpoint */ }
}

/** Give a promise at most `ms`; sign-out must not hang on a slow network. */
function within<T>(p: Promise<T>, ms: number): Promise<T | null> {
  return Promise.race([p.catch(() => null), new Promise<null>((r) => setTimeout(() => r(null), ms))])
}

export async function signOut(): Promise<void> {
  if (!manager) return
  const user = current
  // Send workouts logged offline while this account can still send them, then leave
  // nothing of it on the device: the next person to sign in starts clean.
  if (navigator.onLine) await within(syncQueue(), 5000)
  // This phone stops getting the account's notifications (push.ts).
  if (isNative) await within(import('./push').then((m) => m.forgetPushDevice()), 3000)
  await forgetLocalData()
  await within(revokeRefreshToken(manager), 3000)
  current = null
  await manager.removeUser()
  if (isNative) {
    // Purchases made after this belong to whoever signs in next.
    await within(import('./storePurchases').then((m) => m.forgetStoreUser()), 3000)
    // Signed out here already; also end the provider session so the next sign-in asks
    // again. A closed sheet or no connection leaves only that provider session behind.
    try {
      await manager.signoutPopup({ id_token_hint: user?.id_token })
    } catch { /* see above */ }
    onSignedOut?.()
    return
  }
  await manager.signoutRedirect({ id_token_hint: user?.id_token })
}

/** Called when the session ends or the server refuses the token (401). */
export function setSignedOutHandler(fn: () => void): void {
  onSignedOut = fn
}

/** Called when a sign-in finishes without leaving the page (store app). */
export function setSignedInHandler(fn: () => void): void {
  onSignedIn = fn
}

/** The session ended without the athlete asking (the server refused the token, or the
 *  account was deleted). The cached plan goes at once; unsent logs, which carry the
 *  account they belong to (localData.ts), wait for that account to sign back in and are
 *  dropped as soon as another one does. */
export function signedOut(): void {
  if (!manager) return
  const m = manager
  current = null
  forgetOnForcedSignOut()
  void revokeRefreshToken(m).finally(() => m.removeUser())
  onSignedOut?.()
}
