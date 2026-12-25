/** Sign-in inside the store app (DESIGN.md §14).
 *
 *  The provider's page opens in the system browser sheet (SFSafariViewController on iOS,
 *  Custom Tabs on Android), never in the app's own web view: passkeys and social sign-in
 *  work there, and the app never sees a password (RFC 8252). The provider sends the
 *  browser back to the app's private scheme (`NATIVE_REDIRECT_URI`); the OS hands that URL
 *  to the app, which finishes the PKCE exchange. oidc-client-ts drives this as a "popup"
 *  whose window is the system browser. */
import { App } from '@capacitor/app'
import { Browser } from '@capacitor/browser'
import type { INavigator, IWindow, NavigateParams, NavigateResponse } from 'oidc-client-ts'

import { t } from '@lingui/core/macro'
import { holdSwitch } from './liveUpdate'
import { nativePlatform, NATIVE_POST_LOGOUT_URI, NATIVE_REDIRECT_URI } from './native'

// Android reports the sheet closed when the app comes back to the front, which can be a
// moment before the return URL arrives: wait this long before offering the buttons again.
// A return URL that comes later still signs the person in (onLateReturn).
const CLOSED_GRACE_MS = 1500

/** Pauses between tries while the phone gives the app its connection back. */
const OFFLINE_RETRY_MS = [200, 500, 1000, 2000, 3000]

/** The sign-in sheet was closed, as far as the phone says: nothing went wrong. */
export class SignInClosed extends Error {
  constructor() {
    super('Sign-in closed')
    this.name = 'SignInClosed'
  }
}

/** Run a read again while it gets no answer at all. Android cuts an app in the background
 *  off the network, and the sign-in return URL reaches the app just before it is let back
 *  on, so the first request after the sheet can fail on a perfectly good connection. */
export async function untilAnswered<T>(read: () => Promise<T>): Promise<T> {
  for (const pause of OFFLINE_RETRY_MS) {
    try {
      return await read()
    } catch (err) {
      if (!(err instanceof TypeError)) throw err // fetch throws a TypeError for "no answer"
      await new Promise((r) => setTimeout(r, pause))
    }
  }
  return read()
}

/** Wait for the sign-in server to answer before using a return URL: its code works once,
 *  so the exchange itself can't be tried again. */
export async function whenReachable(issuer: string): Promise<void> {
  const url = `${issuer.replace(/\/$/, '')}/.well-known/openid-configuration`
  await untilAnswered(() => fetch(url, { cache: 'no-store' })).catch(() => { /* the exchange says so */ })
}

/** Whether a URL the OS handed to the app is one of its two sign-in return addresses.
 *  Any other app or web page can open the app's private scheme with a path of its own
 *  choosing, so nothing else is passed on to the sign-in code. */
export function isAuthReturnUrl(url: string, returns: string[] = [NATIVE_REDIRECT_URI, NATIVE_POST_LOGOUT_URI]): boolean {
  return returns.some((base) => url === base || url.startsWith(`${base}?`) || url.startsWith(`${base}#`))
}

/** Sheets a sign-in or sign-out is still waiting on. */
let sheets = 0

/** A sign-in return URL nobody is waiting for any more: the phone said the sheet was
 *  closed, or the app reloaded meanwhile. */
export function onLateReturn(fn: (url: string) => void): void {
  void App.addListener('appUrlOpen', ({ url }) => {
    if (sheets === 0 && isAuthReturnUrl(url, [NATIVE_REDIRECT_URI])) fn(url)
  })
}

class SystemBrowserWindow implements IWindow {
  private cleanup: (() => void) | null = null

  constructor(private issuer: string) {}

  async navigate({ url }: NavigateParams): Promise<NavigateResponse> {
    // Opening the sheet sends the app to the background, where a downloaded update would
    // otherwise switch in and reload the page waiting for the sign-in.
    const release = await holdSwitch()
    // Only this page's own way back counts. The phone keeps a return URL nobody listened
    // for and hands it to the next listener: a sign-out's must not end the next sign-in.
    const returnTo = new URL(url).searchParams.has('post_logout_redirect_uri') ? NATIVE_POST_LOGOUT_URI : NATIVE_REDIRECT_URI
    return new Promise<NavigateResponse>((resolve, reject) => {
      let done = false
      let returned = false
      sheets++
      let closedTimer: ReturnType<typeof setTimeout> | undefined
      const finish = (fn: () => void) => {
        if (done) return
        done = true
        if (closedTimer) clearTimeout(closedTimer)
        this.close()
        fn()
      }
      const urlListener = App.addListener('appUrlOpen', ({ url: back }) => {
        if (!isAuthReturnUrl(back, [returnTo])) return
        returned = true
        finish(() => resolve(
          returnTo === NATIVE_REDIRECT_URI ? whenReachable(this.issuer).then(() => ({ url: back })) : { url: back },
        ))
      })
      const closedListener = Browser.addListener('browserFinished', () => {
        closedTimer = setTimeout(() => finish(() => reject(new SignInClosed())), CLOSED_GRACE_MS)
      })
      this.cleanup = () => {
        release()
        sheets--
        void urlListener.then((l) => l.remove())
        void closedListener.then((l) => l.remove())
        // iOS leaves the sheet up when the return URL arrives. Android has taken it down by
        // then (asking again can reopen the page), and one only reported closed is left
        // alone: the person may still be on it.
        if (returned && nativePlatform === 'ios') void Browser.close().catch(() => { /* already closed */ })
      }
      Browser.open({ url, presentationStyle: 'popover' }).catch((err: unknown) =>
        finish(() => reject(err instanceof Error ? err : new Error(t`Couldn't open the sign-in page.`))),
      )
    })
  }

  close(): void {
    const fn = this.cleanup
    this.cleanup = null
    fn?.()
  }
}

export class SystemBrowserNavigator implements INavigator {
  constructor(private issuer: string) {}

  async prepare(): Promise<IWindow> {
    return new SystemBrowserWindow(this.issuer)
  }

  async callback(): Promise<void> {
    // The return URL reaches the app through `appUrlOpen`, not a page load.
  }
}

/** The sign-in return URL the app was cold-started with, if any (the OS can close the app
 *  while the browser sheet is open). */
export async function launchCallbackUrl(): Promise<string | null> {
  try {
    const launch = await App.getLaunchUrl()
    return launch?.url && isAuthReturnUrl(launch.url, [NATIVE_REDIRECT_URI]) ? launch.url : null
  } catch {
    return null
  }
}
