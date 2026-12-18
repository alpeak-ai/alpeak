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
import { NATIVE_POST_LOGOUT_URI, NATIVE_REDIRECT_URI } from './native'

// Android reports the sheet closed when the app comes back to the front, which can be a
// moment before the return URL arrives: wait this long before treating it as cancelled.
const CLOSED_GRACE_MS = 1500

/** Whether a URL the OS handed to the app is one of its two sign-in return addresses.
 *  Any other app or web page can open the app's private scheme with a path of its own
 *  choosing, so nothing else is passed on to the sign-in code. */
export function isAuthReturnUrl(url: string, returns: string[] = [NATIVE_REDIRECT_URI, NATIVE_POST_LOGOUT_URI]): boolean {
  return returns.some((base) => url === base || url.startsWith(`${base}?`) || url.startsWith(`${base}#`))
}

class SystemBrowserWindow implements IWindow {
  private cleanup: (() => void) | null = null

  async navigate({ url }: NavigateParams): Promise<NavigateResponse> {
    // Opening the sheet sends the app to the background, where a downloaded update would
    // otherwise switch in and reload the page waiting for the sign-in.
    const release = await holdSwitch()
    return new Promise<NavigateResponse>((resolve, reject) => {
      let done = false
      let closedTimer: ReturnType<typeof setTimeout> | undefined
      const finish = (fn: () => void) => {
        if (done) return
        done = true
        if (closedTimer) clearTimeout(closedTimer)
        this.close()
        fn()
      }
      const urlListener = App.addListener('appUrlOpen', ({ url: back }) => {
        if (isAuthReturnUrl(back)) finish(() => resolve({ url: back }))
      })
      const closedListener = Browser.addListener('browserFinished', () => {
        closedTimer = setTimeout(() => finish(() => reject(new Error('Sign-in closed'))), CLOSED_GRACE_MS)
      })
      this.cleanup = () => {
        release()
        void urlListener.then((l) => l.remove())
        void closedListener.then((l) => l.remove())
        void Browser.close().catch(() => { /* already closed (Android) */ })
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
  async prepare(): Promise<IWindow> {
    return new SystemBrowserWindow()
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
