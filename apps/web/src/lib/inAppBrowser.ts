import { isNative } from '../native'

/** A page opened inside another app (a link tapped in Instagram, Facebook, LinkedIn...).
 *  Google refuses to sign anyone in there ("disallowed_useragent"), so its button would
 *  only lead to an error page; Apple and the emailed code work. Those browsers name
 *  their app, or give themselves away: "; wv" on Android, no "Safari/" on an iPhone. */
export function inAppBrowser(): boolean {
  if (isNative) return false // our own app signs in through the phone's browser
  const ua = navigator.userAgent
  if (/Instagram|FBAN|FBAV/.test(ua) || /Android.*; wv\)/.test(ua)) return true
  // From the home screen, an iPhone leaves "Safari/" out too.
  const homeScreen = (navigator as { standalone?: boolean }).standalone === true
  return /iPhone|iPad|iPod/.test(ua) && !/Safari\//.test(ua) && !homeScreen
}
