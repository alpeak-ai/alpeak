import type { Integration, Integrations } from '../types'

/** The providers this device can connect: a phone health store (read by the phone app,
 *  the website can't reach it) only in the app on its own platform: Apple Health on an
 *  iPhone, Health Connect on Android. `platform` is the app's ('ios' | 'android'), or
 *  null on the website. */
export function forThisDevice(i: Integrations, platform: string | null): Integrations {
  const providers = i.providers.filter((p) => p.connect_method !== 'phone_app' || (platform !== null && p.platform === platform))
  return { ...i, providers }
}

/** A failed sync's reason, without the server's "import failed:" prefix. */
export function syncFailureReason(detail: string): string {
  return detail.replace(/^\w+ failed: /, '') || 'Try again later.'
}

const CAPABILITY_LABEL: Record<string, string> = {
  workouts: 'Workouts',
  recovery: 'Sleep & recovery',
  send_workouts: 'Sends your plan',
}

/** What a provider brings, in the athlete's words ("Workouts · Sleep & recovery"). */
export function capabilityLine(p: Integration): string {
  return p.capabilities.map((c) => CAPABILITY_LABEL[c] ?? c).join(' · ')
}
