import { useEffect, useState, type ReactNode } from 'react'

import {
  canSignIn, initAuth, setSignedInHandler, setSignedOutHandler, signIn, signInOptions, type SignInOption,
} from '../auth'
import { SignInClosed } from '../nativeAuth'
import { markSignedIn, readPendingSetup, signedInBefore } from '../pendingSetup'
import { GuestSetup, LanguageSwitch } from './GuestSetup'
import { t } from '@lingui/core/macro'
import { Trans } from '@lingui/react/macro'
import { BrandMark } from './ui/BrandMark'

type Gate = 'loading' | 'signed-in' | 'signed-out'

/** Shows the app once the visitor is signed in (or the deployment has no sign-in). Signed
 *  out, someone new goes through setup first and signs in at the end, to save their
 *  programme (GuestSetup); someone who has signed in on this device before gets the
 *  sign-in screen, with a way into setup. */
export function AuthGate({ children }: { children: ReactNode }) {
  const [gate, setGate] = useState<Gate>('loading')
  useEffect(() => {
    setSignedOutHandler(() => setGate('signed-out'))
    setSignedInHandler(() => setGate('signed-in'))
    initAuth()
      .then((s) => setGate(s.mode === 'token' ? (s.guest ? 'signed-out' : 'signed-in') : s.signedIn ? 'signed-in' : 'signed-out'))
      .catch(() => setGate('signed-out'))
  }, [])
  useEffect(() => { if (gate === 'signed-in' && canSignIn()) markSignedIn() }, [gate])
  if (gate === 'loading') return <div className="signin-screen" aria-busy="true" />
  if (gate === 'signed-out') return <SignedOut />
  return <>{children}</>
}

function SignedOut() {
  const [setup, setSetup] = useState(() => readPendingSetup() !== null || !signedInBefore())
  if (setup) return <GuestSetup onSignIn={() => setSetup(false)} />
  return <SignInScreen onNew={() => setSetup(true)} />
}

const PROVIDER_LABEL = (): Record<SignInOption['kind'], string> => ({
  apple: t`Continue with Apple`,
  google: t`Continue with Google`,
})

/** The sign-in buttons: each one-tap provider, then email. `locked`: shown but not yet
 *  usable (the privacy agreement isn't ticked). `joining`: most have no account yet, and
 *  signing in makes it. */
export function SignInButtons({ locked = false, joining = false }: { locked?: boolean; joining?: boolean }) {
  // Which button is opening its page ('' = the general one), null = none.
  const [busy, setBusy] = useState<string | null>(null)
  const [failed, setFailed] = useState(false)
  const options = signInOptions()
  const go = (idpId?: string) => {
    setBusy(idpId ?? '')
    setFailed(false)
    signIn(idpId).catch((err: unknown) => {
      setBusy(null)
      setFailed(!(err instanceof SignInClosed))
    })
  }
  return (
    <>
      {options.map((o) => (
        <button
          key={o.kind}
          className={`btn block signin-provider signin-${o.kind}`}
          onClick={() => go(o.idp_id)}
          disabled={locked || busy !== null}
        >
          <ProviderMark kind={o.kind} />
          {busy === o.idp_id ? t`Opening sign-in…` : PROVIDER_LABEL()[o.kind]}
        </button>
      ))}
      <button
        className={`btn block ${options.length ? 'secondary' : 'primary'}`}
        onClick={() => go()}
        disabled={locked || busy !== null}
      >
        {busy === '' ? t`Opening sign-in…` : options.length ? (joining ? t`Continue with email` : t`Sign in with email`) : joining ? t`Create account or sign in` : t`Sign in`}
      </button>
      {failed && <p className="signin-error"><Trans>Couldn't reach the sign-in page. Check your connection and try again.</Trans></p>}
    </>
  )
}

function SignInScreen({ onNew }: { onNew: () => void }) {
  return (
    <main className="signin-screen">
      <span className="brand"><BrandMark />Alpeak</span>
      <LanguageSwitch className="welcome-lang" />
      <div className="signin-card">
        <h1 className="welcome-title"><Trans>Training that fits <strong>you</strong></Trans></h1>
        <p className="muted"><Trans>Sign in to pick up where you left off.</Trans></p>
        <SignInButtons />
        <button className="link-btn" onClick={onNew}><Trans>New here? Start with a few questions</Trans></button>
      </div>
    </main>
  )
}

/** The providers' own marks, as their button guidelines ask. */
export function ProviderMark({ kind }: { kind: SignInOption['kind'] }) {
  if (kind === 'apple') {
    return (
      <svg className="signin-mark" viewBox="0 0 24 24" aria-hidden="true">
        <path
          fill="currentColor"
          d="M16.37 12.73c-.02-2.3 1.88-3.4 1.96-3.46-1.07-1.56-2.73-1.78-3.32-1.8-1.41-.14-2.76.83-3.48.83-.72 0-1.82-.81-3-.79-1.54.02-2.96.9-3.76 2.27-1.6 2.78-.41 6.9 1.15 9.16.76 1.1 1.67 2.34 2.86 2.3 1.15-.05 1.58-.74 2.97-.74 1.38 0 1.77.74 2.98.72 1.23-.02 2.01-1.12 2.76-2.23.87-1.28 1.23-2.52 1.25-2.58-.03-.01-2.4-.92-2.42-3.65zM14.1 5.98c.63-.77 1.06-1.83.94-2.89-.91.04-2.01.61-2.66 1.37-.58.67-1.09 1.75-.96 2.79 1.02.08 2.05-.52 2.68-1.27z"
        />
      </svg>
    )
  }
  return (
    <svg className="signin-mark" viewBox="0 0 24 24" aria-hidden="true">
      <path fill="#4285F4" d="M22.56 12.25c0-.78-.07-1.53-.2-2.25H12v4.26h5.92a5.06 5.06 0 0 1-2.2 3.32v2.76h3.56c2.08-1.92 3.28-4.74 3.28-8.09z" />
      <path fill="#34A853" d="M12 23c2.97 0 5.46-.98 7.28-2.66l-3.56-2.76c-.98.66-2.24 1.06-3.72 1.06-2.86 0-5.29-1.93-6.16-4.53H2.18v2.84A11 11 0 0 0 12 23z" />
      <path fill="#FBBC05" d="M5.84 14.11a6.6 6.6 0 0 1 0-4.22V7.05H2.18a11 11 0 0 0 0 9.9l3.66-2.84z" />
      <path fill="#EA4335" d="M12 5.38c1.62 0 3.06.56 4.21 1.64l3.15-3.15C17.45 2.09 14.97 1 12 1 7.7 1 3.99 3.47 2.18 7.05l3.66 2.84c.87-2.6 3.3-4.51 6.16-4.51z" />
    </svg>
  )
}
