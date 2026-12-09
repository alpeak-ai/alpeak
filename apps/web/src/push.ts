/** Notifications from the coach, in the phone app only (server: app/push.py).
 *
 *  Rare by design: the server sends one only when the coach changed this person's week or
 *  asks a checkpoint question, at most two a week, never at night. This file asks the
 *  phone's permission when the person says yes in the app (never at launch: iOS asks only
 *  once), hands the phone's token and time zone to the server, opens the right tab when a
 *  notification is tapped, and tells the server when the app goes off screen (so a reply
 *  the coach finishes after they left comes as a notification).
 *
 *  Android needs the app built with the Firebase project's google-services.json; nothing
 *  registers unless the server says it sends notifications (`sends_push`). */
import { App } from '@capacitor/app'
import { PushNotifications } from '@capacitor/push-notifications'
import { t } from '@lingui/core/macro'
import { addPushDevice, getAccountSettings, removePushDevice, setAppVisible } from './api'
import { isNative, nativePlatform } from './native'

export type PushPermission = 'granted' | 'denied' | 'prompt' | 'unavailable'

/** The person answered the in-app ask (yes or not now): it isn't shown again. */
const ASKED_KEY = 'alpeak.pushAsked'
/** This phone's token, to forget it on the server when signing out. */
const TOKEN_KEY = 'alpeak.pushToken'

let started = false
let serverSends: boolean | null = null

function read(key: string): string | null {
  try { return localStorage.getItem(key) } catch { return null }
}
function write(key: string, value: string | null): void {
  try { if (value === null) localStorage.removeItem(key); else localStorage.setItem(key, value) } catch { /* private mode */ }
}

/** Does this server send notifications (and is this the phone app)? */
export async function pushOffered(): Promise<boolean> {
  if (!isNative) return false
  if (serverSends === null) {
    try { serverSends = !!(await getAccountSettings()).sends_push } catch { return false }
  }
  return serverSends
}

export async function pushPermission(): Promise<PushPermission> {
  if (!isNative) return 'unavailable'
  try {
    const { receive } = await PushNotifications.checkPermissions()
    if (receive === 'granted') return 'granted'
    if (receive === 'denied') return 'denied'
    return 'prompt'
  } catch {
    return 'unavailable'
  }
}

export function pushAsked(): boolean {
  return read(ASKED_KEY) !== null
}

export function markPushAsked(answer: 'yes' | 'later'): void {
  write(ASKED_KEY, answer)
}

async function register(): Promise<void> {
  if (nativePlatform === 'android') {
    await PushNotifications.createChannel({
      id: 'coach', name: t`From your coach`, importance: 3, visibility: 0,
    }).catch(() => {})
  }
  await PushNotifications.register()
}

/** The phone's own permission prompt, then registration. True when allowed. */
export async function askPush(): Promise<boolean> {
  if (!(await pushOffered())) return false
  try {
    const { receive } = await PushNotifications.requestPermissions()
    if (receive !== 'granted') return false
    await register()
    return true
  } catch {
    return false
  }
}

/** Once per launch: listeners, and a fresh token when notifications are already allowed.
 *  `open` gets the app path a tapped notification points to ("/today", "/coach"). */
export function startPush(open: (path: string) => void): void {
  if (!isNative || started) return
  started = true
  void PushNotifications.addListener('registration', ({ value }) => {
    write(TOKEN_KEY, value)
    const zone = Intl.DateTimeFormat().resolvedOptions().timeZone ?? ''
    void addPushDevice(value, nativePlatform ?? '', zone).catch(() => {})
  })
  void PushNotifications.addListener('pushNotificationActionPerformed', ({ notification }) => {
    const route = (notification.data as { route?: unknown } | undefined)?.route
    if (typeof route === 'string' && route.startsWith('/')) open(route)
  })
  void App.addListener('appStateChange', ({ isActive }) => { void setAppVisible(isActive).catch(() => {}) })
  void (async () => {
    if (await pushOffered() && (await pushPermission()) === 'granted') await register().catch(() => {})
  })()
}

/** Signing out: this phone stops getting the account's notifications. */
export async function forgetPushDevice(): Promise<void> {
  const token = read(TOKEN_KEY)
  if (!isNative || !token) return
  write(TOKEN_KEY, null)
  await removePushDevice(token).catch(() => {})
}
