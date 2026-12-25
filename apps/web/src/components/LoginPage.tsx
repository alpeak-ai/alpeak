import { useEffect, useRef, useState } from 'react'
import { t } from '@lingui/core/macro'
import { Trans } from '@lingui/react/macro'

import { API_URL } from '../apiUrl'
import { restartSignIn } from '../auth'
import { activate, currentLocale, supported } from '../i18n'
import { inAppBrowser } from '../lib/inAppBrowser'
import { LanguageSwitch } from './GuestSetup'
import { ProviderMark } from './SignIn'
import { BrandMark } from './ui/BrandMark'

/** /auth/login: Alpeak's own sign-in screen. ZITADEL keeps the accounts and hands a
 *  sign-in it started here (?authRequest=…, set as the application's login page in
 *  ZITADEL); the API (app.own_login) checks an emailed code, Apple or Google, then gives back the
 *  app's usual callback address, where the sign-in ends as before (auth.ts). */

type Step =
  | { kind: 'loading' }
  | { kind: 'email' }
  | { kind: 'code'; email: string; state: string }
  | { kind: 'going'; to: Provider | 'app' | 'restart' }
  | { kind: 'ended'; why: 'expired' | 'unavailable' | 'no-request' }

type Info = { login_hint: string; idp_id: string; google_idp_id: string; apple_idp_id: string; ui_locale?: string }
type Provider = 'apple' | 'google'

class LoginFailed extends Error {
  constructor(public kind: string, public left?: number) { super(kind) }
}

async function call<T>(path: string, body?: unknown): Promise<T> {
  let res: Response
  try {
    res = await fetch(`${API_URL}${path}`, {
      method: body === undefined ? 'GET' : 'POST',
      headers: { 'Accept-Language': currentLocale(), ...(body === undefined ? {} : { 'Content-Type': 'application/json' }) },
      body: body === undefined ? undefined : JSON.stringify(body),
    })
  } catch {
    throw new LoginFailed('offline')
  }
  const data = (await res.json().catch(() => ({}))) as { detail?: unknown; left?: number }
  if (!res.ok) throw new LoginFailed(typeof data.detail === 'string' ? data.detail : 'unavailable', data.left)
  return data as T
}

/** The provider the person picked on this screen, kept for a fresh start, and which one it
 *  is, so the screen names it when the person comes back. */
const PICKED_IDP = 'alpeak.login-idp'
const PICKED_KIND = 'alpeak.login-provider'

const opening = (p: Provider) => (p === 'apple' ? t`Opening Apple…` : t`Opening Google…`)
const didntGoThrough = (p: Provider) => (p === 'apple'
  ? t`Apple sign-in didn't go through. Try again, or use your email.`
  : t`Google sign-in didn't go through. Try again, or use your email.`)
/** When this screen last started a sign-in again on its own: once, not in a loop. */
const RESTARTED_AT = 'alpeak.login-restarted-at'
const RESTART_GAP_MS = 2 * 60_000

function session(key: string, value?: string): string {
  try {
    if (value !== undefined) sessionStorage.setItem(key, value)
    return sessionStorage.getItem(key) ?? ''
  } catch {
    return '' // private mode
  }
}

/** The sign-in request ZITADEL handed us (newer versions say requestId=oidc_…). */
function requestId(params: URLSearchParams): string {
  const id = params.get('authRequest') ?? params.get('requestId') ?? ''
  return id.startsWith('oidc_') ? id.slice(5) : id
}

export function LoginPage() {
  const params = new URLSearchParams(window.location.search)
  const rid = requestId(params)
  const base = `/auth/login/${encodeURIComponent(rid)}`
  const [step, setStep] = useState<Step>(rid ? { kind: 'loading' } : { kind: 'ended', why: 'no-request' })
  const [info, setInfo] = useState<Info | null>(null)
  const [email, setEmail] = useState('')
  const [code, setCode] = useState('')
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState('')
  const [resent, setResent] = useState(false)
  const started = useRef(false)

  /** Start a new sign-in (the person's setup answers wait on this device). */
  const restart = () => {
    setStep({ kind: 'going', to: 'restart' })
    restartSignIn(session(PICKED_IDP) || undefined).catch(() => setStep({ kind: 'ended', why: 'unavailable' }))
  }

  const fail = (e: unknown) => {
    const f = e instanceof LoginFailed ? e : new LoginFailed('unavailable')
    if (f.kind === 'expired') {
      // A page left open too long, a reload, a second tab: start again on our own, once.
      const last = Number(session(RESTARTED_AT)) || 0
      if (Date.now() - last > RESTART_GAP_MS) {
        session(RESTARTED_AT, String(Date.now()))
        return restart()
      }
      return setStep({ kind: 'ended', why: 'expired' })
    }
    if (f.kind === 'unavailable') return setStep({ kind: 'ended', why: 'unavailable' })
    setError(
      f.kind === 'failed' ? t`That didn't work. Try again.`
      : f.kind === 'wrong_code' ? (f.left === 1 ? t`That code doesn't match. One try left.` : t`That code doesn't match.`)
      : f.kind === 'too_many' ? t`Too many tries. Ask for a new code.`
      : f.kind === 'bad_email' ? t`That doesn't look like an email address.`
      : f.kind === 'refused' ? t`This account can't sign in. Write to us if you think that's a mistake.`
      : t`Couldn't reach Alpeak. Check your connection and try again.`)
  }

  const goProvider = async (idp: string, kind: Provider) => {
    session(PICKED_IDP, idp)
    session(PICKED_KIND, kind)
    setStep({ kind: 'going', to: kind })
    try {
      const out = await call<{ auth_url: string }>(`${base}/idp`, { idp_id: idp })
      window.location.assign(out.auth_url)
    } catch (e) {
      setStep({ kind: 'email' })
      fail(e)
    }
  }

  useEffect(() => {
    if (!rid || started.current) return
    started.current = true
    const back = params.get('idp')
    const picked: Provider = session(PICKED_KIND) === 'apple' ? 'apple' : 'google'
    if (back === 'done') {
      setStep({ kind: 'going', to: 'app' })
      call<{ callback_url: string }>(`${base}/idp/done`, { intent_id: params.get('id') ?? '', intent_token: params.get('token') ?? '' })
        .then((out) => window.location.assign(out.callback_url))
        .catch((e) => {
          setStep({ kind: 'email' })
          if (e instanceof LoginFailed && e.kind === 'failed') {
            setError(didntGoThrough(picked))
            return void load(false)
          }
          fail(e)
          if (!(e instanceof LoginFailed && e.kind === 'expired')) void load(false)
        })
      return
    }
    void load(back !== 'failed')
    if (back === 'failed') setError(didntGoThrough(picked))
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [])

  async function load(followProvider: boolean) {
    try {
      const i = await call<Info>(base)
      if (inAppBrowser()) i.google_idp_id = '' // Google refuses to open there
      // The app's language: the phone app's sign-in sheet is a browser that never saw the
      // app, and would otherwise open in the phone's language.
      const lang = supported(i.ui_locale)
      if (lang && lang !== currentLocale()) await activate(lang)
      setInfo(i)
      setEmail((e) => e || i.login_hint)
      if (followProvider && i.idp_id) return void goProvider(i.idp_id, i.idp_id === i.apple_idp_id ? 'apple' : 'google')
      setStep((s) => (s.kind === 'loading' ? { kind: 'email' } : s))
    } catch (e) {
      fail(e)
    }
  }

  async function sendCode(to: string, again = false) {
    setBusy(true)
    setError('')
    try {
      const out = await call<{ state: string }>(`${base}/code`, { email: to.trim() })
      setStep({ kind: 'code', email: to.trim().toLowerCase(), state: out.state })
      setCode('')
      setResent(again)
    } catch (e) {
      fail(e)
    } finally {
      setBusy(false)
    }
  }

  async function verify(state: string, value: string) {
    setBusy(true)
    setError('')
    try {
      const out = await call<{ callback_url: string }>(`${base}/verify`, { state, code: value })
      setStep({ kind: 'going', to: 'app' })
      window.location.assign(out.callback_url)
    } catch (e) {
      setCode('')
      fail(e)
    } finally {
      setBusy(false)
    }
  }

  return (
    <main className="signin-screen login-page">
      <span className="brand"><BrandMark />Alpeak</span>
      <LanguageSwitch className="welcome-lang" />
      <div className="signin-card">
        {step.kind === 'loading' && <div className="login-wait" aria-busy="true" />}

        {step.kind === 'going' && (
          <p className="muted" aria-busy="true">{step.to === 'apple' || step.to === 'google' ? opening(step.to) : step.to === 'restart' ? t`Starting again…` : t`Signing you in…`}</p>
        )}

        {step.kind === 'email' && (
          <>
            <h1 className="welcome-title"><Trans>Sign in or create your account</Trans></h1>
            {info?.apple_idp_id && (
              <button className="btn block signin-provider signin-apple" disabled={busy}
                onClick={() => void goProvider(info.apple_idp_id, 'apple')}>
                <ProviderMark kind="apple" />
                {t`Continue with Apple`}
              </button>
            )}
            {info?.google_idp_id && (
              <button className="btn block signin-provider signin-google" disabled={busy}
                onClick={() => void goProvider(info.google_idp_id, 'google')}>
                <ProviderMark kind="google" />
                {t`Continue with Google`}
              </button>
            )}
            {(info?.apple_idp_id || info?.google_idp_id) && (
              <p className="login-or muted"><Trans>or with your email</Trans></p>
            )}
            <form className="login-form" onSubmit={(e) => { e.preventDefault(); void sendCode(email) }}>
              <label className="field">
                <span><Trans>Email</Trans></span>
                <input type="email" inputMode="email" autoComplete="email" autoFocus required maxLength={254}
                  value={email} onChange={(e) => setEmail(e.target.value)} />
              </label>
              <button className="btn primary block" type="submit" disabled={busy || !email.trim()}>
                {busy ? t`Sending…` : t`Send me a code`}
              </button>
            </form>
          </>
        )}

        {step.kind === 'code' && (
          <>
            <h1 className="welcome-title"><Trans>Check your email</Trans></h1>
            <p className="muted">
              {resent ? t`New code sent to ${step.email}.` : t`We sent a 6-digit code to ${step.email}.`}
            </p>
            <form className="login-form" onSubmit={(e) => { e.preventDefault(); void verify(step.state, code) }}>
              <label className="field">
                <span><Trans>Code</Trans></span>
                <input className="login-code num" inputMode="numeric" autoComplete="one-time-code" autoFocus
                  value={code} disabled={busy}
                  onChange={(e) => {
                    const v = e.target.value.replace(/\D/g, '').slice(0, 6)
                    setCode(v)
                    if (v.length === 6) void verify(step.state, v)
                  }} />
              </label>
              <button className="btn primary block" type="submit" disabled={busy || code.length < 6}>
                {busy ? t`Checking…` : t`Continue`}
              </button>
            </form>
            <div className="login-links">
              <button className="link-btn" disabled={busy} onClick={() => void sendCode(step.email, true)}>
                <Trans>Send a new code</Trans>
              </button>
              <button className="link-btn" disabled={busy}
                onClick={() => { setError(''); setStep({ kind: 'email' }) }}>
                <Trans>Use another email</Trans>
              </button>
            </div>
          </>
        )}

        {step.kind === 'ended' && (
          <>
            <h1 className="welcome-title">
              {step.why === 'unavailable' ? t`Sign-in is down for a moment` : t`Let's start again`}
            </h1>
            <p className="muted">
              {step.why === 'unavailable'
                ? t`Try again in a minute.`
                : t`This sign-in page timed out.`}
            </p>
            {step.why !== 'unavailable' ? (
              <button className="btn primary block" onClick={restart}>
                <Trans>Sign in again</Trans>
              </button>
            ) : (
              <button className="btn primary block" onClick={() => window.location.assign('/')}>
                <Trans>Back to Alpeak</Trans>
              </button>
            )}
          </>
        )}

        {error && <p className="signin-error" role="alert">{error}</p>}
      </div>
    </main>
  )
}
