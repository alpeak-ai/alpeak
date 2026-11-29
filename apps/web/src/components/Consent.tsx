import { useEffect, useState, type ReactNode } from 'react'

import { deleteMyAccount, giveConsent, getConsent } from '../api'
import { signInEnabled, signOut } from '../auth'
import { Sheet } from './ui/Sheet'

type Gate = 'loading' | 'ask' | 'blocked' | 'waiting' | 'unverified' | 'ok'

/** Which screen a refused first call means. Offline start: let the app open on what it
 *  has cached; the server still checks every call. */
export function gateFor(error: unknown): Gate {
  const e = String(error)
  if (e.includes('account_blocked')) return 'blocked'
  if (e.includes('access_pending')) return 'waiting'
  if (e.includes('email_unverified')) return 'unverified'
  return 'ok'
}

/** After sign-in, before anything else: someone not let in yet sees that they're on the
 *  list; a member agrees to how their training and health data is used (the server
 *  refuses everything else until then). The owner and a self-hosted single user are never
 *  asked. */
export function ConsentGate({ children }: { children: ReactNode }) {
  const [gate, setGate] = useState<Gate>(signInEnabled() ? 'loading' : 'ok')
  const [version, setVersion] = useState('')
  const [check, setCheck] = useState(0)
  useEffect(() => {
    if (!signInEnabled()) return
    getConsent()
      .then((c) => {
        setVersion(c.version)
        setGate(c.required ? 'ask' : 'ok')
      })
      .catch((e: unknown) => setGate(gateFor(e)))
  }, [check])
  if (gate === 'loading') return <div className="signin-screen" aria-busy="true" />
  if (gate === 'blocked') return <BlockedScreen />
  if (gate === 'waiting') return <WaitingScreen onCheck={() => setCheck((n) => n + 1)} />
  if (gate === 'unverified') return <UnverifiedScreen />
  if (gate === 'ask') return <ConsentScreen version={version} onDone={() => setGate('ok')} />
  return <>{children}</>
}

/** Signed in, not let in yet (the server's join gate). No internals: no tiers, trials or
 *  codes (product rule). */
function WaitingScreen({ onCheck }: { onCheck: () => void }) {
  const [confirm, setConfirm] = useState(false)
  const [busy, setBusy] = useState(false)
  const [failed, setFailed] = useState(false)
  return (
    <main className="signin-screen" data-testid="waiting-screen">
      <div className="signin-card">
        <h1>You're on the list</h1>
        <p>Thanks for signing up. Alpeak is opening to a few people at a time, and we'll let you in soon. Open the app again later to start.</p>
        <button className="btn primary block" onClick={onCheck}>Check again</button>
        <button className="btn secondary block" onClick={() => { void signOut() }}>Sign out</button>
        {confirm ? (
          <>
            <p className="hint">This removes your sign-in and anything we stored about you. You can sign up again any time.</p>
            <button className="btn danger block" disabled={busy} onClick={async () => {
              setBusy(true)
              setFailed(false)
              try {
                await deleteMyAccount()
                await signOut()
              } catch {
                setFailed(true)
                setBusy(false)
              }
            }}>{busy ? 'Deleting…' : 'Delete my sign-in'}</button>
            {failed && <p className="hint">That didn't work. Try again in a moment.</p>}
          </>
        ) : (
          <button className="link-btn" onClick={() => setConfirm(true)}>Delete my sign-in</button>
        )}
      </div>
    </main>
  )
}

function UnverifiedScreen() {
  return (
    <main className="signin-screen" data-testid="unverified-screen">
      <div className="signin-card">
        <h1>Confirm your email first</h1>
        <p>We need to know this email address is yours. Open the link we sent when you signed up, then sign in again.</p>
        <button className="btn primary block" onClick={() => { void signOut() }}>Sign in again</button>
      </div>
    </main>
  )
}

function BlockedScreen() {
  return (
    <main className="signin-screen">
      <div className="signin-card">
        <h1>Your account is paused</h1>
        <p>You can't use the app with this account right now. If you think that's a mistake, write to {PRIVACY.contact}.</p>
        <button className="btn secondary block" onClick={() => { void signOut() }}>Sign out</button>
      </div>
    </main>
  )
}

function ConsentScreen({ version, onDone }: { version: string; onDone: () => void }) {
  const [agreed, setAgreed] = useState(false)
  const [adult, setAdult] = useState(false)
  const [busy, setBusy] = useState(false)
  const [failed, setFailed] = useState(false)
  const [notice, setNotice] = useState(false)
  return (
    <main className="signin-screen">
      <div className="signin-card consent-card">
        <h1>Before we start</h1>
        <p>Your coach plans your training from your workouts, health data like heart rate and sleep, and anything you tell it, such as an injury. That's sensitive, so we ask first.</p>
        <ul className="consent-points">
          <li>It's used only to coach you, never sold or used for ads.</li>
          <li>An AI writes your coach's replies and suggests changes to your plan. To do that it reads your training, your health data and your chat. It never gets your name or email, and your data isn't used to train AI.</li>
          <li>You can change your mind any time in Settings → Your data: stop the app using your data, download it or delete it.</li>
        </ul>
        <button className="link-btn" onClick={() => setNotice(true)}>Read the privacy notice</button>
        <label className="consent-check">
          <input type="checkbox" checked={agreed} onChange={(e) => setAgreed(e.target.checked)} />
          <span>I agree that my training and health data, including from apps I connect like Garmin, is used by AI to coach me.</span>
        </label>
        <label className="consent-check">
          <input type="checkbox" checked={adult} onChange={(e) => setAdult(e.target.checked)} />
          <span>I'm 18 or older.</span>
        </label>
        <button className="btn primary block" disabled={!agreed || !adult || busy} onClick={async () => {
          setBusy(true)
          setFailed(false)
          try {
            await giveConsent(version)
            onDone()
          } catch {
            setFailed(true)
            setBusy(false)
          }
        }}>{busy ? 'Saving…' : 'Continue'}</button>
        <button className="btn secondary block" disabled={busy} onClick={() => { void signOut() }}>Not now</button>
        {failed && <p className="signin-error">Couldn't save that. Check your connection and try again.</p>}
      </div>
      {notice && <PrivacyNotice onClose={() => setNotice(false)} />}
    </main>
  )
}

/** The privacy notice, in plain words. */
export function PrivacyNotice({ onClose }: { onClose: () => void }) {
  return (
    <Sheet title="Privacy notice" onClose={onClose}>
      <div className="privacy-notice">
        <h3>How AI is used</h3>
        <p>An AI service writes your coach's replies, suggests changes to your plan, and picks out facts you mention in chat, like an injury or a favourite exercise. To do that it reads what it needs for that moment: your goals, your plan, recent workouts, health data like sleep and heart rate, and your chat. Your training plan is built by fixed coaching rules, from your answers and the facts the AI picked out. When your first plan is built, the AI also checks it against what you asked for and may make a few small adjustments, which pass the same safety checks and are listed for you straight away. After that, the AI's changes reach your plan only when you approve them.</p>
        <p>The AI never gets your name, email or account details. Your data isn't used to train AI, by us or by the AI service, which is run by a European company. It's used only to write for you. The AI service may keep a request for up to 30 days to check for abuse, then deletes it.</p>
        <p>This happens only with your OK. You can take it back any time in Settings → Your data: the app then stops using your data, AI included, until you agree again.</p>
        <h3>What the app keeps</h3>
        <p>Only what it needs to coach you: your goals, profile and training plan, the workouts you log or import, health data from apps you connect (like heart rate and sleep), readiness check-ins, your chat with the coach, and the email you sign in with.</p>
        <h3>What it's for</h3>
        <p>Building your plan, adjusting it as you train and answering your questions. Your data is never sold or used for ads.</p>
        <h3>Who it's for</h3>
        <p>Adults, 18 and over. The coach plans training; it isn't medical advice. If something feels wrong, like chest pain, fainting or numbness, stop and see a doctor.</p>
        <h3>Apps you connect</h3>
        <p>When you connect Garmin, it shares your workouts, sleep and heart rate with the app, and the app puts your planned workouts on your Garmin calendar so they reach your watch. Garmin handles your data under <a href="https://www.garmin.com/privacy/connect" target="_blank" rel="noreferrer">its own privacy policy</a>. Your phone's health app works the same way, and you choose there what the app may read. Disconnect any app in Settings → Integrations.</p>
        <h3>Who helps us run it</h3>
        <p>A few trusted services do part of the work: one handles signing in (if you pick Apple or Google, they confirm it's you and share your name and email), the AI service writes the coach's replies, and the apps you choose to connect share your workouts. A hosting company in Switzerland runs the servers, a network security service stands in front of them to keep attacks out (what you send and receive passes through it), and encrypted backup copies are stored with storage companies in Switzerland and the European Union, who cannot read them. Some of these services are run by companies in the United States. Your data is protected there by the Swiss-US and EU-US Data Privacy Frameworks, or by standard contract terms approved for that purpose.</p>
        <h3>How long</h3>
        <p>As long as you use the app. Chat messages older than 90 days are summed up and removed; your most recent messages always stay.</p>
        <h3>Your choices</h3>
        <p>In Settings → Your data you can stop the app using your data, download all of it, or delete your account. Deleting removes your data and your sign-in. We keep only your plan type, usage counts, a note that you withdrew your agreement and a scrambled fingerprint of your email, so a new free trial can't be started with it. Encrypted backup copies are kept for up to six months, then they are gone too. Want something corrected? Just write to us. You also have the right to contact your local data protection authority.</p>
        <p className="muted">Run by {PRIVACY.controller}, {PRIVACY.contact}. Version {PRIVACY.version}.</p>
      </div>
    </Sheet>
  )
}

// The details only the person running the service can fill in.
const PRIVACY = {
  // The version people agree to: the same as app/coach/consent.py CURRENT_VERSION and
  // public/privacypolicy.html (tests/test_consent_version.py keeps them in step).
  version: '2026-11-28.1',
  controller: 'Thibault Jeandet',
  contact: 'info@alpeak.ai',
}
