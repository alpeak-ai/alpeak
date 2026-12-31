import { useEffect, useMemo, useState, type ReactNode } from 'react'
import { t } from '@lingui/core/macro'
import { useLingui } from '@lingui/react'
import { Trans } from '@lingui/react/macro'
import { firstWeek, getSetupQuestions, previewSetup } from '../api'
import { countStep, promisedMinutes } from '../cameFrom'
import { readPendingAgreement, readPendingSetup, savePendingAgreement, savePendingSetup, clearPendingAgreement } from '../pendingSetup'
import { newLookForAll } from '../auth'
import { PRIVACY, PrivacyNotice } from './Consent'
import type { OnboardingQuestion, Session, SetupPreview } from '../types'
import type { Movement } from '../figure/skeleton'
import { FigureThumb } from '../figure/Figure'
import { fmtDay, focusLabel, isoDay, relDay } from '../lib/plan'
import { Building, useCoachStatus } from './Coach'
import { FirstScreen } from './FirstScreen'
import { HowToSheet } from './HowToSheet'
import { InvitedLine } from './Invite'
import { SCREENS, screenOf, SetupFlow, type SetupAnswers } from './SetupFlow'
import { SignInButtons } from './SignIn'
import { useBack } from '../lib/back'
import { Icon } from './ui/Icon'
import { Sheet } from './ui/Sheet'
import { LanguageSwitch } from './ui/LanguageSwitch'

export { LanguageSwitch }

type Stage = 'intro' | 'flow' | 'reveal'

/** Setup before signing in: the welcome, the setup questions, the privacy agreement and
 *  their first week, with no account yet. Signing in is the last step, from the first
 *  week's screen, to save it. The coach picks that week once they've agreed, and the
 *  programme built after signing in starts with it. Nothing is stored on the server: the
 *  answers and the week stay on this device (pendingSetup.ts) and are sent once the
 *  account exists (Coach.tsx).
 *  `onSignIn`: "I already have an account". */
export function GuestSetup({ onSignIn }: { onSignIn: () => void }) {
  const [pending] = useState(() => readPendingSetup())
  const [questions, setQuestions] = useState<OnboardingQuestion[] | null>(null)
  const [stage, setStage] = useState<Stage>(pending ? 'reveal' : 'intro')
  const [answers, setAnswers] = useState<SetupAnswers | null>(
    pending ? { answers: pending.answers, dumbbell_max_kg: pending.dumbbell_max_kg, note: pending.note, words: pending.words } : null)
  const [agreed, setAgreed] = useState(() => readPendingAgreement() === PRIVACY.version)
  // What they were shown, for these answers and this language.
  const [shown, setShown] = useState(pending?.shown ?? null)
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

  const preview = shown?.locale === locale ? shown.preview : null
  useEffect(() => {
    if (stage !== 'reveal' || !answers || !agreed || preview) return
    let live = true
    setFailed(false)
    firstWeek(answers, PRIVACY.version)
      // The coach couldn't in time: which days they'd train, at least.
      .catch(() => previewSetup(answers.answers, answers.dumbbell_max_kg))
      .then((r) => {
        if (!live) return
        // Something still to answer: its screen opens (never the first screen again).
        if (!r.recap) { setStart(screenOf(r.missing ?? 'goal')); setReopen((n) => n + 1); setStage('flow'); return }
        const now = { locale, preview: r }
        setShown(now)
        savePendingSetup({ ...answers, shown: now })
      })
      .catch(() => { if (live) setFailed(true) })
    return () => { live = false }
  }, [stage, answers, agreed, preview, locale, attempt])

  // How far visitors from an ad get, as totals per link (cameFrom.ts).
  useEffect(() => countStep('opened'), [])
  useEffect(() => { if (stage === 'reveal') countStep('answered') }, [stage])
  useEffect(() => { if (stage === 'reveal' && agreed && preview) countStep('saw_week') }, [stage, agreed, preview])

  // Opened again after a reload: the flow starts from what was answered.
  const flowQuestions = useMemo(() => (questions ?? []).map((q) => {
    const had = pending?.answers[q.step]
    if (had) return q.step !== 'body' ? { ...q, preselected: had } : q
    // The length an ad promised comes picked; they can change it like any answer.
    const minutes = q.step === 'session_minutes' ? promisedMinutes() : null
    return minutes && q.choices.some((c) => c.value === minutes) ? { ...q, preselected: [minutes] } : q
  }), [questions, pending])

  const done = (a: SetupAnswers) => {
    // The same answers keep the week they already saw.
    if (!answers || JSON.stringify(a) !== JSON.stringify(answers)) {
      setAnswers(a)
      setShown(null)
      savePendingSetup(a)
    }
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
        <FirstScreen look={newLookForAll()}>
          <InvitedLine />
          {/* Back here after answering: their programme is where they left it. */}
          <button className="btn primary block" disabled={!questions} onClick={() => setStage(answers ? 'reveal' : 'flow')}><Trans>Get started</Trans></button>
          <button className="btn ghost block" onClick={onSignIn}><Trans>I already have an account</Trans></button>
        </FirstScreen>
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
            <SetupFlow questions={flowQuestions} active={stage === 'flow'} onLeave={() => setStage('intro')} busy={false} start={start} reopen={reopen}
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
            <Reveal onBack={() => edit(screenOf('injuries'))} onExit={() => setStage('intro')}>
              {preview ? <GuestPlan preview={preview} onEdit={() => edit(0)} onSave={() => setSaving(true)} />
                : agreed ? <Writing />
                  : <Agree onAgreed={() => { savePendingAgreement(PRIVACY.version); setAgreed(true) }} />}
            </Reveal>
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


/** One tick: 18+, and AI may use their training and health data. */
function AgreeTick({ agreed, onChange, onNotice }: { agreed: boolean; onChange: (on: boolean) => void; onNotice: () => void }) {
  return (
    <>
      <label className="consent-check">
        <input type="checkbox" checked={agreed} onChange={(e) => onChange(e.target.checked)} />
        <span>{t`I'm 18 or older, and I agree that AI uses my training and health data to coach me.`}</span>
      </label>
      <p className="muted fine">
        {t`Your data is never sold and never trains AI.`}{' '}
        <button className="link-btn" onClick={onNotice}>{t`Privacy notice`}</button>
      </p>
    </>
  )
}

/** The privacy agreement, before the coach reads their answers to pick their first week.
 *  It's recorded on the account right after sign-in (Consent.tsx). */
function Agree({ onAgreed }: { onAgreed: () => void }) {
  const [ticked, setTicked] = useState(false)
  const [notice, setNotice] = useState(false)
  return (
    <>
      <div className="flow-body" data-testid="guest-agree">
        <h1 className="flow-title">{t`Your first week is next`}</h1>
        <p className="flow-sub">{t`Your coach is an AI. It picks your workouts from the answers you just gave.`}</p>
        <div className="guest-save"><AgreeTick agreed={ticked} onChange={setTicked} onNotice={() => setNotice(true)} /></div>
      </div>
      <div className="flow-foot">
        <button className="btn primary block flow-next" disabled={!ticked} onClick={onAgreed}>{t`Show my first week`}</button>
      </div>
      {notice && <PrivacyNotice onClose={() => setNotice(false)} />}
    </>
  )
}

function Writing() {
  const { line } = useCoachStatus('build')
  return <Building status={line} />
}

/** Signing in to save the programme. The agreement is asked again here when it isn't on
 *  this device any more, or the notice changed since. */
function SaveSheet({ onClose }: { onClose: () => void }) {
  const [agreed, setAgreed] = useState(() => readPendingAgreement() === PRIVACY.version)
  const [ask] = useState(!agreed)
  const [notice, setNotice] = useState(false)
  const tick = (on: boolean) => {
    setAgreed(on)
    if (on) savePendingAgreement(PRIVACY.version)
    else clearPendingAgreement()
  }
  if (notice) return <PrivacyNotice onClose={() => setNotice(false)} />
  return (
    <Sheet title={t`Create an account to keep your week`} onClose={onClose}>
      <div className="guest-save" data-testid="guest-save">
        <p className="muted">{t`Start training right away, and your coach plans the weeks that follow. No credit card needed.`}</p>
        {ask && <AgreeTick agreed={agreed} onChange={tick} onNotice={() => setNotice(true)} />}
        <SignInButtons locked={!agreed} joining />
      </div>
    </Sheet>
  )
}

/** The screen after the questions: the agreement, the wait, then their first week. */
function Reveal({ onBack, onExit, children }: {
  onBack: () => void
  /** Back to the first screen (signing in with an account they already have is there). */
  onExit: () => void
  children: ReactNode
}) {
  useBack({ back: onBack })
  return (
    <div className="flow reveal" data-testid="setup-reveal">
      <div className="flow-top">
        <button className="flow-back" aria-label={t`Back`} onClick={onBack}><Icon name="back" /></button>
        <div className="flow-progress" aria-hidden="true">{SCREENS.map((s) => <i key={s.id} className="on" />)}</div>
        <GuestCorner onExit={onExit} />
      </div>
      {children}
    </div>
  )
}

/** Their first week, before signing in, and one button to save it (signing in). Without a
 *  week from the coach: the days, and what the exercises wait for. */
function GuestPlan({ preview, onEdit, onSave }: {
  preview: SetupPreview; onEdit: () => void; onSave: () => void
}) {
  const { recap, week = [], first_week: picked } = preview
  return (
    <>
      <div className="flow-body" data-testid="guest-plan">
        <p className="flow-coach">
          <span className="flow-coach-ic" aria-hidden="true"><Icon name="coach" size={15} /></span>
          <span>{picked ? picked.idea : t`Here are your days. I'll pick the exercises as soon as you sign in.`}</span>
        </p>
        <h1 className="flow-title">{picked ? t`Your first week` : recap?.plan.replace(/^\w/, (x) => x.toUpperCase())}</h1>
        {week.length > 0 && <FirstWeek week={week} builds={picked?.builds} />}
        {!picked && <p className={week.length ? 'flow-sub reveal-why' : 'flow-sub'}>{recap?.why}</p>}
      </div>
      <div className="flow-foot">
        <button className="btn primary block flow-next" onClick={onSave}>{t`Save my week`}</button>
        <button className="flow-link small center" onClick={onEdit}>{t`Change answers`}</button>
      </div>
    </>
  )
}

/** "Today", or the day with its date: a week started midweek runs into the next one. Seen
 *  again after a few days, only the weekday (the programme starts when they sign in). */
function firstDay(date: string): string {
  return date < isoDay() ? fmtDay(date, { weekday: 'long' }) : date === isoDay() ? relDay(date) : fmtDay(date, { weekday: 'long', day: 'numeric', month: 'long' })
}

const aboutMinutes = (minutes: number | null | undefined) => (minutes ? ` · ${t`~${minutes} min`}` : '')

/** Their first week at a high level: each workout's day, what it builds, and its exercises
 *  with a still of each. `builds` (by workout id) comes with the coach's week;
 *  without it, only the days and what they train. */
function FirstWeek({ week, builds }: { week: Session[]; builds?: Record<string, string> }) {
  const [figures, setFigures] = useState<Record<string, Movement> | null>(null)
  const [open, setOpen] = useState<{ id: string; name: string } | null>(null)
  useEffect(() => {
    let live = true
    // Loaded on demand, like the workout details, so the first screens stay light.
    import('../figure/variants').then((m) => live && setFigures(m.FIGURES)).catch(() => {})
    return () => { live = false }
  }, [])
  return (
    <section className="reveal-week" aria-label={t`Your first week`}>
      <ul>
        {week.map((s) => (
          <li key={s.id} className="reveal-day">
            <span className="reveal-day-body">
              <span className="reveal-week-title">{firstDay(s.date)}{builds ? aboutMinutes(s.estimated_minutes) : ''}</span>
              <span className="srow-title">{builds?.[s.id] ?? focusLabel(s.focus)}</span>
              {builds && (
                <ul className="reveal-exercises">
                  {s.prescriptions.map((p) => {
                    const fig = figures?.[p.exercise_id]
                    return (
                      <li key={p.id}>
                        <button onClick={() => setOpen({ id: p.exercise_id, name: p.display_name })}>
                          <span className="wo-thumb" aria-hidden="true">{fig ? <FigureThumb movement={fig} /> : <Icon name="dumbbell" size={18} />}</span>
                          <span>{p.display_name}</span>
                          <Icon name="chevron" size={14} />
                        </button>
                      </li>
                    )
                  })}
                </ul>
              )}
            </span>
          </li>
        ))}
      </ul>
      {open && <HowToSheet exerciseId={open.id} name={open.name} guest onClose={() => setOpen(null)} />}
    </section>
  )
}
