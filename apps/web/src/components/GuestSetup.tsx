import { useEffect, useMemo, useState } from 'react'
import { t } from '@lingui/core/macro'
import { Trans } from '@lingui/react/macro'
import { getSetupQuestions, previewSetup } from '../api'
import { Figure } from '../figure/Figure'
import { MOVEMENTS } from '../figure/movements'
import { readPendingSetup, savePendingSetup, type PendingSetup } from '../pendingSetup'
import type { OnboardingQuestion, OnboardingRecap } from '../types'
import { SetupReveal } from './Coach'
import { screenOf, SetupFlow, type SetupAnswers } from './SetupFlow'
import { SignInButtons } from './SignIn'
import { Icon } from './ui/Icon'
import { Sheet } from './ui/Sheet'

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
    pending ? { answers: pending.answers, dumbbell_max_kg: pending.dumbbell_max_kg, note: pending.note } : null)
  const [recap, setRecap] = useState<OnboardingRecap | null>(null)
  const [failed, setFailed] = useState(false)
  const [attempt, setAttempt] = useState(0)
  const [start, setStart] = useState(0)
  const [reopen, setReopen] = useState(0)
  const [saving, setSaving] = useState<Pick<PendingSetup, 'then' | 'starter'> | null>(null)

  useEffect(() => {
    setFailed(false)
    getSetupQuestions().then(setQuestions).catch(() => setFailed(true))
  }, [attempt])

  useEffect(() => {
    if (stage !== 'reveal' || !answers || recap) return
    setFailed(false)
    previewSetup(answers.answers, answers.dumbbell_max_kg)
      .then((r) => {
        if (r) setRecap(r)
        else { setStart(0); setReopen((n) => n + 1); setStage('flow') } // something still to answer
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
    savePendingSetup({ ...a, then: 'build' })
    setStage('reveal')
  }
  const save = (then: PendingSetup['then'], starter?: string) => {
    if (!answers) return
    savePendingSetup({ ...answers, then, starter })
    setSaving({ then, starter })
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

  if (stage === 'intro') {
    return (
      <div className="app welcome-app">
        <div className="welcome" data-testid="welcome">
          <div className="welcome-card">
            <div className="welcome-figure"><Figure movement={MOVEMENTS.goblet_squat} bare /></div>
            <h1 className="welcome-title"><Trans>Training that fits <strong>you</strong></Trans></h1>
            <p className="welcome-coach">
              <span className="flow-coach-ic" aria-hidden="true"><Icon name="coach" size={15} /></span>
              <span><Trans>I'm your coach. Tell me a little about you and I'll build training around your week, then adjust it as you go.</Trans></span>
            </p>
            <div className="welcome-actions">
              <button className="btn primary block" disabled={!questions} onClick={() => setStage('flow')}><Trans>Get started</Trans></button>
              <button className="btn ghost block" onClick={onSignIn}><Trans>I already have an account</Trans></button>
            </div>
          </div>
        </div>
      </div>
    )
  }

  return (
    <div className="app setting-up">
      <main className="main coach-main">
        {/* Kept open behind the programme, so "Change answers" finds every answer as left. */}
        <div className="coach setup-mode" hidden={stage !== 'flow'}>
          {questions && (
            <SetupFlow questions={flowQuestions} busy={false} start={start} reopen={reopen} corner={null}
              onClose={stage === 'flow' && answers ? () => setStage('reveal') : () => setStage('intro')}
              onDone={done} />
          )}
        </div>
        {stage === 'reveal' && (
          <div className="coach setup-mode">
            {recap ? (
              <SetupReveal recap={recap} busy={false} building={false} corner={null}
                onBack={() => edit(screenOf('injuries'))} onEdit={() => edit(0)}
                onBuild={() => save('build')} onStarter={(text) => save('talk', text)}
                onTalk={() => save('talk')} />
            ) : <div className="signin-screen" aria-busy="true" aria-label={t`Loading`} />}
          </div>
        )}
      </main>
      {saving && (
        <Sheet title={t`Save your plan`} onClose={() => setSaving(null)}>
          <div className="guest-save" data-testid="guest-save">
            <p className="muted">{saving.then === 'build'
              ? t`Sign in and your coach builds it right away, ready on any device. No credit card needed.`
              : t`Sign in to talk to your coach. Your answers come with you. No credit card needed.`}</p>
            <SignInButtons />
          </div>
        </Sheet>
      )}
    </div>
  )
}
