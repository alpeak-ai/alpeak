import type { Integration } from '../types'
import type { MessageDescriptor } from '@lingui/core'
import { msg, t } from '@lingui/core/macro'
import { i18n } from '../i18n'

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
