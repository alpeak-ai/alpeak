/** `X-Alpeak-Client` on every API call: which app and version this is, so Admin > Versions
 *  shows what people really run (services/api/app/app_clients.py).
 *
 *  Website: `platform=web; bundle=<version>`. Phone app: also the store app's own version
 *  (`app`, known once Capacitor answers) and its native parts (`shell`, kept by
 *  liveUpdate.ts when the built-in bundle runs). */
import { App } from '@capacitor/app'
import { isNative, nativePlatform } from '../native'

export const CLIENT_HEADER = 'X-Alpeak-Client'
const SHELL_KEY = 'alpeak.nativeShell'

let storeVersion: string | null = null
if (isNative) {
  App.getInfo().then((i) => { storeVersion = i.version }).catch(() => { /* older app build */ })
}

/** The header's value, or null on a phone until its store version is known. */
export function clientHeader(): string | null {
  if (!isNative) return `platform=web; bundle=${__APP_VERSION__}`
  if (!storeVersion || !nativePlatform) return null
  let shell = ''
  try { shell = localStorage.getItem(SHELL_KEY) ?? '' } catch { /* storage blocked */ }
  return `platform=${nativePlatform}; app=${storeVersion}; bundle=${__APP_VERSION__}${shell ? `; shell=${shell}` : ''}`
}
