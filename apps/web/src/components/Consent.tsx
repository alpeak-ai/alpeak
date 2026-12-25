import { useEffect, useState, type ReactNode } from 'react'

import { deleteMyAccount, giveConsent, getConsent } from '../api'
import { sendCameFrom } from '../cameFrom'
import { serverSendsEmail, signInEnabled, signOut } from '../auth'
import { clearPendingAgreement, readPendingAgreement } from '../pendingSetup'
import { testMemberId } from '../testMember'
import { Sheet } from './ui/Sheet'
import { t } from '@lingui/core/macro'
import { Trans } from '@lingui/react/macro'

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
 *  refuses everything else until then). Someone new usually agreed already, on the "Save
 *  your plan" sheet at the end of setup (GuestSetup.tsx): that agreement is recorded here
 *  and they go straight in. Everyone signed in is asked, admins too; only a
 *  server without sign-in, which has one user running it for themselves, never asks. */
export function ConsentGate({ children }: { children: ReactNode }) {
  // A preview's throwaway test member is a newcomer too (testMember.ts): asked like one,
  // though the preview itself runs on the shared token.
  const asked = signInEnabled() || testMemberId() !== null
  const [gate, setGate] = useState<Gate>(asked ? 'loading' : 'ok')
  const [version, setVersion] = useState('')
  const [changes, setChanges] = useState<string[] | null>(null)
  const [check, setCheck] = useState(0)
  useEffect(() => {
    if (!asked) return
    getConsent()
      .then(async (c) => {
        setVersion(c.version)
        setChanges(changesSince(c.agreed_version))
        if (!c.required) { clearPendingAgreement(); sendCameFrom(); setGate('ok'); return }
        // Agreed in setup before signing in: record it, no second ask.
        if (readPendingAgreement() === c.version) {
          try {
            await giveConsent(c.version)
            clearPendingAgreement()
            sendCameFrom(true)
            setGate('ok')
            return
          } catch (e) {
            const g = gateFor(e)
            if (g !== 'ok') { setGate(g); return }
          }
        }
        setGate('ask')
      })
      .catch((e: unknown) => setGate(gateFor(e)))
  }, [asked, check])
  if (gate === 'loading') return <div className="signin-screen" aria-busy="true" />
  if (gate === 'blocked') return <BlockedScreen />
  if (gate === 'waiting') return <WaitingScreen onCheck={() => setCheck((n) => n + 1)} />
  if (gate === 'unverified') return <UnverifiedScreen />
  if (gate === 'ask') return <ConsentScreen version={version} changes={changes} onDone={() => { sendCameFrom(true); setGate('ok') }} />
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
        <h1><Trans>You're on the list</Trans></h1>
        <p>{serverSendsEmail()
          ? t`Thanks for signing up. Alpeak is opening to a few people at a time, and we'll let you in soon. We'll email you as soon as you're in.`
          : t`Thanks for signing up. Alpeak is opening to a few people at a time, and we'll let you in soon. Open the app again later to start.`}</p>
        <button className="btn primary block" onClick={onCheck}><Trans>Check again</Trans></button>
        <button className="btn secondary block" onClick={() => { void signOut() }}><Trans>Sign out</Trans></button>
        {confirm ? (
          <>
            <p className="hint"><Trans>This removes your sign-in and anything we stored about you. You can sign up again any time.</Trans></p>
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
            }}>{busy ? t`Deleting…` : t`Delete my sign-in`}</button>
            {failed && <p className="hint"><Trans>That didn't work. Try again in a moment.</Trans></p>}
          </>
        ) : (
          <button className="link-btn" onClick={() => setConfirm(true)}><Trans>Delete my sign-in</Trans></button>
        )}
      </div>
    </main>
  )
}

function UnverifiedScreen() {
  return (
    <main className="signin-screen" data-testid="unverified-screen">
      <div className="signin-card">
        <h1><Trans>Confirm your email first</Trans></h1>
        <p><Trans>We need to know this email address is yours. Open the link we sent when you signed up, then sign in again.</Trans></p>
        <button className="btn primary block" onClick={() => { void signOut() }}><Trans>Sign in again</Trans></button>
      </div>
    </main>
  )
}

function BlockedScreen() {
  return (
    <main className="signin-screen">
      <div className="signin-card">
        <h1><Trans>Your account is paused</Trans></h1>
        <p><Trans>You can't use the app with this account right now. If you think that's a mistake, write to {PRIVACY.contact}.</Trans></p>
        <button className="btn secondary block" onClick={() => { void signOut() }}><Trans>Sign out</Trans></button>
      </div>
    </main>
  )
}

/** What each new version of the privacy notice changed, newest last. Every change since
 *  CHANGES_LISTED_SINCE is here, so someone who agreed to that version or a later one is
 *  shown only what changed; anyone else reads the whole thing. A new version people must
 *  agree to again (app/coach/consent.py CURRENT_VERSION) adds its line here. */
const NOTICE_CHANGES: { version: string; text: () => string }[] = [
  { version: '2026-12-19.1', text: () => t`If something goes wrong in the app, we save a short error report on our servers to fix it: what went wrong, when and on which screen. Never your workouts, messages or health data. These reports are deleted after 30 days.` },
  { version: '2026-12-24.1', text: () => t`The AI now writes your training plan itself, from what you told Alpeak and how your training goes. Before, fixed rules built it and the AI only made small adjustments. It's the same AI service as before, and Alpeak still checks that the plan fits your equipment, injuries and time.` },
]
const CHANGES_LISTED_SINCE = '2026-12-09.1'

export function changesSince(agreed: string | null | undefined): string[] | null {
  if (!agreed || agreed < CHANGES_LISTED_SINCE) return null
  const list = NOTICE_CHANGES.filter((c) => c.version > agreed).map((c) => c.text())
  return list.length ? list : null
}

function ConsentScreen({ version, changes, onDone }: { version: string; changes: string[] | null; onDone: () => void }) {
  const [agreed, setAgreed] = useState(false)
  const [adult, setAdult] = useState(false)
  const [busy, setBusy] = useState(false)
  const [failed, setFailed] = useState(false)
  const [notice, setNotice] = useState(false)
  async function save() {
    setBusy(true)
    setFailed(false)
    try {
      await giveConsent(version)
      onDone()
    } catch {
      setFailed(true)
      setBusy(false)
    }
  }
  return (
    <main className="signin-screen">
      {changes ? (
        <div className="signin-card consent-card" data-testid="consent-changes">
          <h1><Trans>What's new in our privacy notice</Trans></h1>
          {changes.map((c) => <p key={c}>{c}</p>)}
          <button className="link-btn" onClick={() => setNotice(true)}><Trans>Read the privacy notice</Trans></button>
          <button className="btn primary block" disabled={busy} onClick={() => void save()}>{busy ? t`Saving…` : t`Agree and continue`}</button>
          <button className="btn secondary block" disabled={busy} onClick={() => { void signOut() }}><Trans>Not now</Trans></button>
          {failed && <p className="signin-error"><Trans>Couldn't save that. Check your connection and try again.</Trans></p>}
        </div>
      ) : (
      <div className="signin-card consent-card">
        <h1><Trans>Before we start</Trans></h1>
        <p><Trans>Your coach works from your workouts, health data like heart rate and sleep, and what you tell it. That's sensitive, so we ask first.</Trans></p>
        <ul className="consent-points">
          <li><Trans><strong>The AI never gets your name or email, and your data never trains AI.</strong> It reads your training, health data and chat to write your coach's replies and plan changes.</Trans></li>
          <li><Trans><strong>Never sold, never used for ads.</strong> It's used only to coach you.</Trans></li>
          <li><Trans><strong>Stop, download or delete your data</strong> any time in Settings → Your data.</Trans></li>
        </ul>
        <button className="link-btn" onClick={() => setNotice(true)}><Trans>Read the privacy notice</Trans></button>
        <label className="consent-check">
          <input type="checkbox" checked={agreed} onChange={(e) => setAgreed(e.target.checked)} />
          <span><Trans>I agree that my training and health data, including from apps I connect like Garmin, is used by AI to coach me.</Trans></span>
        </label>
        <label className="consent-check">
          <input type="checkbox" checked={adult} onChange={(e) => setAdult(e.target.checked)} />
          <span><Trans>I'm 18 or older.</Trans></span>
        </label>
        <button className="btn primary block" disabled={!agreed || !adult || busy} onClick={() => void save()}>{busy ? t`Saving…` : t`Continue`}</button>
        <button className="btn secondary block" disabled={busy} onClick={() => { void signOut() }}><Trans>Not now</Trans></button>
        {failed && <p className="signin-error"><Trans>Couldn't save that. Check your connection and try again.</Trans></p>}
      </div>
      )}
      {notice && <PrivacyNotice onClose={() => setNotice(false)} />}
    </main>
  )
}

/** The privacy notice, in plain words. */
export function PrivacyNotice({ onClose }: { onClose: () => void }) {
  return (
    <Sheet title={t`Privacy notice`} onClose={onClose}>
      <div className="privacy-notice">
        <h3><Trans>How AI is used</Trans></h3>
        <p><Trans>An AI service writes your coach's replies, makes changes to your plan when you ask, and picks out facts you mention in chat, like an injury or a favourite exercise. To do that it reads what it needs for that moment: your goals, your plan, recent workouts, health data like sleep and heart rate, and your chat. Your training plan is written by the AI, from what you told Alpeak and how your training goes. The app then checks it against your equipment, injuries and time, and sets the weights and rests. If you agree during setup, before you have an account, the AI reads your setup answers to pick your first week. We don't store those answers until you create your account. Changes the AI makes later pass the same checks, your coach says what it changed, and you can undo them.</Trans></p>
        <p><Trans>The AI never gets your name, email or account details. Your data isn't used to train AI, by us or by the AI service, which is run by a European company. It's used only to write for you. The AI service may keep a request for up to 30 days to check for abuse, then deletes it.</Trans></p>
        <p><Trans>You agree to this when you start. You can withdraw it any time in Settings → Your data: the app then stops using your data, AI included, until you agree again.</Trans></p>
        <h3><Trans>What the app keeps</Trans></h3>
        <p><Trans>Only what it needs to coach you: your goals, profile and training plan, the workouts you log or import, health data from apps you connect (like heart rate and sleep), readiness check-ins, your chat with the coach, and the email you sign in with. If you pay, also which membership you have, never your card details. If you tell us what you think of Alpeak, we keep your answer with your account.</Trans></p>
        <p><Trans>If something goes wrong in the app, we save a short error report on our servers to fix it: what went wrong, when and on which screen. Never your workouts, messages or health data. These reports are deleted after 30 days.</Trans></p>
        <h3><Trans>What it's for</Trans></h3>
        <p><Trans>Building your plan, adjusting it as you train and answering your questions. To see what to improve, we also count how often each part of the app is used, as daily totals that don't say who did what. Your data is never sold or used for ads.</Trans></p>
        <p><Trans>If you joined through a link with a short code in it, like an ad or a post, we keep that code to see which links bring people, only as totals.</Trans></p>
        <p><Trans>If the link was a friend's invite, we use it to give you both a free month once you've trained on 3 different days. Your friend then learns that someone they invited did, not who. If you invite someone, they see your first name.</Trans></p>
        <h3><Trans>Who it's for</Trans></h3>
        <p><Trans>Adults, 18 and over. The coach plans training; it isn't medical advice. If something feels wrong, like chest pain, fainting or numbness, stop and see a doctor.</Trans></p>
        <h3><Trans>Apps you connect</Trans></h3>
        <p><Trans>When you connect Garmin, you choose on Garmin's own page what it shares, and Garmin then sends your workouts, sleep and heart rate to the app. Garmin handles your data under <a href="https://www.garmin.com/privacy/connect" target="_blank" rel="noreferrer">its own privacy policy</a>.</Trans></p>
        <p><Trans>When you connect your phone's health app, it shares your workouts, sleep and heart rate with the app. You choose there what the app may read. Disconnect any app in Settings → Connected apps.</Trans></p>
        <p><Trans>If you let the phone app read your calendar, it looks at the next three weeks on your phone and sends when you're busy, travelling or doing sport. If you agree, it also sends the names of your events and calendars once, so an AI can tell a trip from a meeting. We don't keep those names. Places, notes and guests never leave your phone. Your coach moves workouts around your events. Only the next three weeks are kept. Turn calendar access off in your phone's settings and what was sent is deleted the next time you open the app.</Trans></p>
        <h3><Trans>Who helps us run it</Trans></h3>
        <p><Trans>A few trusted services do part of the work: one handles signing in (if you pick Apple or Google, they confirm it's you and share your name and email), the AI service writes the coach's replies, and the apps you choose to connect share your workouts. If you pay on the website, Link, Stripe's payment service, sells the membership on our behalf: it takes the payment, handles sales tax and sends your receipts, and never sees your training or health data. If you pay in the phone app, Apple or Google sell it instead, and RevenueCat checks the purchase with them: it gets an id we make for your account and what you bought, never your name, email, training or health data. If you allow notifications in the phone app, Apple or Google deliver them: they get a code for your phone and the notification's short text (a change to your week or a question from the coach), never your health data. An email service in Switzerland sends the few emails the app writes to you. A hosting company in Switzerland runs the servers, a network security service stands in front of them to keep attacks out (what you send and receive passes through it), and encrypted backup copies are stored with storage companies in Switzerland and the European Union, who cannot read them. Some of these services are run by companies in the United States. Your data is protected there by the Swiss-US and EU-US Data Privacy Frameworks, or by standard contract terms approved for that purpose.</Trans></p>
        <p><Trans>When you plan a trip and say you'll train at a gym there, Google Maps finds gyms near where you're staying, or in the town. It gets the address or the town, and what you type to find it, never who you are. If your calendar has the address or the town of your trip, the app fills it in for you.</Trans></p>
        <h3><Trans>How long</Trans></h3>
        <p><Trans>Until you delete your account, which you can do any time. Chat messages older than 90 days are summed up and removed; your most recent messages always stay.</Trans></p>
        <h3><Trans>Your choices</Trans></h3>
        <p><Trans>In Settings → Your data you can stop the app using your data, download all of it, or delete your account. Deleting removes your data and your sign-in. We keep only your plan type, usage counts, a note that you withdrew your agreement and a scrambled fingerprint of your email, so a new free trial can't be started with it. Deleting also cancels a membership bought on the website; one bought in the phone app can only be cancelled in the App Store or Google Play. Stripe, Apple and Google keep the record of your payments as tax law requires. Encrypted backup copies are kept for up to six months, then they are gone too. Want something corrected? Just write to us. You also have the right to contact your local data protection authority.</Trans></p>
        <p className="muted"><Trans>Run by {PRIVACY.controller}, {PRIVACY.contact}. Version {PRIVACY.version}.</Trans></p>
      </div>
    </Sheet>
  )
}

// The details only the person running the service can fill in.
export const PRIVACY = {
  // The version people agree to: the same as app/coach/consent.py CURRENT_VERSION and
  // public/privacypolicy.html (tests/test_consent_version.py keeps them in step).
  version: '2026-12-24.1',
  controller: 'Thibault Jeandet',
  contact: 'info@alpeak.ai',
}
