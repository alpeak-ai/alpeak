/** The phone app: a link that opens a new tab on the website (target="_blank": the terms,
 *  the privacy notice, a study, Garmin's policy) does nothing in the app's web view, so it
 *  opens in the system browser sheet instead. Our own pages (/terms.html) come from the
 *  server the app talks to, since the app's own address can't be opened outside it. */
import { Browser } from '@capacitor/browser'

import { API_URL } from './apiUrl'

/** Where `href` lives outside the app, or null when it can't be opened there. */
export function outsideUrl(href: string, api: string = API_URL): string | null {
  if (/^https?:\/\//i.test(href)) return href
  if (!href.startsWith('/') || !/^https?:\/\//i.test(api)) return null
  return new URL(href, api).href
}

export function openNewTabLinksInBrowser(): void {
  document.addEventListener('click', (e) => {
    if (e.defaultPrevented || e.button !== 0) return
    const a = (e.target as Element | null)?.closest?.('a[target="_blank"]')
    const href = a?.getAttribute('href')
    if (!href) return
    const url = outsideUrl(href)
    if (!url) return
    e.preventDefault()
    void Browser.open({ url })
    // Capture: sheets stop clicks from bubbling (so they don't close), which would hide
    // a link inside a sheet (the terms under the purchase options) from a bubbling listener.
  }, true)
}
