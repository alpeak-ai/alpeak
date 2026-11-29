import type { Integrations } from '../types'

// No translated text here: the browser tests import this file directly.

/** The providers this device can connect: a phone health store (read by the phone app,
 *  the website can't reach it) only in the app on its own platform: Apple Health on an
 *  iPhone, Health Connect on Android. `platform` is the app's ('ios' | 'android'), or
 *  null on the website. */
export function forThisDevice(i: Integrations, platform: string | null): Integrations {
  const providers = i.providers.filter((p) => p.connect_method !== 'phone_app' || (platform !== null && p.platform === platform))
  return { ...i, providers }
}
