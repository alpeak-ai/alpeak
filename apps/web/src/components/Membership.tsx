/** Settings → Membership: what the person has now (trial, Coach, Free), and buying the
 *  monthly membership or a fixed 3, 6 or 12 months paid once (services/api app.billing).
 *
 *  Hidden on servers that take no payments. On Included (given in Admin) it says so and
 *  sells nothing. Buying goes through the provider's checkout page (Stripe) and comes
 *  back to /settings?paid=1, where this sheet
 *  opens again and waits for the payment to land (the provider tells our server a few
 *  seconds later). Once it has, the sheet thanks them, says what they bought and until
 *  when, and offers what Coach is for: telling the coach what they want next (typed in
 *  the Coach's message box for them to finish), and their next workout. In the phone app the same things are bought through the phone's store
 *  (store rules: storePurchases.ts), at the store's prices, with Restore and a way to the
 *  store's own page to change or cancel; where the server sells nothing in the app, the
 *  sheet shows what the person has and nothing to buy. */
import { useCallback, useEffect, useState } from 'react'
import { Trans } from '@lingui/react/macro'
import { plural, t } from '@lingui/core/macro'

import { getManageUrl, getMembership, redeemGift, startCheckout } from '../api'
import { cachedMembership, fetchMembership, trialNudge } from '../lib/membership'
import { intlLocale } from '../i18n'
import { errMsg } from '../lib/sessionOps'
import { focusLabel, isoDay, nextSession, relDay, todaySession } from '../lib/plan'
import { isNative } from '../native'
import { useStore } from '../store'
import {
  buyInStore, keptStoreOptions, loadStoreOptions, openStoreSubscriptions, restoreStorePurchases,
  thisStore, type StoreOption,
} from '../storePurchases'
import type { Membership } from '../types'
import type { Conn } from './Integrations'
import { CHEER } from '../figure/cheer'
import { Figure } from '../figure/Figure'
import { Icon } from './ui/Icon'
import { Sheet } from './ui/Sheet'

type Kind = 'monthly' | 'months_3' | 'months_6' | 'months_12'

const OFFERS: { kind: Kind; months: number }[] = [
  { kind: 'months_3', months: 3 }, { kind: 'months_6', months: 6 }, { kind: 'months_12', months: 12 },
]

/** The person's membership: the last one read at once, then fresh from the server.
 *  null until first loaded (or when it can't be read). */
export function useMembership(maxAgeMs = 0): [Membership | null, () => Promise<Membership | null>] {
  const [m, setM] = useState<Membership | null>(cachedMembership)
  const reload = useCallback(async () => {
    const next = await fetchMembership()
    if (next) setM(next)
    return next
  }, [])
  useEffect(() => {
    let stop = false
    void fetchMembership(maxAgeMs).then((next) => { if (next && !stop) setM(next) })
    return () => { stop = true }
  }, [maxAgeMs])
  return [m, reload]
}

function day(iso: string | null): string {
  if (!iso) return ''
  const d = new Date(iso.length === 10 ? iso + 'T12:00:00' : iso)
  // A long month: a short one ends with a dot in French ("5 janv."), which then
  // doubles the sentence's own full stop.
  return d.toLocaleDateString(intlLocale(), { day: 'numeric', month: 'long' })
}

export function money(p: { amount_minor: number; currency: string } | undefined, months = 1): string {
  if (!p) return ''
  const amount = Math.round(p.amount_minor / months)
  const whole = amount % 100 === 0
  return new Intl.NumberFormat(intlLocale(), {
    style: 'currency', currency: p.currency,
    minimumFractionDigits: whole ? 0 : 2, maximumFractionDigits: 2,
  }).format(amount / 100)
}

/** The subscription that counts: the website's, else one bought in the phone app. */
function currentSub(m: Membership) {
  return m.subscription ?? m.store_subscription ?? null
}

/** The store's name, as people know it. */
function storeName(store: string | undefined): string {
  return store === 'play_store' ? 'Google Play' : t`the App Store`
}

/** Paying now: a live subscription, or a cancelled one whose paid month still runs. */
export function subscribed(m: Membership): boolean {
  const s = currentSub(m)
  return !!s && (s.state === 'active' || s.state === 'past_due' || s.state === 'paused'
    || (s.state === 'cancelled' && m.tier === 'coach' && !m.pass_ends_on))
}

/** Coach at no charge (Admin gave it). `owner` is its name from servers before plans. */
function included(m: Membership): boolean {
  return m.tier === 'included' || m.tier === 'owner'
}

/** The payment went through: paid (an admin's Included plan stays Included, so a test
 *  purchase shows as the subscription or the months it bought). */
function landed(m: Membership): boolean {
  return m.tier === 'coach' || subscribed(m) || !!m.pass_ends_on
}

/** The short status on the Settings row. */
export function membershipBadge(m: Membership): [Conn, string] {
  const s = currentSub(m)
  if (s?.state === 'past_due') return ['error', t`Payment problem`]
  if (s?.state === 'paused') return ['warn', t`Paused`]
  if (included(m)) return ['ok', t`Included`]
  if (m.tier === 'coach') return ['ok', t`Member`]
  if (m.tier === 'trial' && m.trial_ends_on) {
    // When it ends, so this row says what to do before it does (amber in its last days).
    if (m.free_months) {
      const until = shortDay(addMonths(m.trial_ends_on, m.free_months))
      return ['ok', t`Free until ${until}`]
    }
    const ends = shortDay(m.trial_ends_on)
    return [trialNudge(m, isoDay()) ? 'warn' : 'ok', t`Trial ends ${ends}`]
  }
  if (m.tier === 'trial') return ['ok', t`Free trial`]
  if (m.payments && m.trial_ended_on) return ['warn', t`Trial ended`]
  return ['unknown', t`Free`]
}

function shortDay(iso: string): string {
  return new Date(iso + 'T12:00:00').toLocaleDateString(intlLocale(), { day: 'numeric', month: 'short' })
}

/** One sentence: what the person has right now. */
/** The date `months` months after an ISO date, the last of a shorter month. */
function addMonths(iso: string, months: number): string {
  const [y, mo, d] = isoDay(new Date(iso.length === 10 ? `${iso}T00:00` : iso)).split('-').map(Number)
  const last = new Date(y, mo + months, 0).getDate()
  return isoDay(new Date(y, mo - 1 + months, Math.min(d, last)))
}

function statusLine(m: Membership): string {
  const line = statusText(m)
  return m.test_purchase ? t`${line} (test payment)` : line
}

function statusText(m: Membership): string {
  const s = currentSub(m)
  const next = day(s?.current_period_end ?? null)
  if (included(m) && !m.test_purchase) return t`Your membership is on us. There's nothing to pay.`
  if (s?.state === 'past_due' && !m.subscription && m.store_subscription) {
    const store = storeName(m.store_subscription.store)
    return t`Your last payment didn't go through. Update it in ${store} to keep your membership.`
  }
  if (s?.state === 'past_due') return t`Your last payment didn't go through. Update your card to keep your membership.`
  if (s?.state === 'paused') return t`Your membership is paused. Nothing is charged while it is.`
  // Free months from an invite (Invite.tsx), still to come.
  const free = m.free_months ?? 0
  const then = (line: string, ends: string) => {
    if (free <= 0) return line
    const until = day(addMonths(ends, free))
    return `${line} ${plural(free, {
      one: `Then you have a free month from an invite, until ${until}.`,
      other: `Then you have # free months from invites, until ${until}.`,
    })}`
  }
  if (s?.state === 'active' && s.current_period_end && m.next_payment_free) {
    const line = t`Monthly membership. The month from ${next} is free, thanks to an invite.`
    const after = day(addMonths(s.current_period_end, 1))
    return free > 1 ? line : `${line} ${t`Next payment on ${after}.`}`
  }
  if (s?.state === 'active') {
    const line = next ? t`Monthly membership. Next payment on ${next}.` : t`Monthly membership.`
    return free > 0 ? `${line} ${plural(free, { one: 'You have a free month coming, thanks to an invite.', other: 'You have # free months coming, thanks to your invites.' })}` : line
  }
  if (s?.state === 'cancelled' && m.tier === 'coach' && !m.pass_ends_on && next) {
    const until = next
    return then(t`Your membership runs until ${until}. It won't renew.`, s.current_period_end ?? '')
  }
  if (m.pass_ends_on) {
    const until = day(m.pass_ends_on)
    return then(t`Your membership runs until ${until}. It won't renew.`, m.pass_ends_on)
  }
  if (m.tier === 'coach') return t`You're a member.`
  if (m.tier === 'trial' && m.trial_ends_on) {
    const until = day(m.trial_ends_on)
    if (free > 0) {
      const last = day(addMonths(m.trial_ends_on, free))
      return plural(free, {
        one: `Free trial until ${until}, then a free month from an invite, until ${last}. Nothing is charged after that.`,
        other: `Free trial until ${until}, then # free months from invites, until ${last}. Nothing is charged after that.`,
      })
    }
    return t`Free trial until ${until}. Nothing is charged when it ends.`
  }
  return t`Your free trial has ended. Your plan and logging stay.`
}

/** Just paid: thanks, what they bought, and what to do with it. */
function Welcome({ m, onDone }: { m: Membership; onDone: () => void }) {
  const { plan, setTab, setCoachStarter } = useStore()
  const today = isoDay()
  const s = plan ? (todaySession(plan, today) ?? nextSession(plan, today)) : null
  const focus = s ? focusLabel(s.focus) : ''
  const when = s ? relDay(s.date, today) : ''
  const line = t`Your coach is ready for you.`
  const ready = m.test_purchase ? t`${line} (test payment)` : line
  return (
    <div className="paid-welcome" data-testid="paid-welcome">
      <div className="live-cheer paid-cheer" aria-hidden="true"><Figure movement={CHEER} bare /></div>
      <h3 className="paid-title">{t`Thanks for joining!`}</h3>
      <p className="detail">{ready}</p>
      <button className="btn primary block" onClick={() => {
        setCoachStarter(t`Over the next few weeks, I'd like to `)
        onDone()
        setTab('coach')
      }}>
        {t`Tell your coach what you want next`}
      </button>
      {s && (
        <button className="btn block paid-workout" onClick={() => { onDone(); setTab('today') }}>
          {s.date === today ? t`Today's workout: ${focus}` : t`Next workout: ${when}, ${focus}`}
        </button>
      )}
    </div>
  )
}

export function MembershipSheet({ initial, paid, onClose }: {
  initial: Membership
  paid: boolean
  onClose: () => void
}) {
  const { offline, toast, reloadStatus } = useStore()
  const [m, setM] = useState(initial)
  // Opened on what the phone kept: the fresh read follows a moment later.
  useEffect(() => { setM(initial) }, [initial])
  const [kind, setKind] = useState<Kind>(initial.pass_ends_on || subscribed(initial) ? 'months_3' : 'monthly')
  const [busy, setBusy] = useState(false)
  const [waiting, setWaiting] = useState(paid)
  const [restoring, setRestoring] = useState(false)
  // The purchase just landed: show the thanks instead of the usual sheet.
  const [welcome, setWelcome] = useState(false)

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
          if (landed(next)) {
            setWelcome(true)
            break
          }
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
  const waits = (m.free_months ?? 0) > 0
  // On the trial with a free month to come there's nothing to pay for yet (the status says
  // until when), unless a lower price is on now.
  const freeForNow = m.tier === 'trial' && waits && !m.offer
  const onPass = !!m.pass_ends_on
  // Test payments (admins, the Stripe sandbox) are on the Admin page, not here.
  const canBuy = !isNative && !live && !included(m) && !freeForNow
  // The phone app: the store's options, once RevenueCat has them (none = nothing sold here).
  // Usually read already when the app opened (lib/membership), so they show at once.
  const [store, setStore] = useState<StoreOption[] | null>(() =>
    isNative && m.store_user_id ? (keptStoreOptions(m.store_user_id) ?? null) : null)
  const [storeRead, setStoreRead] = useState(() =>
    !isNative || !m.store_user_id || keptStoreOptions(m.store_user_id) !== undefined)
  useEffect(() => {
    if (!isNative || !m.store_user_id) return
    let stop = false
    void (async () => {
      try {
        const got = await loadStoreOptions(m.store_user_id ?? '')
        if (!stop) setStore(got ?? [])
      } catch {
        if (!stop) setStore([])
      } finally {
        if (!stop) setStoreRead(true)
      }
    })()
    return () => { stop = true }
  }, [m.store_user_id])
  const storeOn = isNative && store !== null && store.length > 0
  const canBuyInStore = storeOn && !live && !included(m) && !freeForNow
  const monthly = money(m.prices.monthly)
  // The New Year offer: a lower price for the first months (server: app.billing.new_year).
  const offer = m.offer && m.prices.monthly ? m.offer : null
  const low = offer && m.prices.monthly
    ? money({ ...m.prices.monthly, amount_minor: m.prices.monthly.amount_minor - offer.amount_off_minor })
    : ''
  const offerMonths = offer?.months ?? 0
  const options: { kind: Kind; title: string; sub: string }[] = [
    ...(onPass || live ? [] : [{
      kind: 'monthly' as Kind,
      title: low ? t`Monthly · ${low} a month for ${offerMonths} months`
        : monthly ? t`Monthly · ${monthly} a month` : t`Monthly`,
      sub: low ? t`New Year price. Then ${monthly} a month, cancel any time.`
        : t`Renews every month. Cancel any time.`,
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

  const picked = store?.find((o) => o.kind === kind) ?? null

  /** After the store took the money, our server hears from RevenueCat in a few seconds. */
  async function waitForCoach(restoring = false): Promise<boolean> {
    setWaiting(true)
    let ok = false
    // A restore of this account's own purchase is on our server already (RevenueCat keeps
    // purchases with the account that bought them): a short look is enough.
    for (let i = 0; i < (restoring ? 3 : 15); i++) {
      await new Promise((r) => setTimeout(r, 2000))
      try {
        const next = await getMembership()
        setM(next)
        if (landed(next)) {
          if (!restoring) setWelcome(true)
          ok = true
          break
        }
      } catch { /* try again */ }
    }
    setWaiting(false)
    void reloadStatus()
    return ok
  }

  async function buyHere() {
    if (!picked) return
    setBusy(true)
    // From the tap on: the store's sheet covers this, and once it closes the store can
    // take several more seconds to finish. The options stay hidden so it never looks
    // like nothing happened.
    setWaiting(true)
    try {
      if (await buyInStore(picked)) await waitForCoach()
      else setWaiting(false)
    } catch (e) {
      setWaiting(false)
      toast(errMsg(e), 'error')
    } finally {
      setBusy(false)
    }
  }

  async function restore() {
    setBusy(true)
    try {
      setRestoring(true)
      const found = await restoreStorePurchases()
      const back = found && await waitForCoach(true)
      const google = thisStore() === 'play_store'
      toast(back ? t`Your membership is back.`
        // Found in the store but not ours: bought while signed in to another Alpeak account.
        : found ? (google ? t`This Google account's membership belongs to another Alpeak account. Sign in with that one to use it.`
          : t`This Apple account's membership belongs to another Alpeak account. Sign in with that one to use it.`)
          : google ? t`Nothing to restore on this Google account.` : t`Nothing to restore on this Apple account.`)
    } catch (e) {
      toast(errMsg(e), 'error')
    } finally {
      setRestoring(false)
      setBusy(false)
    }
  }

  async function manageInStore() {
    try {
      await openStoreSubscriptions()
    } catch (e) {
      toast(errMsg(e), 'error')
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
      {welcome && !waiting ? <Welcome m={m} onDone={onClose} /> : <>
      {waiting && !landed(m)
        ? <p className="detail membership-waiting" data-testid="membership-status">
            <span className="spinner" aria-hidden /> {restoring ? t`Looking for your membership…` : t`Confirming your payment…`}
          </p>
        : <p className="detail" data-testid="membership-status">{statusLine(m)}</p>}
      {/* What a membership is for: with the ways to buy one, or while nothing is due yet. */}
      {(canBuy && options.length > 0 || canBuyInStore || freeForNow) && !waiting && (
        <p className="detail membership-includes">{t`Your plan and logging stay free. A membership adapts your training to how you're doing, builds your next plan when one ends, and you get every new feature.`}</p>
      )}
      {canBuy && !waiting && options.length > 0 && (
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
          {waits && <p className="detail"><Trans>If you pay today, your free month comes after.</Trans></p>}
          <button className="btn primary block membership-buy" disabled={busy || offline} onClick={() => { void buy() }}>
            {busy ? t`Opening…` : t`Continue to payment`}
          </button>
          <p className="detail membership-terms">
            <Trans>Paying means you agree to the <a href="/terms.html" target="_blank" rel="noopener">terms</a>.</Trans>
          </p>
        </>
      )}
      {/* The store's options on their way (rarely seen: they're read when the app opens). */}
      {isNative && !storeRead && !waiting && !live && !included(m) && (
        <div className="membership-loading" data-testid="membership-loading" role="status" aria-label={t`Loading`}>
          <span className="spinner" />
        </div>
      )}
      {canBuyInStore && !waiting && store && (
        <>
          <ul className="options" role="radiogroup" aria-label={t`Ways to pay`}>
            {store.filter((o) => !(onPass && o.kind === 'monthly')).map((o) => {
              const months = OFFERS.find((x) => x.kind === o.kind)?.months ?? 1
              const price = o.price
              // The store's own first-months price (the New Year offer in the stores).
              const low = o.intro?.price ?? ''
              const offerMonths = o.intro?.months ?? 0
              const monthly = price
              const title = o.kind === 'monthly'
                ? low ? t`Monthly · ${low} a month for ${offerMonths} months` : t`Monthly · ${price} a month`
                : t`${months} months · ${price}`
              const each = months > 1 ? money({ amount_minor: Math.round(o.amount * 100), currency: o.currency }, months) : ''
              const sub = o.kind === 'monthly'
                ? low ? t`New Year price. Then ${monthly} a month, cancel any time.` : t`Renews every month. Cancel any time.`
                : onPass ? t`Starts when yours ends. Pay once, never renews.`
                  : each ? t`${each} a month. Pay once, never renews.` : t`Pay once, never renews.`
              return (
                <li key={o.kind}>
                  <button className={`option${kind === o.kind ? ' on' : ''}`} role="radio"
                    aria-checked={kind === o.kind} onClick={() => setKind(o.kind)}>
                    <span className="option-dot" aria-hidden />
                    <span className="option-body">
                      <span className="option-title">{title}</span>
                      <span className="option-sub">{sub}</span>
                    </span>
                  </button>
                </li>
              )
            })}
          </ul>
          {waits && <p className="detail"><Trans>If you pay today, your free month comes after.</Trans></p>}
          <button className="btn primary block membership-buy" disabled={busy || offline || !picked} onClick={() => { void buyHere() }}>
            {busy ? t`Opening…` : kind === 'monthly' ? t`Subscribe` : t`Buy`}
          </button>
          <p className="detail membership-terms">
            <Trans>Paying means you agree to the <a href="/terms.html" target="_blank" rel="noopener">terms</a> and the <a href="/privacypolicy.html" target="_blank" rel="noopener">privacy notice</a>.</Trans>
          </p>
        </>
      )}
      {storeOn && !included(m) && !waiting && (
        <div className="action-list membership-manage">
          {m.store_subscription && m.store_subscription.store === thisStore() && m.store_subscription.state !== 'cancelled' && (
            <button className="action-row" disabled={busy || offline} onClick={() => { void manageInStore() }}>
              {m.store_subscription.store === 'play_store' ? t`Change or cancel in Google Play` : t`Change or cancel in the App Store`}
            </button>
          )}
          {/* Store rule: a way to get back what this store account already bought (a new
              phone, a reinstall, another sign-in). Pointless once a member, so hidden then. */}
          {!landed(m) && (
            <button className="action-row" disabled={busy || offline} onClick={() => { void restore() }}>
              <Trans>Already a member? Restore your membership</Trans>
            </button>
          )}
        </div>
      )}
      {/* Coach included = nothing to manage, unless it's a test purchase to cancel. Only
          where the server can open the provider's page for it. */}
      {!isNative && !waiting && m.subscription && m.subscription.state !== 'cancelled'
        && m.can_manage && (!included(m) || m.test_purchase) && (
        <div className="action-list membership-manage">
          <button className="action-row" disabled={busy || offline} onClick={() => { void manage() }}>
            <Trans>Manage membership</Trans>
          </button>
        </div>
      )}
      {/* Store rule (Apple 3.1.1): a phone app unlocks nothing with a code. */}
      {!isNative && !waiting && <GiftCodeEntry onRedeemed={async () => { setM(await getMembership()); void reloadStatus() }} />}
      </>}
    </Sheet>
  )
}

/** "Have a gift code?": type it to add its months (GiftPage sends people here too). On the
 *  website only; the months count in the phone apps too. */
function GiftCodeEntry({ onRedeemed }: { onRedeemed: () => Promise<void> }) {
  const { offline, toast } = useStore()
  const [open, setOpen] = useState(false)
  const [code, setCode] = useState('')
  const [busy, setBusy] = useState(false)
  async function redeem() {
    setBusy(true)
    try {
      const r = await redeemGift(code)
      toast(plural(r.months, { one: 'Gift added: # month of Alpeak', other: 'Gift added: # months of Alpeak' }))
      setCode('')
      setOpen(false)
      await onRedeemed()
    } catch (e) {
      toast(errMsg(e), 'error')
    } finally {
      setBusy(false)
    }
  }
  if (!open) {
    return (
      <div className="action-list membership-manage">
        <button className="action-row" onClick={() => setOpen(true)}><Trans>Have a gift code?</Trans></button>
      </div>
    )
  }
  return (
    <div className="membership-gift">
      <label className="field"><span><Trans>Gift code</Trans></span>
        <input value={code} autoCapitalize="characters" autoComplete="off" placeholder="XXXX-XXXX-XXXX"
          onChange={(e) => setCode(e.target.value)} /></label>
      <button className="btn secondary block" disabled={busy || offline || code.replace(/\W/g, '').length < 12}
        onClick={() => { void redeem() }}>{busy ? t`Opening…` : t`Use code`}</button>
    </div>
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
