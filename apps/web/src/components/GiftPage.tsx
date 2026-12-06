import { useEffect, useState } from 'react'
import { t } from '@lingui/core/macro'
import { Trans } from '@lingui/react/macro'

import { getGiftConfig, startGiftCheckout } from '../api'
import { intlLocale } from '../i18n'
import { addDays, isoDay } from '../lib/plan'
import type { GiftConfig, GiftOrder } from '../types'

/** Where a gift code waits until its person is signed in (App redeems it then). */
export const GIFT_CODE_KEY = 'alpeak.giftCode'

/** Take the waiting gift code, once. */
export function takeGiftCode(): string | null {
  try {
    const code = localStorage.getItem(GIFT_CODE_KEY)
    if (code) localStorage.removeItem(GIFT_CODE_KEY)
    return code
  } catch {
    return null
  }
}

function money(amountMinor: number | null, currency: string | null): string {
  if (amountMinor === null || !currency) return ''
  const whole = amountMinor % 100 === 0
  return new Intl.NumberFormat(intlLocale(), {
    style: 'currency', currency, minimumFractionDigits: whole ? 0 : 2, maximumFractionDigits: 2,
  }).format(amountMinor / 100)
}

/** /gift, signed in or not: buy months of Alpeak for someone (sent as a code on the day
 *  you pick), see the thanks after paying (?bought=1), or open a gift you were sent
 *  (?code=…: kept on this device, redeemed once you're signed in). */
export function GiftPage() {
  const params = new URLSearchParams(window.location.search)
  const code = params.get('code')
  if (code) return <OpenGift code={code} />
  if (params.get('bought')) return <Bought />
  return <BuyGift />
}

function Shell({ children }: { children: React.ReactNode }) {
  return (
    <main className="signin-screen gift-page">
      <div className="signin-card">{children}</div>
    </main>
  )
}

function OpenGift({ code }: { code: string }) {
  const open = () => {
    try { localStorage.setItem(GIFT_CODE_KEY, code) } catch { /* private mode: they can type it */ }
    window.location.assign('/')
  }
  return (
    <Shell>
      <h1 className="welcome-title"><Trans>Someone gave you <strong>Alpeak</strong></Trans></h1>
      <p className="muted"><Trans>A coach that builds your workouts around your goal, your days and your equipment, and changes them when your week does.</Trans></p>
      <p className="gift-code num" data-testid="gift-code">{code}</p>
      <button className="btn primary block" onClick={open}><Trans>Open my gift</Trans></button>
      <p className="muted gift-fine"><Trans>Sign in with the email address the gift was sent to. Your months start when your free trial ends.</Trans></p>
    </Shell>
  )
}

function Bought() {
  return (
    <Shell>
      <h1 className="welcome-title"><Trans>Thank you</Trans></h1>
      <p className="muted"><Trans>Your gift is paid. We've emailed you a copy of the code, and it goes to them on the day you picked.</Trans></p>
      <a className="btn secondary block" href="/gift"><Trans>Give another</Trans></a>
    </Shell>
  )
}

function BuyGift() {
  const [config, setConfig] = useState<GiftConfig | null>(null)
  const [failed, setFailed] = useState(false)
  const [kind, setKind] = useState<GiftOrder['kind']>('months_3')
  const [toEmail, setToEmail] = useState('')
  const [toName, setToName] = useState('')
  const [fromName, setFromName] = useState('')
  const [message, setMessage] = useState('')
  const [sendOn, setSendOn] = useState(isoDay())
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState('')

  useEffect(() => { getGiftConfig().then(setConfig).catch(() => setFailed(true)) }, [])

  if (failed) return <Shell><p className="muted"><Trans>Couldn't load this page. Check your connection and try again.</Trans></p></Shell>
  if (!config) return <div className="signin-screen" aria-busy="true" />
  if (!config.on_sale) {
    return (
      <Shell>
        <h1 className="welcome-title"><Trans>Give Alpeak</Trans></h1>
        <p className="muted"><Trans>Gifts aren't on sale yet.</Trans></p>
      </Shell>
    )
  }
  const latest = config.latest_send_on ?? addDays(isoDay(), 60)
  const emailOk = /^[^\s@]+@[^\s@]+\.[^\s@]{2,}$/.test(toEmail.trim())
  const dayOk = sendOn >= isoDay() && sendOn <= latest

  async function pay() {
    if (!emailOk || !dayOk || busy) return
    setBusy(true)
    setError('')
    try {
      const url = await startGiftCheckout({
        kind, to_email: toEmail.trim(), to_name: toName.trim(), from_name: fromName.trim(),
        message: message.trim(), send_on: sendOn,
      })
      window.location.assign(url)
    } catch (e) {
      setError(e instanceof Error ? e.message : t`Something went wrong. Try again.`)
      setBusy(false)
    }
  }

  return (
    <Shell>
      <h1 className="welcome-title"><Trans>Give Alpeak</Trans></h1>
      <p className="muted"><Trans>Give 3 months of training that fits their life.</Trans></p>
      <div className="flow-seg stack" role="radiogroup" aria-label={t`How long`}>
        {config.prices.map((p) => (
          <button key={p.kind} role="radio" aria-checked={kind === p.kind} className={kind === p.kind ? 'on' : ''}
            onClick={() => setKind(p.kind)}>
            {t`${p.months} months`}{p.amount_minor !== null ? ` · ${money(p.amount_minor, p.currency)}` : ''}
          </button>
        ))}
      </div>
      <label className="field"><span><Trans>Their email</Trans></span>
        <input type="email" autoComplete="off" value={toEmail} onChange={(e) => setToEmail(e.target.value)} /></label>
      <div className="field-row">
        <label className="field"><span><Trans>Their name</Trans></span>
          <input value={toName} maxLength={60} onChange={(e) => setToName(e.target.value)} /></label>
        <label className="field"><span><Trans>From</Trans></span>
          <input value={fromName} maxLength={60} autoComplete="name" onChange={(e) => setFromName(e.target.value)} /></label>
      </div>
      <label className="field"><span><Trans>A few words (optional)</Trans></span>
        <textarea rows={3} maxLength={300} value={message} onChange={(e) => setMessage(e.target.value)} /></label>
      <label className="field"><span><Trans>Send it on</Trans></span>
        <input type="date" min={isoDay()} max={latest} value={sendOn} onChange={(e) => setSendOn(e.target.value)} /></label>
      {error && <p className="signin-error" role="alert">{error}</p>}
      <button className="btn primary block" disabled={!emailOk || !dayOk || busy} onClick={() => void pay()}>
        {busy ? t`Opening payment…` : t`Pay and send`}
      </button>
      <p className="muted gift-fine"><Trans>They get an email with a code on that day. Their months start when they open it, after their free trial.</Trans></p>
    </Shell>
  )
}
