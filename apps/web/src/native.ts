/** The store app (DESIGN.md §16 step 8): the web build running inside the Capacitor
 *  iOS/Android shell. Everything native-only branches on `isNative`, so the web app and
 *  PWA behave exactly as before. */
import { Capacitor } from '@capacitor/core'

export const isNative = Capacitor.isNativePlatform()

/** 'ios' | 'android' in the app, null on the website. */
export const nativePlatform: string | null = isNative ? Capacitor.getPlatform() : null

/** Bundle id on both stores; also the private URI scheme the sign-in page returns to
 *  (RFC 8252 §7.1). Keep in sync with capacitor.config.ts, the Android intent filter and
 *  the iOS URL type. */
export const APP_ID = 'ai.alpeak.app'

/** Where the provider sends the app back after sign-in / sign-out. */
export const NATIVE_REDIRECT_URI = `${APP_ID}:/auth/callback`
export const NATIVE_POST_LOGOUT_URI = `${APP_ID}:/auth/signed-out`
