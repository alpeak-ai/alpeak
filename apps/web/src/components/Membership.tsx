/** Settings → Membership: what the person has now (trial, Coach, Free), and buying the
 *  monthly membership or a fixed 3, 6 or 12 months paid once (services/api app.billing).
 *
 *  Hidden on servers that take no payments. On Included (given in Admin) it says so and
 *  sells nothing. Buying goes through our
 *  own /pay page (Paddle's checkout) and comes back to /settings?paid=1, where this sheet
 *  opens again and waits for the payment to land (the provider tells our server a few
 *  seconds later). In the phone app nothing is sold: store rules allow purchases there
 *  only through the store, so the sheet shows what the person has and nothing to buy. */
import { useCallback, useEffect, useState } from 'react'
import { Trans } from '@lingui/react/macro'
import { t } from '@lingui/core/macro'

import { getManageUrl, getMembership, startCheckout } from '../api'
import { intlLocale } from '../i18n'
import { errMsg } from '../lib/sessionOps'
import { isNative } from '../native'
import { useStore } from '../store'
import type { Membership } from '../types'
import type { Conn } from './Integrations'
import { Icon } from './ui/Icon'
import { Sheet } from './ui/Sheet'

type Kind = 'monthly' | 'months_3' | 'months_6' | 'months_12'

const OFFERS: { kind: Kind; months: number }[] = [
  { kind: 'months_3', months: 3 }, { kind: 'months_6', months: 6 }, { kind: 'months_12', months: 12 },
]

/** The person's membership, null until loaded (or when it can't be read). */
export function useMembership(): [Membership | null, () => Promise<Membership | null>] {
  const [m, setM] = useState<Membership | null>(null)
  const reload = useCallback(async () => {
    try {
      const next = await getMembership()
      setM(next)
      return next
    } catch {
      return null
    }
  }, [])
  useEffect(() => { void reload() }, [reload])
  return [m, reload]
}

function day(iso: string | null): string {
  if (!iso) return ''
  const d = new Date(iso.length === 10 ? iso + 'T12:00:00' : iso)
  return d.toLocaleDateString(intlLocale(), { day: 'numeric', month: 'short' })
}

function money(p: { amount_minor: number; currency: string } | undefined, months = 1): string {
  if (!p) return ''
  const amount = Math.round(p.amount_minor / months)
  const whole = amount % 100 === 0
  return new Intl.NumberFormat(intlLocale(), {
    style: 'currency', currency: p.currency,
    minimumFractionDigits: whole ? 0 : 2, maximumFractionDigits: 2,
  }).format(amount / 100)
}

/** Paying now: a live subscription, or a cancelled one whose paid month still runs. */
function subscribed(m: Membership): boolean {
  const s = m.subscription
  return !!s && (s.state === 'active' || s.state === 'past_due' || s.state === 'paused'
    || (s.state === 'cancelled' && m.tier === 'coach' && !m.pass_ends_on))
}

/** Coach at no charge (Admin gave it). `owner` is its name from servers before plans. */
function included(m: Membership): boolean {
  return m.tier === 'included' || m.tier === 'owner'
}

/** The short status on the Settings row. */
export function membershipBadge(m: Membership): [Conn, string] {
  const s = m.subscription
  if (s?.state === 'past_due') return ['error', t`Payment problem`]
  if (s?.state === 'paused') return ['warn', t`Paused`]
  if (included(m)) return ['ok', t`Included`]
  if (m.tier === 'coach') return ['ok', t`Coach`]
  if (m.tier === 'trial') return ['ok', t`Free trial`]
  return ['unknown', t`Free`]
}

/** One sentence: what the person has right now. */
function statusLine(m: Membership): string {
  const s = m.subscription
  const next = day(s?.current_period_end ?? null)
  if (included(m)) return t`Coach is included for you. There's nothing to pay.`
  if (s?.state === 'past_due') return t`Your last payment didn't go through. Update your card to keep Coach.`
  if (s?.state === 'paused') return t`Your membership is paused. Nothing is charged while it is.`
  if (s?.state === 'active') return next ? t`Coach, every month. Next payment on ${next}.` : t`Coach, every month.`
  if (s?.state === 'cancelled' && m.tier === 'coach' && !m.pass_ends_on && next) {
    const until = next
    return t`Coach until ${until}. It won't renew.`
  }
  if (m.pass_ends_on) {
    const until = day(m.pass_ends_on)
    return t`Coach until ${until}. It won't renew.`
  }
  if (m.tier === 'coach') return t`You have Coach.`
  if (m.tier === 'trial' && m.trial_ends_on) {
    const until = day(m.trial_ends_on)
    return t`Free trial until ${until}. No card needed until then.`
  }
  return t`Your free trial has ended. Your plan, logging and sync stay. Chatting with your coach and weekly adjustments need Coach.`
}

export function MembershipSheet({ initial, paid, onClose }: {
  initial: Membership
  paid: boolean
  onClose: () => void
}) {
  const { offline, toast, reloadStatus } = useStore()
  const [m, setM] = useState(initial)
  const [kind, setKind] = useState<Kind>(initial.pass_ends_on ? 'months_3' : 'monthly')
  const [busy, setBusy] = useState(false)
  const [waiting, setWaiting] = useState(paid)

  // Back from paying: the provider tells our server a few seconds later.
  useEffect(() => {
    if (!paid) return
    let stop = false
    void (async () => {
      for (let i = 0; i < 15 && !stop; i++) {
        await new Promise((r) => setTimeout(r, 2000))
        try {
          const next = await getMembership()
          if (stop) return
          setM(next)
          if (next.tier === 'coach') break
        } catch { /* try again */ }
      }
      if (!stop) {
        setWaiting(false)
        void reloadStatus()
      }
    })()
    return () => { stop = true }
  }, [paid, reloadStatus])

  const live = subscribed(m)
  const onPass = !!m.pass_ends_on
  const canBuy = !isNative && !live && !included(m)
  const monthly = money(m.prices.monthly)
  const options: { kind: Kind; title: string; sub: string }[] = [
    ...(onPass ? [] : [{
      kind: 'monthly' as Kind,
      title: monthly ? t`Monthly · ${monthly} a month` : t`Monthly`,
      sub: t`Renews every month. Cancel any time.`,
    }]),
    // An offer shows once the server has its price (unset on this server = not on sale).
    ...OFFERS.filter(({ kind: k }) => m.prices[k]).map(({ kind: k, months }) => {
      const total = money(m.prices[k])
      const each = money(m.prices[k], months)
      return {
        kind: k,
        title: total ? t`${months} months · ${total}` : t`${months} months`,
        sub: onPass
          ? t`Starts when yours ends. Pay once, never renews.`
          : each ? t`${each} a month. Pay once, never renews.` : t`Pay once, never renews.`,
      }
    }),
  ]

  async function buy() {
    setBusy(true)
    try {
      window.location.assign(await startCheckout(kind))
    } catch (e) {
      toast(errMsg(e), 'error')
      setBusy(false)
    }
  }

  async function manage() {
    setBusy(true)
    try {
      window.location.assign(await getManageUrl())
    } catch (e) {
      toast(errMsg(e), 'error')
      setBusy(false)
    }
  }

  return (
    <Sheet title={t`Membership`} onClose={onClose}>
      <p className="detail" data-testid="membership-status">
        {waiting && m.tier !== 'coach' ? t`Thanks! Your payment is going through. This takes a few seconds.` : statusLine(m)}
      </p>
      {canBuy && !waiting && (
        <>
          <ul className="options" role="radiogroup" aria-label={t`Ways to pay`}>
            {options.map((o) => (
              <li key={o.kind}>
                <button className={`option${kind === o.kind ? ' on' : ''}`} role="radio"
                  aria-checked={kind === o.kind} onClick={() => setKind(o.kind)}>
                  <span className="option-dot" aria-hidden />
                  <span className="option-body">
                    <span className="option-title">{o.title}</span>
                    <span className="option-sub">{o.sub}</span>
                  </span>
                </button>
              </li>
            ))}
          </ul>
          <button className="btn primary block membership-buy" disabled={busy || offline} onClick={() => { void buy() }}>
            {busy ? t`Opening…` : t`Continue to payment`}
          </button>
          <p className="detail membership-terms">
            <Trans>Paying means you agree to the <a href="/terms.html" target="_blank" rel="noopener">terms</a>.</Trans>
          </p>
        </>
      )}
      {!isNative && m.subscription && m.subscription.state !== 'cancelled' && (
        <div className="action-list membership-manage">
          <button className="action-row" disabled={busy || offline} onClick={() => { void manage() }}>
            <Trans>Card, receipts or cancel</Trans>
          </button>
        </div>
      )}
    </Sheet>
  )
}

/** The Settings row; renders nothing where nothing is sold. */
export function MembershipRow({ m, onOpen }: { m: Membership | null; onOpen: () => void }) {
  if (!m || !m.payments) return null
  const [conn, label] = membershipBadge(m)
  return (
    <button className="setting" onClick={onOpen}>
      <span className="grow"><Trans>Membership</Trans></span>
      <span className={`badge ${conn}`}>{label}</span>
      <Icon name="chevron" size={16} />
    </button>
  )
}
