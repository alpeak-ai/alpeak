import { useEffect, useState } from 'react'
import { plural, t } from '@lingui/core/macro'
import { Trans } from '@lingui/react/macro'

import { getInvite, getInvitedBy } from '../api'
import { inviteCode } from '../cameFrom'
import { useFeature } from '../lib/features'
import { errMsg } from '../lib/sessionOps'
import { useStore } from '../store'
import type { Invite, Membership } from '../types'
import { subscribed, useMembership } from './Membership'
import { Sheet } from './ui/Sheet'

/** Can this person invite friends (server: app/billing/invites.py)? Only where memberships
 *  are sold: a free month means nothing elsewhere. */
export function useCanInvite(): boolean {
  const on = useFeature('invite_friends')
  const [membership] = useMembership(60_000)
  return on && !!membership?.payments
}

/** When their own free month comes, by what they have now. */
function yours(m: Membership): string | null {
  if (m.tier === 'trial') return t`Yours starts when your trial ends.`
  if (m.pass_ends_on) return t`Yours starts when your membership ends.`
  return subscribed(m) ? t`Yours replaces one of your monthly payments.` : null
}

/** Their own link, to send to a friend: through the phone's share menu where there is one
 *  (the Android app's web view has none), or copied. */
export function InviteSheet({ onClose }: { onClose: () => void }) {
  const { toast } = useStore()
  const [invite, setInvite] = useState<Invite | null>(null)
  useEffect(() => {
    let live = true
    getInvite().then((i) => { if (live) setInvite(i) })
      .catch((e: unknown) => { if (live) toast(errMsg(e), 'error') })
    return () => { live = false }
  }, [toast])
  const [membership] = useMembership(60_000)
  const canShare = typeof navigator.share === 'function'

  async function copy(link: string) {
    try { await navigator.clipboard.writeText(link); toast(t`Link copied`) } catch { toast(link) }
  }
  async function share(link: string) {
    try {
      await navigator.share({ text: t`I train with Alpeak. Join with my link: once you've trained on 3 different days, we both get a free month.`, url: link })
    } catch (e) {
      // Closed without picking anyone: nothing to say.
      if (!(e instanceof DOMException && e.name === 'AbortError')) await copy(link)
    }
  }

  const left = invite?.days_left ?? 0
  const earned = invite?.earned ?? 0
  const limit = invite?.limit ?? 0
  return (
    <Sheet title={t`Invite a friend`} onClose={onClose}>
      <div className="invite" data-testid="invite-sheet">
        <p className="detail"><Trans>Once your friend has trained on 3 different days, you both get a free month.</Trans></p>
        {membership && yours(membership) && <p className="detail">{yours(membership)}</p>}
        {canShare && (
          <button className="btn primary block" disabled={!invite} onClick={() => { if (invite) void share(invite.link) }}><Trans>Send my link</Trans></button>
        )}
        <button className={`btn block ${canShare ? 'ghost' : 'primary'}`} disabled={!invite} onClick={() => { if (invite) void copy(invite.link) }}><Trans>Copy my link</Trans></button>
        {invite && (
          <p className="detail muted">
            {earned > 0 ? t`Free months earned by inviting this year: ${earned} of ${limit}.`
              : t`You can earn up to ${limit} free months a year.`}
          </p>
        )}
        {left > 0 && (
          <p className="detail muted" data-testid="invited-left">
            {plural(left, {
              one: 'A friend invited you too: train on # more day and you both get your free month.',
              other: 'A friend invited you too: train on # more days and you both get your free month.',
            })}
          </p>
        )}
      </div>
    </Sheet>
  )
}

/** The way in when a plan is finished (NextPlan.tsx). */
export function InviteButton() {
  const can = useCanInvite()
  const { openSettings } = useStore()
  if (!can) return null
  return <button className="btn ghost block invite-each" onClick={() => openSettings('invite')}><Trans>Invite a friend: a free month each</Trans></button>
}

/** On the first screen, for someone who opened a friend's link: who invited them, and what
 *  for. Nothing for a link that isn't one. */
export function InvitedLine() {
  const [by, setBy] = useState<{ name: string; free_days: number } | null>(null)
  useEffect(() => {
    const code = inviteCode()
    if (!code) return
    let live = true
    getInvitedBy(code).then((b) => { if (live) setBy(b) }).catch(() => { /* not an invite */ })
    return () => { live = false }
  }, [])
  if (!by) return null
  const { name, free_days: days } = by
  return (
    <p className="welcome-invite" data-testid="invited-line">
      {name ? t`${name} invited you.` : t`A friend invited you.`}{' '}
      {days > 0 && <>{plural(days, { one: 'Your first day is free, no card needed.', other: 'Your first # days are free, no card needed.' })}{' '}</>}
      {t`Once you've trained on 3 different days, you both get one more month free.`}
    </p>
  )
}
