import { Fragment, useCallback, useEffect, useLayoutEffect, useRef, useState, type ChangeEvent, type ReactNode } from 'react'
import { adaptApply, BudgetReachedError, chat, CoachOfflineError, getChatProgress, MESSAGE_MAX_CHARS, PlanConflictError, undoChange } from '../api'
import { useStore, withStored } from '../store'
import type { AdaptPreview, ChatReason, ChatResponse, Citation, OnboardingInput, OnboardingQuestion, OnboardingRecap, QuickReply, Session } from '../types'
import { addDays, focusLabel, fmtDay, isoDay, nextSession, relDay, scheme } from '../lib/plan'
import { errMsg } from '../lib/sessionOps'
import { webHref } from '../lib/links'
import { Markdown } from './ui/Markdown'
import { Icon } from './ui/Icon'
import { OptionsCard, withOption } from './EventCards'
import { RuleSheet } from './WhySheet'
import { PastRecap } from './PastRecap'
import { Figure } from '../figure/Figure'
import { MOVEMENTS } from '../figure/movements'
import { clearPendingSetup, readPendingSetup } from '../pendingSetup'
import { SCREENS, screenOf, SettingsLink, SetupFlow, type SetupAnswers } from './SetupFlow'
import type { MessageDescriptor } from '@lingui/core'
import { msg, t } from '@lingui/core/macro'
import { i18n, intlLocale } from '../i18n'

export interface Msg {
  /** Server id; absent on a message sent from this tab until the next reload. */
  id?: string
  /** When it was written (ISO); drives the day separators. */
  at?: string
  role: 'user' | 'assistant'
  text: string
  /** The plan change the coach made with this reply (saved already: no Apply step), shown
   *  as a card with Undo. An event card's other ways can be picked instead. */
  planDiff?: AdaptPreview
  /** Curated sources the reply cites ([n] markers in `text`). */
  citations?: Citation[]
  conflict?: boolean
  dismissed?: boolean
  /** The card's change was undone (Undo): the plan is back as it was. */
  undone?: boolean
  /** Suggested replies to this message (contextual chips above the composer). */
  quickReplies?: QuickReply[]
  /** On a planned-event card: the option the athlete picked (default: the recommended). */
  picked?: number
  /** Plan rules the reply explained from: "Why?" chips that open their evidence. */
  reasons?: ChatReason[]
}

/** The plan-built message starts this way (orchestrator._plan_ready), in English or in
 *  the reader's language. */
const PLAN_READY = 'Your plan is ready'
const planReady = (text: string) => text.startsWith(PLAN_READY) || text.startsWith(t`Your plan is ready`)

/** Fallback chips: a generic check-in, used when the last message suggests nothing. */
const QUICK: MessageDescriptor[] = [msg`Feeling good`, msg`Sore`, msg`Tired`, msg`Short on time today`, msg`Swap an exercise`]

/** The chips for the conversation's current state: the last coach message's own
 *  suggestions (card actions dropped once its card is settled), else the static check-in
 *  once a plan exists, else nothing. */
export function quickRepliesFor(last: Msg | undefined, hasPlan: boolean): QuickReply[] {
  // The plan-ready message loaded from the server (after a reload) carries no chips:
  // keep its way to the first workout.
  if (hasPlan && last?.role === 'assistant' && !last.quickReplies?.length && planReady(last.text)) {
    return [{ label: t`See my first workout`, action: 'open_today' }]
  }
  if (last?.role === 'assistant' && last.quickReplies?.length) {
    const cardOpen = !!last.planDiff && last.planDiff.applicable && !last.dismissed && !last.undone && !last.conflict
    // Chips about the change (and card actions from older replies) only while it stands:
    // "Pick another day" after Undo makes no sense.
    const chips = last.quickReplies.filter((q) => (!q.card && q.action !== 'apply' && q.action !== 'dismiss') || cardOpen)
    if (chips.length) return chips
  }
  return hasPlan ? QUICK.map((m) => ({ label: i18n._(m), action: 'send' })) : []
}

/** "Today", "Yesterday", "Monday 23 November" for a message's day separator. */
export function dayLabel(at: string | undefined, today = isoDay()): string {
  const d = at ? isoDay(new Date(at)) : today
  if (d === today) return t`Today`
  if (d === addDays(today, -1)) return t`Yesterday`
  const sameYear = d.slice(0, 4) === today.slice(0, 4)
  return fmtDay(d, { weekday: 'long', day: 'numeric', month: 'long', ...(sameYear ? {} : { year: 'numeric' }) })
}

/** The stored recap message starts its card text here: the card replaces it on screen.
 *  A marker, never shown: it stays English in every language. */
const RECAP_MARK = '**Your plan**'
const SCREEN_IDS = SCREENS.map((x) => x.id)
const WELCOME = msg`Let's set up your training.`
/** The setup's opening line (the server stores the same line with the flow's answers). */
const FORM_INTRO = msg`A few quick questions first.`

const timeOf = (at?: string) => (at ? new Date(at).toLocaleTimeString(intlLocale(), { hour: '2-digit', minute: '2-digit' }) : '')

/** Distance from the bottom (px) still counted as "reading the latest message". */
const NEAR_BOTTOM = 120

export function Coach({ active = true }: { active?: boolean }) {
  const {
    messages, setMessages, messagesLoaded, hasOlder, loadOlder, convo, setConvo, plan, chatStatus, offline,
    coachDraft, setCoachDraft, reloadPlan, reloadStatus, reloadProfile, replacePlan, toast, setTab, openSection, startSync,
    onboarding: ob, setOnboarding: setOb, reloadOnboarding, skipTour,
  } = useStore()
  // Onboarding (no plan yet): the question the coach asks now with its own tap answers, or
  // the recap card (kept in the store, so Today's "Finish setting up" sees the same).
  // Taps are applied by the server with no model, so they work offline-coach.
  const [picked, setPicked] = useState<string[]>([])
  // A typed answer's chip ("Something else"): it stays lit and the box shows its hint.
  const [typing, setTyping] = useState<string | null>(null)
  // "Add them" at the height and weight question: fields replace the chips.
  const [bodyOpen, setBodyOpen] = useState(false)
  // A recap line or "Change answers" reopens the setup flow on that screen.
  const [editing, setEditing] = useState<number | null>(null)
  // "Or tell the coach in your own words": the chat instead of the flow, until they go back.
  const [typingSetup, setTypingSetup] = useState(false)
  // Between the flow's answers and the words sent after them: the flow stays closed.
  const [finishing, setFinishing] = useState(false)
  // From the plan reveal, "Make the coach yours" or a typed word: the chat, with the recap
  // card, so they can tell the coach more before building.
  const [talking, setTalking] = useState(false)
  // Setup answered before signing in (GuestSetup), being sent now that the account exists.
  const [resuming, setResuming] = useState(() => readPendingSetup() !== null)
  const resumed = useRef(false)
  const [input, setInput] = useState('')
  const [busy, setBusy] = useState(false)
  // What the wait is for: a typed message (the coach model works on it), a tap, a build.
  const [waiting, setWaiting] = useState<Waiting>(null)
  const { line: status, draft } = useCoachStatus(waiting)
  const [budgetHit, setBudgetHit] = useState(false)
  const [budgetMsg, setBudgetMsg] = useState('')
  const [ruleOpen, setRuleOpen] = useState<ChatReason | null>(null)
  const threadRef = useRef<HTMLDivElement>(null)
  const taRef = useRef<HTMLTextAreaElement>(null)
  // Conventional chat scrolling: open at the latest message; follow new messages only
  // while the reader is at the bottom (else offer a jump button); keep the position when
  // older messages are prepended on scroll-up.
  const atBottom = useRef(true)
  const [showJump, setShowJump] = useState(false)
  const [loadingOlder, setLoadingOlder] = useState(false)
  const prepend = useRef<{ height: number; top: number } | null>(null)
  const lastKey = useRef('')

  const toBottom = useCallback((smooth = false) => {
    const el = threadRef.current
    if (!el) return
    el.scrollTo({ top: el.scrollHeight, behavior: smooth ? 'smooth' : 'auto' })
    atBottom.current = true
    setShowJump(false)
  }, [])

  // Becoming visible (tab opened, or first load): jump straight to the latest message.
  useLayoutEffect(() => {
    if (active && messagesLoaded) toBottom()
  }, [active, messagesLoaded, toBottom])

  useLayoutEffect(() => {
    const el = threadRef.current
    if (!el || !messagesLoaded) return
    const last = messages[messages.length - 1]
    const key = `${last?.id ?? ''}:${last?.text.length ?? 0}:${messages.length && last?.role}:${busy}`
    if (prepend.current) {
      // Older page landed above: keep the message the reader was looking at in place.
      el.scrollTop = prepend.current.top + (el.scrollHeight - prepend.current.height)
      prepend.current = null
      lastKey.current = key
      return
    }
    if (key === lastKey.current) return
    const appended = lastKey.current !== ''
    lastKey.current = key
    if (!appended) return
    if (atBottom.current || last?.role === 'user') toBottom(true)
    else if (!busy) setShowJump(true)
  }, [messages, busy, messagesLoaded, toBottom])

  // The reply being written grows: keep it in view for a reader at the bottom.
  useEffect(() => {
    if (draft && atBottom.current) toBottom()
  }, [draft, toBottom])

  async function onScroll() {
    const el = threadRef.current
    if (!el) return
    atBottom.current = el.scrollHeight - el.scrollTop - el.clientHeight < NEAR_BOTTOM
    if (atBottom.current) setShowJump(false)
    if (el.scrollTop < 300 && hasOlder && !loadingOlder) {
      setLoadingOlder(true)
      prepend.current = { height: el.scrollHeight, top: el.scrollTop }
      const n = await loadOlder()
      if (n === 0) prepend.current = null
      setLoadingOlder(false)
    }
  }

  // Phones send with the button (Enter makes a new line); keyboards send on Enter.
  const coarse = typeof window !== 'undefined' && window.matchMedia?.('(pointer: coarse)').matches

  const reason = offline
    ? 'offline'
    : budgetHit || chatStatus?.reason === 'budget_reached' || chatStatus?.reason === 'not_included'
      ? 'budget'
      : chatStatus && !chatStatus.available
        ? 'nokey'
        : null
  const onboarding = !plan && !!ob && !!(ob.question || ob.recap)
  // Taps need no model: during onboarding only being offline (no network) stops them.
  const tapsPaused = onboarding ? reason === 'offline' : reason !== null
  const paused = onboarding ? reason === 'offline' : reason !== null

  // Where onboarding stands: on open, and each time the Coach tab comes back (an answer
  // may have been picked in Profile, e.g. "Let me pick" equipment).
  useEffect(() => {
    if (plan || !active || !messagesLoaded || offline) return
    void reloadOnboarding()
  }, [plan, active, messagesLoaded, offline, reloadOnboarding])

  const question = !plan ? ob?.question ?? null : null
  const recap = !plan ? ob?.recap ?? null : null
  // Every question on one card, until the recap; a question about connected history (one
  // confirm) is still asked on its own.
  const formQs = !plan ? ob?.form ?? [] : []
  const historyStep = !!question && /^(history|conflict_)/.test(question.step)
  const showForm = onboarding && !recap && formQs.length > 0 && !!question && !historyStep
  // The setup flow takes the whole tab: first time through, or reopened from the recap.
  const showFlow = !busy && !finishing && formQs.length > 0 && onboarding && ((showForm && !typingSetup) || (editing !== null && !!recap))
  // Multi-pick toggles start from the question's suggested spread.
  useEffect(() => {
    setPicked(question?.multi ? question.preselected : [])
    setTyping(null)
    setBodyOpen(false)
  }, [question?.step, question?.multi, question?.preselected?.join(',')])

  // Draft handed over from Today's "Ask your coach": prefill, send when the coach is up.
  useEffect(() => {
    if (!coachDraft || !messagesLoaded) return
    const d = coachDraft
    setCoachDraft(null)
    if (paused) setInput(d)
    else void send(d)
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [coachDraft, messagesLoaded])

  async function send(override?: string) {
    const text = (override ?? input).trim()
    if (!text || busy || paused) return
    setInput('')
    if (taRef.current) taRef.current.style.height = ''
    setBusy(true)
    setWaiting('message')
    setMessages((m) => [...m, { role: 'user', text, at: new Date().toISOString() }])
    try {
      const res = await chat(text, convo)
      landed(res)
      void reloadStatus()
    } catch (e) {
      if (e instanceof CoachOfflineError && onboarding) {
        // Typed text needs the coach; the taps don't. Say so in the thread, keep going.
        setMessages((m) => [...m, { role: 'assistant', at: new Date().toISOString(), text: e.message }])
        void reloadStatus()
        return
      }
      if (e instanceof BudgetReachedError) { setBudgetHit(true); setBudgetMsg(e.detail.message ?? '') }
      else if (e instanceof CoachOfflineError) void reloadStatus()
      else toast(errMsg(e), 'error')
      // Put the unsent text back so nothing is lost.
      setMessages((m) => (m.length && m[m.length - 1].role === 'user' && m[m.length - 1].text === text ? m.slice(0, -1) : m))
      setInput(text)
    } finally {
      setBusy(false)
      setWaiting(null)
    }
  }

  /** Show a coach reply, and follow where onboarding stands after it. */
  function landed(res: ChatResponse) {
    setConvo(res.conversation_id)
    const reply: Msg = {
      role: 'assistant',
      at: new Date().toISOString(),
      text: res.reply,
      planDiff: res.plan_diff ?? undefined,
      citations: res.citations?.length ? res.citations : undefined,
      quickReplies: res.quick_replies?.length ? res.quick_replies : undefined,
      reasons: res.reasons?.length ? res.reasons : undefined,
    }
    setMessages((m) => withStored(m, reply, res.messages))
    // The coach's change is in the plan already: Today and Plan show it now.
    if (res.plan_diff?.applied) void reloadPlan()
    if (res.created_plan) {
      setOb(null)
      void reloadPlan()
    } else if (res.question || res.recap) {
      setOb({ ...(ob ?? {}), question: res.question ?? null, recap: res.recap ?? null, has_plan: false })
      void reloadOnboarding() // the answered count, for Today
    }
    void reloadProfile()
  }

  /** A tap on an onboarding answer, a recap item or Build: no model, works with no key. */
  async function tap(input: OnboardingInput, label: string) {
    if (busy || tapsPaused) return
    setBusy(true)
    setWaiting(input.kind === 'build' ? 'build' : 'tap')
    const at = new Date().toISOString()
    // The opening question was only drawn (the server stores it with this first answer).
    const intro = input.kind === 'form' ? i18n._(FORM_INTRO) : question?.text
    const opening: Msg[] = messages.length || !question ? [] : [{ role: 'assistant', text: `${i18n._(WELCOME)} ${intro}`, at }]
    setMessages((m) => [...m, ...opening, { role: 'user', text: label, at }])
    try {
      const res = await chat(label, convo, input)
      landed(res)
      // "Build my plan" lands on Today: the first workout, ready to start (today when today
      // is one of their days). No tour: each tab says what it's for the first time it opens.
      if (input.kind === 'build' && res.created_plan) { skipTour(); setTab('today'); window.scrollTo({ top: 0 }) }
    } catch (e) {
      setMessages((m) => (m.length && m[m.length - 1].role === 'user' && m[m.length - 1].text === label ? m.slice(0, -1) : m))
      toast(offline ? t`You're offline. Try again when connected.` : errMsg(e), 'error')
    } finally {
      setBusy(false)
      setWaiting(null)
    }
  }

  function tapChoice(q: OnboardingQuestion, value: string) {
    const c = q.choices.find((x) => x.value === value)
    if (!c) return
    if (c.keyboard) {
      setTyping(c.value)
      taRef.current?.focus()
      return
    }
    if (c.opens === 'body') {
      setBodyOpen(true)
      // The fields are taller than the chips: keep the question in view above them.
      requestAnimationFrame(() => toBottom())
      return
    }
    if (c.opens === 'equipment') {
      // Pick each kind on the profile's Equipment screen; the coach carries on from there.
      // It opens with each kind showing (EquipmentCard reads the hash).
      openSection('equipment')
      window.history.replaceState(window.history.state, '', '/profile/equipment#equipment')
      return
    }
    void tap({ kind: 'answer', step: q.step, values: [value] }, c.label)
  }

  /** The setup flow's Finish: its answers in one go (no model), then anything they typed
   *  as a message the coach reads. */
  async function finishForm(a: SetupAnswers) {
    setEditing(null)
    setFinishing(true)
    try {
      await tap({ kind: 'form', answers: a.answers, dumbbell_max_kg: a.dumbbell_max_kg }, t`Here are my answers`)
      // Their own words (what hurts, a goal of their own): the chat, to see the coach's answer.
      if (a.note) { setTalking(true); await send(a.note) }
    } finally {
      setFinishing(false)
    }
  }

  function donePicking(q: OnboardingQuestion) {
    if (!picked.length) return
    const order = q.choices.map((c) => c.value)
    const values = [...picked].sort((a, b) => order.indexOf(a) - order.indexOf(b))
    const labels = values.map((v) => q.choices.find((c) => c.value === v)?.label ?? v)
    void tap({ kind: 'answer', step: q.step, values }, labels.join(', '))
  }

  // Setup answered before signing in: its answers go in as the setup flow's would, then
  // the programme is built and Today opens on it, as Build does. Their own words, or a
  // "Make the coach yours" tap, open the chat instead (the coach's answer is to be seen).
  // An account that already has a plan or answers keeps them: the device's copy is dropped.
  useEffect(() => {
    if (!resuming || resumed.current || !messagesLoaded || offline || (!plan && !ob)) return
    resumed.current = true
    const p = readPendingSetup()
    if (!p || plan || (ob?.answered ?? 0) > 0 || !(ob?.form ?? []).length) {
      clearPendingSetup()
      setResuming(false)
      return
    }
    void (async () => {
      setWaiting('build')
      const at = new Date().toISOString()
      const label = t`Here are my answers`
      try {
        const res = await chat(label, convo, { kind: 'form', answers: p.answers, dumbbell_max_kg: p.dumbbell_max_kg })
        clearPendingSetup()
        setMessages((m) => [...m, { role: 'assistant', text: `${i18n._(WELCOME)} ${i18n._(FORM_INTRO)}`, at }, { role: 'user', text: label, at }])
        landed(res)
        // Answers in: the first-open welcome is behind them (the server says so too).
        setOb((cur) => (cur ? { ...cur, welcome: false } : cur))
        // A server that builds the plan with the answers: straight to it.
        if (res.created_plan && !p.note && p.then === 'build') { skipTour(); setTab('today'); window.scrollTo({ top: 0 }); return }
        if (p.note || p.then === 'talk' || !res.recap) {
          setTalking(true)
          setResuming(false)
          setWaiting(null)
          if (p.note) await send(p.note)
          else if (p.starter) {
            setInput(p.starter)
            requestAnimationFrame(() => {
              const ta = taRef.current
              if (ta) { ta.focus(); ta.setSelectionRange(p.starter!.length, p.starter!.length) }
            })
          }
          return
        }
        const build = res.recap.build_label
        setMessages((m) => [...m, { role: 'user', text: build, at: new Date().toISOString() }])
        const b = await chat(build, res.conversation_id, { kind: 'build' })
        landed(b)
        if (b.created_plan) { skipTour(); setTab('today'); window.scrollTo({ top: 0 }) }
      } catch (e) {
        // The answers are kept (sent or not): the programme screen shows with Build.
        toast(offline ? t`You're offline. Try again when connected.` : errMsg(e), 'error')
        void reloadOnboarding()
      } finally {
        setResuming(false)
        setWaiting(null)
      }
    })()
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [resuming, messagesLoaded, offline, plan, ob])

  /** Undo the change a card shows: the plan goes back to how it was before it. */
  async function undo(i: number) {
    const msg = messages[i]
    if (!msg?.planDiff || busy) return
    setBusy(true)
    try {
      replacePlan(await undoChange(msg.planDiff.plan_id, msg.planDiff.expected_version))
      setMessages((m) => m.map((x, k) => (k === i ? { ...x, undone: true } : x)))
    } catch (e) {
      toast(errMsg(e), 'error')
      void reloadPlan()
    } finally {
      setBusy(false)
    }
  }

  /** An event card: another way to fit the week instead of the one the coach saved (or
   *  the first one, on a card from before changes were saved straight away). */
  async function pickOption(i: number, j: number) {
    const msg = messages[i]
    if (!msg?.planDiff || busy) return
    const best = Math.max(0, (msg.planDiff.options ?? []).findIndex((o) => o.recommended))
    const current = msg.undone || !msg.planDiff.applied ? null : (msg.picked ?? best)
    if (j === current) return
    setBusy(true)
    try {
      const base = current === null ? null : await undoChange(msg.planDiff.plan_id, msg.planDiff.expected_version)
      const diff = withOption(msg.planDiff, j)
      const p = diff.ops.length ? await adaptApply(diff.plan_id, diff, base?.version ?? plan?.version ?? null) : base
      if (p) replacePlan(p)
      setMessages((m) => m.map((x, k) => (k === i ? { ...x, picked: j, undone: false, conflict: false, planDiff: x.planDiff && { ...x.planDiff, applied: true, expected_version: p?.version ?? x.planDiff.expected_version } } : x)))
    } catch (e) {
      if (e instanceof PlanConflictError) {
        setMessages((m) => m.map((x, k) => (k === i ? { ...x, conflict: true } : x)))
      } else toast(errMsg(e), 'error')
      void reloadPlan()
    } finally {
      setBusy(false)
    }
  }

  const next = plan ? nextSession(plan) : null
  const greeting = plan
    ? next
      ? t`Next up: **${focusLabel(next.focus)}**, ${relDay(next.date).toLowerCase()}. How are you feeling?`
      : t`How are you feeling?`
    : showForm
      ? `${i18n._(WELCOME)} ${i18n._(FORM_INTRO)}`
      : question
        ? `${i18n._(WELCOME)} ${question.text}`
        : i18n._(WELCOME)
  const base: Msg[] = messages.length ? messages : messagesLoaded && (plan || ob || offline) ? [{ role: 'assistant', text: greeting }] : []
  // The question asked now, when the thread doesn't end with it (answered in Profile, or
  // after an offline note): shown, not stored.
  const lastMsg = base[base.length - 1]
  const askNow = !showForm && !!question && !!lastMsg && !(lastMsg.role === 'assistant' && lastMsg.text.trimEnd().endsWith(question.text))
  const shown: Msg[] = askNow && question ? [...base, { role: 'assistant', text: question.text }] : base
  // The recap card goes under the last coach message that carries it.
  const recapAt = recap
    ? shown.length - 1 - [...shown].reverse().findIndex((m) => m.role === 'assistant' && m.text.includes(RECAP_MARK))
    : -1

  const chips = onboarding ? [] : quickRepliesFor(messages[messages.length - 1], !!plan)
  // With the coach paused (offline coach, budget), chips that don't need it still work:
  // "See my first workout", Sync.
  const shownChips = paused ? chips.filter((q) => q.action === 'open_today' || q.action === 'sync') : chips
  function tapChip(q: QuickReply) {
    if (q.action === 'apply' || q.action === 'dismiss') return // older replies: changes are saved now
    if (q.action === 'sync') void startSync('sync', plan?.id)
    else if (q.action === 'open_today') { setTab('today'); window.scrollTo({ top: 0 }) }
    else void send(q.label)
  }

  const b = chatStatus?.budget
  const statusText =
    reason === 'offline'
      ? t`Offline. Coach unavailable.`
      : reason === 'budget'
        ? (budgetMsg || chatStatus?.allowance?.message ||
           // The server's own cap (LLM_MONTHLY_BUDGET_USD): only admins get the dollars.
           (b ? t`Monthly coach budget reached ($${b.spent_usd.toFixed(2)} / $${b.monthly_budget_usd.toFixed(0)}).` : t`Monthly coach budget reached.`))
        : reason === 'nokey'
          ? onboarding
            ? t`The coach is offline right now. Tap an answer instead.`
            : t`The coach is offline right now. You can still log workouts.`
          : null

  if (resuming) {
    return (
      <div className="coach setup-mode">
        <div className="welcome" data-testid="setup-saving" aria-busy="true">
          <div className="welcome-card">
            <div className="welcome-figure"><Figure movement={MOVEMENTS.goblet_squat} bare /></div>
            <p className="welcome-coach">
              <span className="flow-coach-ic" aria-hidden="true"><Icon name="coach" size={15} /></span>
              <span>{status ?? t`Building your plan`}…</span>
            </p>
          </div>
        </div>
      </div>
    )
  }

  if (showFlow) {
    return (
      <div className="coach setup-mode">
        {statusText && reason === 'offline' && <div className="coach-status" data-testid="coach-offline">{statusText}</div>}
        <SetupFlow key={`${editing ?? 'new'}:${formQs.map((q) => `${q.step}:${q.preselected.join('+')}`).join('|')}`}
          questions={formQs} busy={busy || tapsPaused} start={editing ?? 0}
          onDone={(a) => void finishForm(a)} onClose={editing !== null ? () => setEditing(null) : undefined}
          onType={editing === null ? () => { setTypingSetup(true); requestAnimationFrame(() => taRef.current?.focus()) } : undefined} />
      </div>
    )
  }

  const starter = (text: string) => {
    setTalking(true)
    setInput(text)
    requestAnimationFrame(() => {
      const ta = taRef.current
      if (ta) { ta.focus(); ta.setSelectionRange(text.length, text.length) }
    })
  }

  // Everything answered: the plan, full screen, before it is built (no chat list of the
  // answers they just tapped). Talking to the coach first opens the chat with the card.
  if (recap && onboarding && editing === null && !talking && !typingSetup && !finishing) {
    return (
      <div className="coach setup-mode">
        {statusText && reason === 'offline' && <div className="coach-status" data-testid="coach-offline">{statusText}</div>}
        <SetupReveal recap={recap} busy={busy || tapsPaused} building={waiting === 'build'}
          onBack={() => setEditing(screenOf('injuries'))} onEdit={() => setEditing(0)}
          onBuild={() => void tap({ kind: 'build' }, recap.build_label)}
          onStarter={starter} onTalk={() => { setTalking(true); requestAnimationFrame(() => taRef.current?.focus()) }} />
      </div>
    )
  }

  return (
    <div className="coach">
      <header className="coach-head">
        <h1>{t`Coach`}</h1>
        <span className={`status-dot ${paused ? 'off' : 'on'}`} title={paused ? t`Unavailable` : t`Online`} />
      </header>
      <div className="thread-wrap">
      <div className="thread" role="log" ref={threadRef} onScroll={() => void onScroll()}>
        {loadingOlder && <div className="thread-more" aria-label={t`Loading earlier messages`}><span className="spinner" /></div>}
        {shown.map((m, i) => (
          <Fragment key={m.id ?? `local-${i}`}>
          {(i === 0 || dayLabel(m.at) !== dayLabel(shown[i - 1].at)) && (
            <div className="day-sep"><span>{dayLabel(m.at)}</span></div>
          )}
          <div className={`msg ${m.role}`} title={timeOf(m.at)}>
            {m.role === 'assistant'
              ? m.text.includes(RECAP_MARK)
                ? <>
                    {m.text.split(RECAP_MARK)[0].trim() && <Markdown text={m.text.split(RECAP_MARK)[0].trim()} />}
                    {!(i === recapAt && recap) && <PastRecap text={m.text.split(RECAP_MARK)[1] ?? ''} />}
                  </>
                : <Markdown text={m.text} />
              : <p>{m.text}</p>}
            {i === recapAt && recap && (
              <RecapCard
                recap={recap}
                busy={busy || tapsPaused}
                onItem={(step) => setEditing(screenOf(step))}
                onEdit={() => setEditing(0)}
                onBuild={() => void tap({ kind: 'build' }, recap.build_label)}
                onStarter={starter}
              />
            )}
            {m.citations && (
              <ol className="citations" aria-label={t`Sources`}>
                {m.citations.map((c) => {
                  const by = c.source_author ? `${c.source_author}${c.source_year ? ` (${c.source_year})` : ''}` : null
                  const href = webHref(c.url, c.doi)
                  return (
                    <li key={c.n} value={c.n}>
                      <span className="citation-title">{c.title}</span>
                      {by && <> · {href ? <a href={href} target="_blank" rel="noreferrer">{by}</a> : by}</>}
                    </li>
                  )
                })}
              </ol>
            )}
            {m.reasons && (
              <div className="why-chips" aria-label={t`Why`}>
                <span className="why-chips-label">{t`Why?`}</span>
                {m.reasons.map((r) => (
                  <button key={r.rule} className="why-chip" onClick={() => setRuleOpen(r)}>{r.title}</button>
                ))}
              </div>
            )}
            {m.planDiff && !m.dismissed && (m.planDiff.options?.length ?? 0) > 0 && (
              <OptionsCard
                preview={m.planDiff}
                picked={m.undone || !m.planDiff.applied ? null : m.picked ?? Math.max(0, (m.planDiff.options ?? []).findIndex((o) => o.recommended))}
                onPick={(j) => void pickOption(i, j)}
                busy={busy}
                conflict={m.conflict}
                onUndo={m.planDiff.applied && !m.undone && plan?.version === m.planDiff.expected_version ? () => void undo(i) : undefined}
              />
            )}
            {/* A change that can't be applied is never shown: the reply says why and what
                else works (the plan checks' own words are for the coach, not the athlete). */}
            {m.planDiff && !m.dismissed && !(m.planDiff.options?.length) && m.planDiff.ops.length > 0 && m.planDiff.applicable && (
              <div className={`diff${m.undone ? ' undone' : ''}`} data-testid="plan-diff-card">
                <div className="diff-head">
                  <Icon name={m.undone ? 'bolt' : 'check'} size={16} /> {m.undone ? t`Undone` : t`Plan updated`}
                  {!m.undone && plan?.version === m.planDiff.expected_version && (
                    <button className="btn ghost small diff-undo" disabled={busy} onClick={() => void undo(i)}>{t`Undo`}</button>
                  )}
                </div>
                {/* The reply above says what changed and why (a saved change, or one with a
                    summary): the card says what, where and the time, so the reason isn't
                    read twice. */}
                {m.planDiff.rationale && !m.planDiff.summary?.length && !m.planDiff.applied && <p className="diff-why">{m.planDiff.rationale}</p>}
                {m.planDiff.summary?.length ? (
                  <ChangeSummary preview={m.planDiff} />
                ) : (
                  <ul className="ops">
                    {m.planDiff.ops.map((op, j) => <DiffOpRow key={j} op={op} />)}
                  </ul>
                )}
                {!m.planDiff.summary?.length && (m.planDiff.over_time ?? []).map((o) => (
                  <p key={o.session_id} className="diff-time" data-testid="over-time">
                    <Icon name="clock" size={14} /> {t`${o.day.split(' ')[0]}: about ${o.minutes} min, over your usual ${o.window_minutes}`}
                  </p>
                ))}
              </div>
            )}
          </div>
          </Fragment>
        ))}
        {busy && draft && (
          <div className="msg assistant drafting" aria-busy="true" data-testid="coach-draft">
            <Markdown text={draft} />
          </div>
        )}
        {busy && !draft && (
          <div className="msg assistant typing" aria-label={t`Coach is typing`} data-testid="coach-typing">
            <span className="dots" aria-hidden="true"><span /><span /><span /></span>
            {status && <span className="typing-status" role="status" key={status}>{status}…</span>}
          </div>
        )}
      </div>
      {showJump && (
        <button className="jump-latest" onClick={() => toBottom(true)} aria-label={t`Jump to latest message`}>
          <Icon name="down" size={18} />
        </button>
      )}
      </div>
      <div className="composer-wrap">
        {statusText && <div className="coach-status" data-testid="coach-offline">{statusText}</div>}
        {question && !showForm && !tapsPaused && !busy && bodyOpen && question.step === 'body' && (
          <BodyFields
            label={question.text}
            onSave={(text) => void tap({ kind: 'answer', step: 'body', values: [text] }, text)}
            onBack={() => setBodyOpen(false)}
          />
        )}
        {question && !showForm && !tapsPaused && !busy && !input && !(bodyOpen && question.step === 'body') && (
          <OnboardingChips
            q={question}
            picked={picked}
            typing={typing}
            onToggle={(v) => setPicked((p) => (p.includes(v) ? p.filter((x) => x !== v) : [...p, v]))}
            onTap={(v) => tapChoice(question, v)}
            onDone={() => donePicking(question)}
          />
        )}
        {showForm && typingSetup && !busy && !input && (
          <div className="quick" data-testid="quick-replies">
            <button className="chip wide" onClick={() => setTypingSetup(false)}>{t`Answer with taps instead`}</button>
          </div>
        )}
        {!busy && !input && shownChips.length > 0 && (
          <div className="quick" data-testid="quick-replies">
            {shownChips.map((q) => (
              <button key={`${q.action}:${q.label}`} className="chip wide" onClick={() => tapChip(q)}>
                {q.label}
              </button>
            ))}
          </div>
        )}
        <div className="composer">
          <textarea
            ref={taRef}
            value={input}
            rows={1}
            maxLength={MESSAGE_MAX_CHARS}
            disabled={paused}
            placeholder={paused ? t`Coach offline`
              : recap ? t`Add something or ask a question`
              : showForm ? t`Your goal, your week, your equipment…`
              : onboarding ? (question?.choices.find((c) => c.value === typing)?.prompt ?? t`Or type your answer`)
                : t`Message`}
            aria-label={t`Message`}
            onChange={(e) => {
              setInput(e.target.value)
              e.target.style.height = ''
              e.target.style.height = `${Math.min(e.target.scrollHeight, 140)}px`
            }}
            onKeyDown={(e) => {
              if (e.key === 'Enter' && !e.shiftKey && !coarse && !e.nativeEvent.isComposing) {
                e.preventDefault()
                void send()
              }
            }}
          />
          <button className="icon-btn accent" onClick={() => void send()} disabled={busy || !input.trim() || paused} aria-label={t`Send`}>
            <Icon name="send" />
          </button>
        </div>
      </div>
      {ruleOpen && <RuleSheet ruleId={ruleOpen.rule} title={ruleOpen.title} onClose={() => setRuleOpen(null)} />}
    </div>
  )
}

/** The question's own tap answers. One pick sends at once; a multi pick (training days)
 *  toggles, then Done. A choice outside the toggles ("Any days") sends at once. */
function OnboardingChips({ q, picked, typing, onToggle, onTap, onDone }: {
  q: OnboardingQuestion; picked: string[]; typing: string | null
  onToggle: (v: string) => void; onTap: (v: string) => void; onDone: () => void
}) {
  if (!q.multi) {
    return (
      <div className="quick ob-chips" data-testid="onboarding-chips" aria-label={q.text}>
        {q.choices.map((c) => (
          <button key={c.value} className={`chip wide${typing === c.value ? ' on' : ''}`}
            data-keyboard={c.keyboard || undefined} data-opens={c.opens || undefined}
            aria-pressed={c.keyboard ? typing === c.value : undefined}
            onClick={() => onTap(c.value)}>{c.label}</button>
        ))}
      </div>
    )
  }
  const toggles = q.choices.filter((c) => c.value !== 'any')
  const extra = q.choices.filter((c) => c.value === 'any')
  return (
    <div className="ob-multi" data-testid="onboarding-chips" aria-label={q.text}>
      {/* Weekdays sit on one row; longer toggles ("What should I change?") wrap. */}
      <div className={q.step === 'training_days' ? 'ob-days' : 'ob-days wrap'} role="group">
        {toggles.map((c) => (
          <button
            key={c.value}
            className={`chip${q.step === 'training_days' ? '' : ' wide'} ${picked.includes(c.value) ? 'on' : ''}`}
            aria-pressed={picked.includes(c.value)}
            onClick={() => onToggle(c.value)}
          >
            {c.label}
          </button>
        ))}
      </div>
      <div className="row-end">
        {extra.map((c) => (
          <button key={c.value} className="btn ghost small" onClick={() => onTap(c.value)}>{c.label}</button>
        ))}
        <button className="btn primary small" disabled={!picked.length} onClick={onDone}>{q.done_label}</button>
      </div>
    </div>
  )
}

const HEIGHT_CM = [120, 230]
const WEIGHT_KG = [30, 300]
const LB_PER_KG = 2.20462

/** Height and weight, typed into fields with their units ("Add them"). Either one is
 *  enough; sent as the step's answer ("170 cm, 80 kg" / "5 ft 10 in, 180 lb"), which
 *  the server reads in code like any tap. US English starts in feet and pounds. */
function BodyFields({ label, onSave, onBack }: {
  label: string; onSave: (text: string) => void; onBack: () => void
}) {
  const [imperial, setImperial] = useState(() => typeof navigator !== 'undefined' && /^en-(US|LR|MM)$/i.test(navigator.language))
  const [cm, setCm] = useState('')
  const [kg, setKg] = useState('')
  const [ft, setFt] = useState('')
  const [inch, setInch] = useState('')
  const [lb, setLb] = useState('')
  const num = (v: string) => (v.trim() ? Number(v.replace(',', '.')) : null)
  const r1 = (n: number) => Math.round(n * 10) / 10

  const heightCm = imperial
    ? (num(ft) !== null ? ((num(ft) ?? 0) * 12 + (num(inch) ?? 0)) * 2.54 : null)
    : num(cm)
  const weightKg = imperial ? (num(lb) !== null ? (num(lb) ?? 0) / LB_PER_KG : null) : num(kg)
  const heightBad = heightCm !== null && !(heightCm >= HEIGHT_CM[0] && heightCm <= HEIGHT_CM[1])
  const weightBad = weightKg !== null && !(weightKg >= WEIGHT_KG[0] && weightKg <= WEIGHT_KG[1])
  const ready = (heightCm !== null || weightKg !== null) && !heightBad && !weightBad

  function save() {
    if (!ready) return
    const parts = imperial
      ? [heightCm !== null ? `${Math.trunc(num(ft) ?? 0)} ft ${Math.round(num(inch) ?? 0)} in` : '',
         weightKg !== null ? `${r1(num(lb) ?? 0)} lb` : '']
      : [heightCm !== null ? `${r1(heightCm)} cm` : '', weightKg !== null ? `${r1(weightKg)} kg` : '']
    onSave(parts.filter(Boolean).join(', '))
  }
  const digits = (set: (v: string) => void) => (e: ChangeEvent<HTMLInputElement>) =>
    set(e.target.value.replace(/[^\d.,]/g, ''))

  return (
    <form className="ob-body" data-testid="body-fields" aria-label={label}
      onSubmit={(e) => { e.preventDefault(); save() }}>
      <div className="seg small" role="group" aria-label={t`Units`}>
        <button type="button" className={imperial ? '' : 'on'} aria-pressed={!imperial} onClick={() => setImperial(false)}>cm, kg</button>
        <button type="button" className={imperial ? 'on' : ''} aria-pressed={imperial} onClick={() => setImperial(true)}>ft, lb</button>
      </div>
      <div className="ob-body-row">
        <span className="ob-body-label">{t`Height`}</span>
        {imperial ? (
          <>
            <label className="unit-input"><input inputMode="numeric" aria-label={t`Height, feet`} value={ft} onChange={digits(setFt)} autoFocus /><span>ft</span></label>
            <label className="unit-input"><input inputMode="numeric" aria-label={t`Height, inches`} value={inch} onChange={digits(setInch)} /><span>in</span></label>
          </>
        ) : (
          <label className="unit-input"><input inputMode="decimal" aria-label={t`Height in cm`} value={cm} onChange={digits(setCm)} autoFocus /><span>cm</span></label>
        )}
      </div>
      <div className="ob-body-row">
        <span className="ob-body-label">{t`Weight`}</span>
        {imperial ? (
          <label className="unit-input"><input inputMode="decimal" aria-label={t`Weight in lb`} value={lb} onChange={digits(setLb)} /><span>lb</span></label>
        ) : (
          <label className="unit-input"><input inputMode="decimal" aria-label={t`Weight in kg`} value={kg} onChange={digits(setKg)} /><span>kg</span></label>
        )}
      </div>
      {(heightBad || weightBad) && (
        <p className="error-text" role="alert">
          {[heightBad ? t`That height looks off.` : '', weightBad ? t`That weight looks off.` : ''].filter(Boolean).join(' ')}
        </p>
      )}
      <div className="row-end">
        <button type="button" className="btn ghost small" onClick={onBack}>{t`Back`}</button>
        <button type="submit" className="btn primary small" disabled={!ready}>{t`Save`}</button>
      </div>
    </form>
  )
}

/** Every answer on one card: each line reopens its question; one button builds the plan. */
/** What the athlete can tell the coach beyond the setup answers: each one starts a
 *  sentence in the message box for them to finish (shaping the coach
 *  is what sets the app apart, so it can't hide in a line above the summary). */
const STARTERS: { icon: string; label: MessageDescriptor }[] = [
  { icon: 'run', label: msg`Other sports I do` },
  { icon: 'heart', label: msg`Exercises I like` },
  { icon: 'close', label: msg`Exercises I avoid` },
  { icon: 'coach', label: msg`How I like to be coached` },
]

function RecapCard({ recap, busy, onItem, onEdit, onBuild, onStarter }: {
  recap: OnboardingRecap; busy: boolean; onItem: (step: string, label: string) => void; onEdit: () => void; onBuild: () => void
  onStarter: (text: string) => void
}) {
  return (
    <div className="diff recap" data-testid="recap-card">
      <div className="diff-head"><Icon name="check" size={16} /> {recap.title}</div>
      <ul className="recap-items">
        {recap.items.map((it) => (
          <li key={it.step}>
            <button className="recap-item" disabled={busy} onClick={() => onItem(it.step, it.label)} aria-label={t`Change ${it.label}`}>
              <span className="recap-label">{it.label}</span>
              <span className="recap-value">{it.value}</span>
              <Icon name="chevron" size={14} />
            </button>
          </li>
        ))}
      </ul>
      <p className="recap-plan">{recap.plan}</p>
      <p className="diff-why"><em>{t`Why:`}</em> {recap.why}</p>
      <section className="yours" data-testid="make-it-yours" aria-labelledby="yours-title">
        <h2 id="yours-title" className="yours-title">{t`Make the coach yours`}</h2>
        <p className="yours-sub">{t`Anything you tell the coach shapes your plan, now and every week after.`}</p>
        <div className="yours-starters">
          {STARTERS.map((st) => {
            const label = i18n._(st.label)
            // French puts a space before the colon.
            const text = `${label}${i18n.locale.startsWith('fr') ? ' : ' : ': '}`
            return (
              <button key={st.icon} className="yours-starter" disabled={busy} onClick={() => onStarter(text)}>
                <Icon name={st.icon} size={16} /> {label}
              </button>
            )
          })}
        </div>
      </section>
      <button className="btn primary block" disabled={busy} onClick={onBuild}>{recap.build_label}</button>
      <button className="btn ghost block recap-edit" disabled={busy} onClick={onEdit}>{t`Change answers`}</button>
    </div>
  )
}

/** The plan, full screen, once setup is answered: what it is and why, a way to tell the
 *  coach more (it shapes this plan and every one after), and Build. The answers themselves
 *  aren't listed again: they were just tapped, and Profile keeps them. */
export function SetupReveal({ recap, busy, building, onBack, onEdit, onBuild, onStarter, onTalk, corner = <SettingsLink /> }: {
  recap: OnboardingRecap; busy: boolean; building: boolean; onBack: () => void; onEdit: () => void
  onBuild: () => void; onStarter: (text: string) => void; onTalk: () => void
  /** Top right: Settings once signed in; nothing before. */
  corner?: ReactNode
}) {
  const plan = recap.plan.replace(/^\w/, (x) => x.toUpperCase())
  return (
    <div className="flow reveal" data-testid="setup-reveal">
      <div className="flow-top">
        <button className="flow-back" aria-label={t`Back`} disabled={busy} onClick={onBack}><Icon name="back" /></button>
        <div className="flow-progress" aria-hidden="true">{SCREEN_IDS.map((id) => <i key={id} className="on" />)}</div>
        {corner ?? <span className="flow-back placeholder" />}
      </div>
      <div className="flow-body">
        <p className="flow-coach">
          <span className="flow-coach-ic" aria-hidden="true"><Icon name="coach" size={15} /></span>
          <span>{t`Here's what I'd build for you.`}</span>
        </p>
        <p className="flow-eyebrow">{recap.title}</p>
        <h1 className="flow-title">{plan}</h1>
        <p className="flow-sub">{recap.why}</p>
        <section className="yours" data-testid="make-it-yours" aria-labelledby="yours-title">
          <h2 id="yours-title" className="yours-title">{t`Make the coach yours`}</h2>
          <p className="yours-sub">{t`Anything you tell the coach shapes your plan, now and every week after.`}</p>
          <div className="yours-starters">
            {STARTERS.map((st) => {
              const label = i18n._(st.label)
              // French puts a space before the colon.
              const text = `${label}${i18n.locale.startsWith('fr') ? ' : ' : ': '}`
              return (
                <button key={st.icon} className="yours-starter" disabled={busy} onClick={() => onStarter(text)}>
                  <Icon name={st.icon} size={16} /> {label}
                </button>
              )
            })}
            <button className="yours-starter" disabled={busy} onClick={onTalk}>
              <Icon name="coach" size={16} /> {t`Something else`}
            </button>
          </div>
        </section>
      </div>
      <div className="flow-foot">
        <button className="btn primary block flow-next" disabled={busy} onClick={onBuild}>
          {building ? t`Building your plan…` : recap.build_label}
        </button>
        <button className="flow-link small center" disabled={busy} onClick={onEdit}>{t`Change answers`}</button>
      </div>
    </div>
  )
}

type Waiting = 'message' | 'tap' | 'build' | null

/** Staged lines for a wait the server says nothing about yet (and for taps, which never
 *  call the model): each holds until the next one's time, in ms from the start. */
const STAGED: Record<Exclude<Waiting, null>, [number, MessageDescriptor][]> = {
  message: [[0, msg`Reading your message`], [2500, msg`Thinking it over`], [7000, msg`Putting your answer together`]],
  tap: [[1200, msg`Noting that`]],
  build: [[0, msg`Building your plan`], [3000, msg`Picking exercises that fit you`], [7000, msg`Setting up your first week`]],
}
/** How often the chat screen asks what the coach is doing (GET /chat/progress), and how
 *  often once the reply is being written (it grows a few words at a time). */
const PROGRESS_POLL_MS = 900
const DRAFT_POLL_MS = 350

/** While the coach works: the line under the typing dots (the step the server reports for
 *  a typed message, "Reading your plan", "Drafting the change", else a staged line by how
 *  long the wait has run), and the reply as far as the server says it is written (shown in
 *  place of the dots until the checked reply lands). Nulls when not waiting. */
export function useCoachStatus(waiting: Waiting): { line: string | null; draft: string | null } {
  const [server, setServer] = useState<string | null>(null)
  const [draft, setDraft] = useState<string | null>(null)
  const [elapsed, setElapsed] = useState(0)
  useEffect(() => {
    setServer(null)
    setDraft(null)
    setElapsed(0)
    if (!waiting) return
    const start = Date.now()
    let stop = false
    let drafting = false
    const tick = window.setInterval(() => setElapsed(Date.now() - start), 500)
    const poll = async () => {
      while (!stop && waiting === 'message') {
        await new Promise((r) => window.setTimeout(r, drafting ? DRAFT_POLL_MS : PROGRESS_POLL_MS))
        if (stop) break
        try {
          const p = await getChatProgress()
          if (stop) break
          if (p.status) setServer(p.status)
          drafting = Boolean(p.draft)
          // When the server stops showing it (the text must wait for its safety check),
          // the dots come back.
          setDraft(p.draft ?? null)
        } catch { /* the staged line stays */ }
      }
    }
    void poll()
    return () => { stop = true; window.clearInterval(tick) }
  }, [waiting])
  if (!waiting) return { line: null, draft: null }
  if (server) return { line: server, draft }
  const lines = STAGED[waiting].filter(([at]) => elapsed >= at)
  return { line: lines.length ? i18n._(lines[lines.length - 1][1]) : null, draft }
}

interface CardRow {
  kind: 'swap' | 'dose' | 'add' | 'remove'
  name?: string
  from?: string
  to?: string
  dose?: string | null
  from_dose?: string
  to_dose?: string
}

interface DiffOpView {
  op?: string
  rationale?: string
  new_display_name?: string
  new_date?: string
  new_session?: Session
  /** A reshaped session as the card shows it (session_edit.card_op): its day and one row
   *  per exercise that changes. */
  card?: { day: string; rows: CardRow[] }
}

/** A change to several workouts: a few lines (what, where, time), then each workout's
 *  rows behind one tap. Workouts that change the same way share one heading. */
function ChangeSummary({ preview }: { preview: AdaptPreview }) {
  const [open, setOpen] = useState(false)
  const groups: { days: string[]; op: Record<string, unknown> }[] = []
  const others: Record<string, unknown>[] = []
  for (const op of preview.ops) {
    const card = (op as DiffOpView).card
    if (!card) { others.push(op); continue }
    if (!card.rows.length) continue
    const key = JSON.stringify(card.rows)
    const same = groups.find((g) => JSON.stringify((g.op as DiffOpView).card!.rows) === key)
    if (same) same.days.push(card.day)
    else groups.push({ days: [card.day], op })
  }
  return (
    <>
      <ul className="diff-summary" data-testid="change-summary">
        {(preview.summary ?? []).map((line, k) => <li key={k}>{line}</li>)}
      </ul>
      <button type="button" className="diff-more" aria-expanded={open} onClick={() => setOpen((v) => !v)}>
        {open ? t`Hide the workouts` : t`See each workout`}
        <Icon name="down" size={14} className={open ? 'flip' : undefined} />
      </button>
      {open && (
        <ul className="ops" data-testid="change-details">
          {groups.map((g, j) => (
            <li key={j} className="op-session" data-testid="op-day">
              <div className="op-title">{g.days.join(', ')}</div>
              <ul className="op-rows">
                {(g.op as DiffOpView).card!.rows.map((r, k) => <CardRowView key={k} r={r} />)}
              </ul>
            </li>
          ))}
          {others.map((op, j) => <DiffOpRow key={`o${j}`} op={op} />)}
        </ul>
      )}
    </>
  )
}

/** One change on the proposal card. A new session is shown in full (day, focus, each
 * exercise with its sets and reps) since the card is the only place that lists it. */
function DiffOpRow({ op }: { op: Record<string, unknown> }) {
  const o = op as DiffOpView
  if (o.op === 'add_session' && o.new_session) {
    const s = o.new_session
    return (
      <li className="op-session">
        <div className="op-title">
          <span className="op-tag">{t`New`}</span> {fmtDay(o.new_date ?? s.date, { weekday: 'long', day: 'numeric', month: 'short' })} · {focusLabel(s.focus)}
        </div>
        <ul className="op-exercises">
          {s.prescriptions.map((p) => (
            <li key={p.id}><span>{p.display_name}</span><span className="op-scheme">{scheme(p)}</span></li>
          ))}
        </ul>
      </li>
    )
  }
  if (o.card) {
    if (!o.card.rows.length) return null
    return (
      <li className="op-session" data-testid="op-day">
        <div className="op-title">{o.card.day}</div>
        <ul className="op-rows">
          {o.card.rows.map((r, k) => <CardRowView key={k} r={r} />)}
        </ul>
      </li>
    )
  }
  return (
    <li className="op-line">
      {String(o.rationale || o.op)}
      {o.op === 'swap_exercise' && o.new_display_name ? ` → ${o.new_display_name}` : ''}
    </li>
  )
}

/** One exercise on a change card: old → new, a dose only where it changes. Two lines:
 *  what it was (small), then what it is now with its dose. */
function CardRowView({ r }: { r: CardRow }) {
  if (r.kind === 'swap') {
    return (
      <li className="op-row" data-kind="swap">
        <span className="op-was">{r.from} <Icon name="arrow" size={12} className="op-arrow" /></span>
        <span className="op-now">
          <span className="op-to">{r.to}</span>
          {r.dose && <span className="op-scheme">{r.dose}</span>}
        </span>
      </li>
    )
  }
  if (r.kind === 'dose') {
    return (
      <li className="op-row" data-kind="dose">
        <span className="op-now"><span className="op-to">{r.name}</span></span>
        <span className="op-was"><s>{r.from_dose}</s> <Icon name="arrow" size={12} className="op-arrow" /> <span className="op-new-dose">{r.to_dose}</span></span>
      </li>
    )
  }
  if (r.kind === 'add') {
    return (
      <li className="op-row" data-kind="add">
        <span className="op-now">
          <span className="op-to"><span className="op-tag">{t`Add`}</span> {r.name}</span>
          {r.dose && <span className="op-scheme">{r.dose}</span>}
        </span>
      </li>
    )
  }
  return (
    <li className="op-row" data-kind="remove">
      <span className="op-now"><span className="op-from"><span className="op-tag muted">{t`Drop`}</span> <s>{r.name}</s></span></span>
    </li>
  )
}
