import { useEffect, useMemo, useState } from 'react'
import { plural, t } from '@lingui/core/macro'
import { useLingui } from '@lingui/react'
import { Trans } from '@lingui/react/macro'
import { getSetupQuestions, previewSetup } from '../api'
import { activate, LANGUAGE_NAMES, PREVIEW, SHIPPED } from '../i18n'
import { Figure } from '../figure/Figure'
import { MOVEMENTS } from '../figure/movements'
import { readPendingAgreement, readPendingSetup, savePendingAgreement, savePendingSetup, clearPendingAgreement } from '../pendingSetup'
import { PRIVACY, PrivacyNotice } from './Consent'
import type { OnboardingQuestion, OnboardingRecap, Session } from '../types'
import type { Movement } from '../figure/skeleton'
import { FigureThumb } from '../figure/Figure'
import { fmtDay, focusLabel } from '../lib/plan'
import { SCREENS, screenOf, SetupFlow, type SetupAnswers } from './SetupFlow'
import { SignInButtons } from './SignIn'
import { Icon } from './ui/Icon'
import { Sheet } from './ui/Sheet'
import { BrandMark } from './ui/BrandMark'

type Stage = 'intro' | 'flow' | 'reveal'

/** Setup before signing in: the welcome, the setup questions and the programme they'd
 *  get, with no account yet. Signing in is the last step, from the programme screen, to
 *  save it. Nothing here calls the coach or stores anything on the server: the answers
 *  stay on this device (pendingSetup.ts) and are sent once the account exists (Coach.tsx).
 *  `onSignIn`: "I already have an account". */
export function GuestSetup({ onSignIn }: { onSignIn: () => void }) {
  const [pending] = useState(() => readPendingSetup())
  const [questions, setQuestions] = useState<OnboardingQuestion[] | null>(null)
  const [stage, setStage] = useState<Stage>(pending ? 'reveal' : 'intro')
  const [answers, setAnswers] = useState<SetupAnswers | null>(
    pending ? { answers: pending.answers, dumbbell_max_kg: pending.dumbbell_max_kg, note: pending.note, words: pending.words } : null)
  const [recap, setRecap] = useState<OnboardingRecap | null>(null)
  const [week, setWeek] = useState<Session[]>([])
  const [failed, setFailed] = useState(false)
  const [attempt, setAttempt] = useState(0)
  const [start, setStart] = useState(0)
  const [reopen, setReopen] = useState(0)
  const [saving, setSaving] = useState(false)
  // The questions and the programme come from the server in the reader's language: asked
  // again when they switch it here.
  const { i18n: { locale } } = useLingui()

  useEffect(() => {
    setFailed(false)
    getSetupQuestions().then(setQuestions).catch(() => setFailed(true))
  }, [attempt, locale])
  useEffect(() => { setRecap(null) }, [locale])

  useEffect(() => {
    if (stage !== 'reveal' || !answers || recap) return
    setFailed(false)
    previewSetup(answers.answers, answers.dumbbell_max_kg)
      .then((r) => {
        if (r.recap) { setRecap(r.recap); setWeek(r.week ?? []) }
        // Something still to answer: its screen opens (never the first screen again).
        else { setStart(screenOf(r.missing ?? 'goal')); setReopen((n) => n + 1); setStage('flow') }
      })
      .catch(() => setFailed(true))
  }, [stage, answers, recap, attempt])

  // Opened again after a reload: the flow starts from what was answered.
  const flowQuestions = useMemo(() => (questions ?? []).map((q) => {
    const had = pending?.answers[q.step]
    return had && q.step !== 'body' ? { ...q, preselected: had } : q
  }), [questions, pending])

  const done = (a: SetupAnswers) => {
    setAnswers(a)
    setRecap(null)
    savePendingSetup(a)
    setStage('reveal')
  }
  const edit = (screen: number) => { setStart(screen); setReopen((n) => n + 1); setStage('flow') }

  if (failed) {
    return (
      <main className="signin-screen" data-testid="guest-offline">
        <div className="signin-card">
          <h1><Trans>Can't reach Alpeak</Trans></h1>
          <p className="muted"><Trans>Check your connection and try again.</Trans></p>
          <button className="btn primary block" onClick={() => setAttempt((n) => n + 1)}><Trans>Try again</Trans></button>
        </div>
      </main>
    )
  }

  const intro = stage === 'intro' && (
      <div className="app welcome-app">
        <div className="welcome" data-testid="welcome">
          <span className="brand"><BrandMark />Alpeak</span>
          <LanguageSwitch className="welcome-lang" />
          <div className="welcome-card">
            <div className="welcome-figure"><Figure movement={MOVEMENTS.goblet_squat} bare /></div>
            <h1 className="welcome-title"><Trans>Training that fits <strong>you</strong></Trans></h1>
            <p className="welcome-coach">
              <span className="flow-coach-ic" aria-hidden="true"><Icon name="coach" size={15} /></span>
              <span><Trans>I'm your coach. Tell me a little about you and I'll build training around your week, then adjust it as you go.</Trans></span>
            </p>
            <div className="welcome-actions">
              {/* Back here after answering: their programme is where they left it. */}
              <button className="btn primary block" disabled={!questions} onClick={() => setStage(answers ? 'reveal' : 'flow')}><Trans>Get started</Trans></button>
              <button className="btn ghost block" onClick={onSignIn}><Trans>I already have an account</Trans></button>
            </div>
          </div>
        </div>
      </div>
  )

  return (
    <>
    {intro}
    {/* Kept mounted behind the first screen too, so the X and then "Get started" find every
        answer as left (unmounted, the flow came back with only what was saved on this
        device, and Finish could refuse a screen they could no longer see). */}
    <div className="app setting-up" hidden={stage === 'intro'}>
      <main className="main coach-main">
        {/* Kept open behind the programme, so "Change answers" finds every answer as left. */}
        <div className="coach setup-mode" hidden={stage !== 'flow'}>
          {questions && (
            <SetupFlow questions={flowQuestions} busy={false} start={start} reopen={reopen}
              corner={<GuestCorner onExit={() => setStage('intro')} />}
              words={pending?.words}
              // Changing answers from the programme: back to it. Otherwise the way out is the
              // corner's, to the first screen.
              onClose={answers ? () => setStage('reveal') : undefined} closeIsBack
              onDone={done} />
          )}
        </div>
        {stage === 'reveal' && (
          <div className="coach setup-mode">
            {recap ? (
              <GuestPlan recap={recap} week={week} told={!!answers?.note} onBack={() => edit(screenOf('injuries'))} onEdit={() => edit(0)}
                onExit={() => setStage('intro')}
                onSave={() => setSaving(true)} />
            ) : <div className="signin-screen" aria-busy="true" aria-label={t`Loading`} />}
          </div>
        )}
      </main>
      {saving && <SaveSheet onClose={() => setSaving(false)} />}
    </div>
    </>
  )
}

/** Top right of every screen before signing in: the language, and a way back to the first
 *  screen (where "I already have an account" is). The answers so far stay on this device. */
function GuestCorner({ onExit }: { onExit: () => void }) {
  return (
    <span className="guest-corner">
      <LanguageSwitch />
      <button className="flow-back" aria-label={t`Back to the start`} onClick={onExit}><Icon name="close" /></button>
    </span>
  )
}

/** The other languages, by their short name ("FR"), to switch the app before signing in
 *  (once signed in, Settings has it). Languages still being translated are offered too:
 *  every setup screen is translated, and the choice carries over to the account. */
export function LanguageSwitch({ className = '' }: { className?: string }) {
  const { i18n: { locale } } = useLingui()
  const others = [...SHIPPED, ...PREVIEW].filter((l) => l !== locale)
  if (!others.length) return <span className="flow-back placeholder" />
  return (
    <span className={`lang-switch ${className}`}>
      {others.map((l) => (
        <button key={l} className="lang-switch-btn" lang={l} aria-label={LANGUAGE_NAMES[l] ?? l}
          onClick={() => { void activate(l, { picked: true }) }}>{l.toUpperCase()}</button>
      ))}
    </span>
  )
}

/** Signing in to save the programme, with the privacy agreement on the same sheet: one
 *  tick (18+ and AI may use their training and health data) unlocks the sign-in buttons.
 *  Nothing personal has reached the server yet (the preview is anonymous and stores
 *  nothing), and the tick is recorded on the account right after sign-in (Consent.tsx),
 *  before any answer is saved or the coach sees anything. */
function SaveSheet({ onClose }: { onClose: () => void }) {
  const [agreed, setAgreed] = useState(() => readPendingAgreement() === PRIVACY.version)
  const [notice, setNotice] = useState(false)
  const tick = (on: boolean) => {
    setAgreed(on)
    if (on) savePendingAgreement(PRIVACY.version)
    else clearPendingAgreement()
  }
  if (notice) return <PrivacyNotice onClose={() => setNotice(false)} />
  return (
    <Sheet title={t`Save your plan`} onClose={onClose}>
      <div className="guest-save" data-testid="guest-save">
        <p className="muted">{t`Sign in and your coach builds it right away, ready on any device. No credit card needed.`}</p>
        <label className="consent-check">
          <input type="checkbox" checked={agreed} onChange={(e) => tick(e.target.checked)} />
          <span>{t`I'm 18 or older, and I agree that AI uses my training and health data to coach me.`}</span>
        </label>
        <p className="muted fine">
          {t`Never sold, never used to train AI.`}{' '}
          <button className="link-btn" onClick={() => setNotice(true)}>{t`Privacy notice`}</button>
        </p>
        <SignInButtons locked={!agreed} />
      </div>
    </Sheet>
  )
}

/** The plan they'd get, before signing in: what it is and why, and one button, to save it
 *  (signing in). Nothing is built until then. */
function GuestPlan({ recap, week, told, onBack, onEdit, onSave, onExit }: {
  recap: OnboardingRecap
  /** The first week's workouts, as the build will plan them (empty if the server didn't send them). */
  week: Session[]
  /** They wrote something of their own (a goal, what to work around): the coach reads it
   *  once they've signed in, and the programme follows it. */
  told: boolean
  onBack: () => void; onEdit: () => void; onSave: () => void
  /** Back to the first screen (signing in with an account they already have is there). */
  onExit: () => void
}) {
  const plan = recap.plan.replace(/^\w/, (x) => x.toUpperCase())
  return (
    <div className="flow reveal" data-testid="setup-reveal">
      <div className="flow-top">
        <button className="flow-back" aria-label={t`Back`} onClick={onBack}><Icon name="back" /></button>
        <div className="flow-progress" aria-hidden="true">{SCREENS.map((s) => <i key={s.id} className="on" />)}</div>
        <GuestCorner onExit={onExit} />
      </div>
      <div className="flow-body">
        <p className="flow-coach">
          <span className="flow-coach-ic" aria-hidden="true"><Icon name="coach" size={15} /></span>
          <span>{told
            ? t`Here's where I'd start. As soon as you sign in, I'll shape it around what you told me.`
            : t`Here's what I'd build for you.`}</span>
        </p>
        <p className="flow-eyebrow">{recap.title}</p>
        <h1 className="flow-title">{plan}</h1>
        {week.length > 0 && <FirstWeek week={week} />}
        <p className={week.length ? 'flow-sub reveal-why' : 'flow-sub'}>{recap.why}</p>
      </div>
      <div className="flow-foot">
        <button className="btn primary block flow-next" onClick={onSave}>{t`Save my plan`}</button>
        <button className="flow-link small center" onClick={onEdit}>{t`Change answers`}</button>
      </div>
    </div>
  )
}

/** The first week on the plan screen: each workout's day, name and length, and a still of
 *  each exercise, so what they'd do is seen at a glance (the sentence alone said little). */
function FirstWeek({ week }: { week: Session[] }) {
  const [figures, setFigures] = useState<Record<string, Movement> | null>(null)
  useEffect(() => {
    let live = true
    // Loaded on demand, like the workout details, so the first screens stay light.
    import('../figure/variants').then((m) => live && setFigures(m.FIGURES)).catch(() => {})
    return () => { live = false }
  }, [])
  return (
    <section className="reveal-week" aria-label={t`Your first week`}>
      <h2 className="reveal-week-title">{t`Your first week`}</h2>
      <ul>
        {week.map((s) => {
          const n = s.prescriptions.length
          const minutes = s.estimated_minutes
          return (
            <li key={s.id} className="reveal-day">
              <span className="srow-date">
                <span className="dow">{fmtDay(s.date, { weekday: 'short' })}</span>
                <span className="dnum num">{fmtDay(s.date, { day: 'numeric' })}</span>
              </span>
              <span className="reveal-day-body">
                <span className="srow-title">{focusLabel(s.focus)}</span>
                <span className="srow-sub">
                  {plural(n, { one: '# exercise', other: '# exercises' })}{minutes ? ` · ${t`~${minutes} min`}` : ''}
                </span>
                <span className="reveal-thumbs" aria-label={s.prescriptions.map((p) => p.display_name).join(', ')} role="img">
                  {s.prescriptions.map((p) => {
                    const fig = figures?.[p.exercise_id]
                    return <span key={p.id} className="wo-thumb" title={p.display_name}>{fig ? <FigureThumb movement={fig} /> : <Icon name="dumbbell" size={18} />}</span>
                  })}
                </span>
              </span>
            </li>
          )
        })}
      </ul>
    </section>
  )
}
