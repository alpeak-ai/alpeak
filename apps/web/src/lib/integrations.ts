import type { Integration } from '../types'
import type { MessageDescriptor } from '@lingui/core'
import { msg, t } from '@lingui/core/macro'
import { i18n, intlLocale } from '../i18n'

/** A failed sync's reason, without the server's "import failed:" prefix. */
export function syncFailureReason(detail: string): string {
  return detail.replace(/^\w+ failed: /, '') || t`Try again later.`
}

const CAPABILITY_LABEL: Record<string, MessageDescriptor> = {
  workouts: msg`Workouts`,
  recovery: msg`Sleep & recovery`,
  send_workouts: msg`Sends your plan`,
}

/** What a provider brings, in the athlete's words ("Workouts · Sleep & recovery"). */
export function capabilityLine(p: Integration): string {
  return p.capabilities.map((c) => (CAPABILITY_LABEL[c] ? i18n._(CAPABILITY_LABEL[c]) : c)).join(' · ')
}

/** The brands a connected provider asks to credit wherever its data feeds what the app
 *  shows ("Garmin"), once each. Empty when none is connected. */
export function credits(all: { providers: Integration[] } | null): string[] {
  const names = (all?.providers ?? [])
    .filter((p) => (p.state === 'connected' || p.state === 'needs_attention') && p.attribution)
    .map((p) => p.attribution as string)
  return [...new Set(names)]
}

/** "Based in part on data from Garmin.", or '' when no connected provider asks for credit. */
export function creditLine(all: { providers: Integration[] } | null): string {
  const names = credits(all)
  if (!names.length) return ''
  const list = new Intl.ListFormat(intlLocale(), { type: 'conjunction' }).format(names)
  return t`Based in part on data from ${list}.`
}
