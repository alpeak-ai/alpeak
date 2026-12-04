import { useEffect, useState } from 'react'
import type { MessageDescriptor } from '@lingui/core'
import { msg, t } from '@lingui/core/macro'
import { i18n } from '../i18n'
import type { Tab } from '../store'
import { Icon } from './ui/Icon'

/** What a tab is for, said once: the first time it opens after the first plan (in place of
 *  the old five-card tour). Gone for good once closed or left; Settings still replays the
 *  tour. Kept on this device only: a hint seen twice costs nothing. */
const HINTS: Partial<Record<Tab, MessageDescriptor>> = {
  plan: msg`Your weeks of training. Tap a workout to see it, or "Why this plan?" for the reasons.`,
  coach: msg`Say how you feel or what changed in your week. I'll suggest changes and you choose what to keep.`,
  profile: msg`Under Level, pick what you can already do, so your workouts start at the right step.`,
}

const key = (tab: Tab) => `alpeak.tabHint.${tab}`
function seen(tab: Tab): boolean {
  try { return localStorage.getItem(key(tab)) === '1' } catch { return true }
}
function markSeen(tab: Tab) {
  try { localStorage.setItem(key(tab), '1') } catch { /* private mode: shows again, harmless */ }
}

export function TabHint({ tab }: { tab: Tab }) {
  const [open, setOpen] = useState<Tab | null>(null)
  useEffect(() => {
    if (!HINTS[tab] || seen(tab)) { setOpen(null); return }
    setOpen(tab)
    // Leaving the tab counts as read.
    return () => markSeen(tab)
  }, [tab])
  const text = open ? HINTS[open] : undefined
  if (!open || !text) return null
  return (
    <div className="tab-hint" role="status" data-testid="tab-hint">
      <span className="flow-coach-ic" aria-hidden="true"><Icon name="coach" size={15} /></span>
      <span className="grow">{i18n._(text)}</span>
      <button aria-label={t`Close`} onClick={() => { markSeen(open); setOpen(null) }}><Icon name="close" size={16} /></button>
    </div>
  )
}
