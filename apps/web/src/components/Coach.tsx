import { Fragment, useCallback, useEffect, useLayoutEffect, useRef, useState, type ChangeEvent, type RefObject } from 'react'
import { BudgetReachedError, chat, CoachOfflineError, getChatProgress, MESSAGE_MAX_CHARS, undoChange } from '../api'
import { rememberUndone, useStore, withStored } from '../store'
import type { AdaptPreview, ChatReason, ChatResponse, Citation, OnboardingInput, OnboardingQuestion, OnboardingRecap, QuickReply, Session } from '../types'
import { addDays, focusLabel, fmtDay, isoDay, nextSession, relDay, scheme } from '../lib/plan'
import { errMsg } from '../lib/sessionOps'
import { webHref } from '../lib/links'
import { creditLine } from '../lib/integrations'
import { useFeature } from '../lib/features'
import { shrinkPhoto } from '../lib/photo'
import { Markdown } from './ui/Markdown'
import { useBack } from '../lib/back'
import { Icon } from './ui/Icon'
import { ChangeList, eventName, eventWhen, openAwaySheet, openDaySheet, weekChanges } from './EventCards'
import { RuleSheet } from './WhySheet'
import { PastRecap } from './PastRecap'
import { Figure } from '../figure/Figure'
import { MOVEMENTS } from '../figure/movements'
import { clearPendingSetup, readPendingSetup } from '../pendingSetup'
import { screenOf, SettingsLink, SetupFlow, type SetupAnswers } from './SetupFlow'
import { LanguageSwitch } from './ui/LanguageSwitch'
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
  /** The photo they sent with it, shown in this tab only: the server reads it once and
   *  keeps only what it read (app/coach/photo_log.py). */
  photo?: string
  /** The plan change the coach made with this reply (saved already: no Apply step), shown
   *  as a card with Undo. */
  planDiff?: AdaptPreview
  /** Curated sources the reply cites ([n] markers in `text`). */
  citations?: Citation[]
  dismissed?: boolean
  /** The card's change was undone (Undo): the plan is back as it was. */
  undone?: boolean
  /** Suggested replies to this message (contextual chips above the composer). */
  quickReplies?: QuickReply[]
  /** Plan rules the reply explained from: "Why?" chips that open their evidence. */
  reasons?: ChatReason[]
  /** A message of theirs that never reached the coach (no connection, server error):
   *  it stays in the thread with a way to send it again. */
  failed?: boolean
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
export function quickRepliesFor(last: Msg | undefined, hasPlan: boolean, planVersion?: number): QuickReply[] {
  // The plan-ready message loaded from the server (after a reload) carries no chips:
  // keep its way to the first workout.
  if (hasPlan && last?.role === 'assistant' && !last.quickReplies?.length && planReady(last.text)) {
    return [{ label: t`See my first workout`, action: 'open_today' }]
  }
  if (last?.role === 'assistant' && last.quickReplies?.length) {
    const cardOpen = !!last.planDiff && last.planDiff.applicable && !last.dismissed && !last.undone
    // Chips about the change (and card actions from older replies) only while it stands:
    // "Pick another day" after Undo makes no sense.
    const chips = last.quickReplies.filter((q) =>
      q.action === 'undo' ? !last.undone && (planVersion == null || String(planVersion) === q.version) : (!q.card && q.action !== 'apply' && q.action !== 'dismiss') || cardOpen)
    // Undone: the next step is another way to do it, not a generic check-in.
    if (last.undone) return [{ label: t`Try something else`, action: 'send' } as QuickReply, ...chips].slice(0, 4)
    if (chips.length) return chips
  }
  // A change undone from a reply that suggested nothing.
  if (last?.role === 'assistant' && last.undone) return [{ label: t`Try something else`, action: 'send' }]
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
const WELCOME = msg`Let's set up your training.`
/** The setup's opening line, shown (not stored) while the setup flow is open. */
const FORM_INTRO = msg`A few quick questions first.`

/** What they were typing and didn't send, kept on this device (a reload, the app closed). */
const DRAFT_KEY = 'alpeak.coachDraft'
const readDraft = () => { try { return localStorage.getItem(DRAFT_KEY) ?? '' } catch { return '' } }
const keepDraft = (text: string) => {
  try { if (text.trim()) localStorage.setItem(DRAFT_KEY, text); else localStorage.removeItem(DRAFT_KEY) } catch { /* private mode */ }
}

const timeOf = (at?: string) => (at ? new Date(at).toLocaleTimeString(intlLocale(), { hour: '2-digit', minute: '2-digit' }) : '')

/** Distance from the bottom (px) still counted as "reading the latest message". */
const NEAR_BOTTOM = 120

export function Coach({ active = true }: { active?: boolean }) {
  const {
    messages, setMessages, messagesLoaded, hasOlder, loadOlder, convo, setConvo, plan, chatStatus, offline,
    coachDraft, setCoachDraft, coachStarter, setCoachStarter, reloadPlan, reloadStatus, reloadProfile, replacePlan, toast, setTab, openSection, startSync, watchWeek, weekWriting,
    onboarding: ob, setOnboarding: setOb, reloadOnboarding, skipTour, coachOverWorkout, setCoachOverWorkout, integrations,
  } = useStore()
  // Over the workout, the phone's back returns to it.
  useBack({ back: () => setCoachOverWorkout(false) }, coachOverWorkout)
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
  // Setup answered before signing in (GuestSetup), being sent now that the account exists.
  const [resuming, setResuming] = useState(() => readPendingSetup() !== null)
  const resumed = useRef(false)
  const [input, setInputState] = useState(readDraft)
  // A photo of their workout to send with the message (switch "photo_log", lib/photo.ts).
  const [photo, setPhoto] = useState<string | null>(null)
  const photoOn = useFeature('photo_log')
  const photoInput = useRef<HTMLInputElement>(null)
  const setInput = useCallback((text: string) => { setInputState(text); keepDraft(text) }, [])
  const [busy, setBusy] = useState(false)
  // What the wait is for: a typed message (the coach model works on it), a tap, a build.
  const [waiting, setWaiting] = useState<Waiting>(null)
  // Their weeks being written in the background ("On it"): the dots stay, with a line.
  const weekOnly = !busy && weekWriting
  const { line: status, draft } = useCoachStatus(waiting ?? (weekOnly ? 'week' : null))
  const [budgetHit, setBudgetHit] = useState(false)
  const [budgetMsg, setBudgetMsg] = useState('')
  // The server's status has the last word: once it reads the coach as back (a new month,
  // a raised allowance), the pause a refused message set ends with it.
  useEffect(() => { if (chatStatus?.available) setBudgetHit(false) }, [chatStatus])
  const [ruleOpen, setRuleOpen] = useState<ChatReason | null>(null)
  const threadRef = useRef<HTMLDivElement>(null)
  const taRef = useRef<HTMLTextAreaElement>(null)
  useKeyboardInset(active, taRef)
  // Conventional chat scrolling: open at the latest message; follow new messages only
  // while the reader is at the bottom (else offer a jump button); keep the position when
  // older messages are prepended on scroll-up.
  const atBottom = useRef(true)
  const lastTop = useRef(0)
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

  // The reply being written grows, or the line about the plan being written appears: keep
  // it in view for a reader at the bottom.
  useEffect(() => {
    if ((draft || weekOnly) && atBottom.current) toBottom()
  }, [draft, weekOnly, toBottom])

  async function onScroll() {
    const el = threadRef.current
    if (!el) return
    // Only scrolling up leaves the bottom: on the way down the latest message is still ahead.
    const near = el.scrollHeight - el.scrollTop - el.clientHeight < NEAR_BOTTOM
    atBottom.current = near || (atBottom.current && el.scrollTop >= lastTop.current)
    lastTop.current = el.scrollTop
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

  // A sentence started on Today ("Make the coach yours"): in the box, for them to finish.
  useEffect(() => {
    if (!coachStarter || !active) return
    const text = coachStarter
    setCoachStarter(null)
    setInput(text)
    requestAnimationFrame(() => {
      const ta = taRef.current
      if (ta) { ta.focus(); ta.setSelectionRange(text.length, text.length) }
    })
  }, [coachStarter, active, setCoachStarter])

  /** Send a typed message; the coach's answer, or null when it didn't get one. */
  async function send(override?: string): Promise<ChatResponse | null> {
    const text = (override ?? input).trim()
    const sending = override === undefined ? photo : null
    if ((!text && !sending) || busy || paused) return null
    setInput('')
    setPhoto(null)
    if (taRef.current) taRef.current.style.height = ''
    setBusy(true)
    setWaiting(sending ? 'photo' : 'message')
    const shown = text
    setMessages((m) => [...m, { role: 'user', text, photo: sending ?? undefined, at: new Date().toISOString() }])
    try {
      const res = await chat(text, convo, undefined, sending ?? undefined)
      // Their message comes back as stored, with what was read on the photo: it takes the
      // place of the one sent, and keeps the photo.
      if (sending && res.messages?.length) setMessages((m) => m.filter((x) => x.photo !== sending))
      landed(res, text)
      if (sending) {
        setMessages((m) => {
          const k = m.map((x) => x.role === 'user').lastIndexOf(true)
          return k < 0 ? m : m.map((x, j) => (j === k ? { ...x, photo: sending } : x))
        })
      }
      void reloadStatus()
      // "On it": the coach may be writing their weeks in the background now.
      watchWeek()
      return res
    } catch (e) {
      if (e instanceof CoachOfflineError && onboarding) {
        // Typed text needs the coach; the taps don't. Say so in the thread, keep going.
        setMessages((m) => [...m, { role: 'assistant', at: new Date().toISOString(), text: e.message }])
        void reloadStatus()
        return null
      }
      if (e instanceof BudgetReachedError || e instanceof CoachOfflineError) {
        if (e instanceof BudgetReachedError) { setBudgetHit(true); setBudgetMsg(e.detail.message ?? '') }
        void reloadStatus()
        // The coach is paused: the text goes back in the box, for when it's back.
        setMessages((m) => (m.length && m[m.length - 1].role === 'user' && m[m.length - 1].text === shown ? m.slice(0, -1) : m))
        setInput(text)
        setPhoto(sending)
        return null
      }
      // Not sent (no connection, the server failed): it stays in the thread, marked, with
      // a tap to send it again, as messaging apps do. The server's own words ("Try again
      // in a moment") still show; a browser's ("Failed to fetch") never do.
      if (!(e instanceof TypeError)) toast(errMsg(e), 'error')
      // Ask the server again: in reach, nothing pauses; out of reach, it shows as offline.
      void reloadStatus()
      // A photo that didn't go goes back above the box, to send again.
      if (sending) setPhoto(sending)
      setMessages((m) => {
        const k = m.map((x) => x.role === 'user' && x.text === shown && !x.id).lastIndexOf(true)
        return k < 0 ? m : m.map((x, j) => (j === k ? { ...x, failed: true } : x))
      })
      return null
    } finally {
      setBusy(false)
      setWaiting(null)
    }
  }

  /** Send a message that didn't go through again: it moves to the end of the thread. */
  function resend(i: number) {
    const m = messages[i]
    if (!m?.failed || busy || paused) return
    setMessages((all) => all.filter((_, j) => j !== i))
    void send(m.text)
  }

  /** Show a coach reply, and follow where onboarding stands after it. */
  function landed(res: ChatResponse, sentText?: string) {
    setConvo(res.conversation_id)
    const reply: Msg = {
      role: 'assistant',
      at: new Date().toISOString(),
      text: res.reply,
      planDiff: res.plan_diff ?? undefined,
      citations: res.citations?.length ? res.citations : undefined,
      quickReplies: res.quick_replies?.length ? res.quick_replies
        // The coach couldn't answer (the model timed out): one tap sends it again.
        : res.flags?.includes('turn_failed') && sentText ? [{ label: t`Send again`, action: 'retry', text: sentText }]
          : undefined,
      reasons: res.reasons?.length ? res.reasons : undefined,
    }
    setMessages((m) => withStored(m, reply, res.messages))
    // The coach's change is in the plan already: Today and Plan show it now.
    if (res.plan_diff?.applied) void reloadPlan()
    if (res.created_plan) {
      setOb(null)
      void reloadPlan()
      // The coach now writes it around them in the background.
      watchWeek()
      // The first plan lands on Today: the first workout, ready to start (today when today
      // is one of their days). No tour: each tab says what it's for the first time it opens.
      if (!plan) { skipTour(); setTab('today'); window.scrollTo({ top: 0 }) }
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
    // The last answers build the plan (a form with nothing held back builds it too).
    setWaiting(input.kind === 'build' || (input.kind === 'form' && !input.hold) ? 'build' : 'tap')
    const at = new Date().toISOString()
    // The opening question was only drawn (the server stores it with this first answer).
    // The setup flow's answers leave nothing in the thread: no opener, no message they didn't type.
    const opening: Msg[] = messages.length || !question || input.kind === 'build' || input.kind === 'form' ? [] : [{ role: 'assistant', text: `${i18n._(WELCOME)} ${question.text}`, at }]
    setMessages((m) => [...m, ...opening, ...(label ? [{ role: 'user' as const, text: label, at }] : [])])
    try {
      landed(await chat(label, convo, input))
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

  /** The setup flow's Finish: its answers in one go (no model), and the plan is built.
   *  Anything they typed goes to the coach first, and that message builds the plan once
   *  the coach has read it (the form's tap holds the build). */
  async function finishForm(a: SetupAnswers) {
    setEditing(null)
    setFinishing(true)
    try {
      await tap({ kind: 'form', answers: a.answers, dumbbell_max_kg: a.dumbbell_max_kg, hold: !!a.note }, '')
      if (a.note) {
        const res = await send(a.note)
        // The coach couldn't read them (offline): the plan is built anyway from the
        // answers (a tapped body area is one), and their words stay in the thread.
        if (!res || (res.recap && !res.created_plan)) await tap({ kind: 'build' }, '')
      }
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

  // Setup answered before signing in (GuestSetup): its answers go in as the setup flow's
  // would, and the plan is built from them (landing on Today, as the flow does). Their own
  // words go to the coach first. An account that already has a plan or answers keeps them:
  // the device's copy is dropped.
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
      try {
        const res = await chat('', convo, { kind: 'form', answers: p.answers, dumbbell_max_kg: p.dumbbell_max_kg, hold: !!p.note, first_week: p.shown?.preview.first_week?.workouts })
        clearPendingSetup()
        landed(res)
        // Answers in: the first-open welcome is behind them (the server says so too).
        setOb((cur) => (cur ? { ...cur, welcome: false } : cur))
        if (res.created_plan) return
        setResuming(false)
        setWaiting(null)
        if (p.note) {
          const said = await send(p.note)
          // The coach couldn't read them (offline): the plan is built from the answers anyway.
          if (!said || (said.recap && !said.created_plan)) await tap({ kind: 'build' }, '')
        } else if (res.recap) await tap({ kind: 'build' }, '')
      } catch (e) {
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
      rememberUndone(msg.id)
    } catch (e) {
      toast(errMsg(e), 'error')
      void reloadPlan()
    } finally {
      setBusy(false)
    }
  }

  const next = plan ? nextSession(plan) : null
  // "today" / "tomorrow" read mid-sentence; a date keeps its own capitals ("Thu 26 Nov").
  const when = next ? (relDay(next.date) === fmtDay(next.date) ? fmtDay(next.date) : relDay(next.date).toLowerCase()) : ''
  const greeting = plan
    ? next
      ? t`Next up: **${focusLabel(next.focus)}**, ${when}. How are you feeling?`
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

  // While the plan is being written there is nothing to tap: the coach asked to wait.
  const chips = onboarding || weekOnly ? [] : quickRepliesFor(messages[messages.length - 1], !!plan, plan?.version)
  // With the coach paused (offline coach, budget), chips that don't need it still work:
  // "See my first workout", Sync.
  const shownChips = paused ? chips.filter((q) => q.action === 'open_today' || q.action === 'open_day' || q.action === 'sync') : chips
  function tapChip(q: QuickReply) {
    if (q.action === 'apply' || q.action === 'dismiss') return // older replies: changes are saved now
    if (q.action === 'sync') void startSync('sync', plan?.id)
    else if (q.action === 'open_today') { setTab('today'); window.scrollTo({ top: 0 }) }
    else if (q.action === 'open_away') { openAwaySheet(q.from, q.until); setTab('plan') }
    else if (q.action === 'open_day') { if (q.day) openDaySheet(q.day); setTab('today') }
    else if (q.action === 'undo') void undoMoved(q)
    else if (q.action === 'retry') { if (q.text) void send(q.text) }
    // A sentence for them to finish ("Exercises I like: "), in the box like Today's starters.
    else if (q.action === 'starter') setCoachStarter(`${q.label}${i18n.locale.startsWith('fr') ? ' : ' : ': '}`)
    else void send(q.label)
  }

  /** Undo from a coach message that says what it changed (a missed workout moved). */
  async function undoMoved(q: QuickReply) {
    if (!q.plan_id || busy) return
    const i = messages.length - 1
    setBusy(true)
    try {
      replacePlan(await undoChange(q.plan_id, q.version ? Number(q.version) : null))
      setMessages((m) => m.map((x, k) => (k === i ? { ...x, undone: true } : x)))
      toast(t`Undone`)
    } catch (e) {
      toast(errMsg(e), 'error')
      void reloadPlan()
    } finally {
      setBusy(false)
    }
  }

  const statusText =
    reason === 'offline'
      ? t`Offline. Coach unavailable.`
      : reason === 'budget'
        // The server's own cap (LLM_MONTHLY_BUDGET_USD): the same words for everyone; the
        // dollars are on the Admin page.
        ? (budgetMsg || chatStatus?.allowance?.message || t`Monthly coach budget reached.`)
        : reason === 'nokey'
          ? onboarding
            ? t`The coach is offline right now. Tap an answer instead.`
            : t`The coach is offline right now. You can still log workouts.`
          : null

  if (resuming) {
    return (
      <div className="coach setup-mode">
        <Building status={status} />
      </div>
    )
  }

  if (showFlow) {
    return (
      <div className="coach setup-mode">
        {statusText && reason === 'offline' && <div className="coach-status" data-testid="coach-offline">{statusText}</div>}
        <SetupFlow key={`${editing ?? 'new'}:${formQs.map((q) => `${q.step}:${q.preselected.join('+')}`).join('|')}`}
          questions={formQs} active={active} busy={busy || tapsPaused} start={editing ?? 0}
          onDone={(a) => void finishForm(a)} onClose={editing !== null ? () => setEditing(null) : undefined}
          onType={editing === null ? () => { setTypingSetup(true); requestAnimationFrame(() => taRef.current?.focus()) } : undefined} />
      </div>
    )
  }

  return (
    <div className="coach">
      <header className="coach-head">
        {coachOverWorkout && (
          <button className="live-round" aria-label={t`Back to workout`} onClick={() => setCoachOverWorkout(false)}><Icon name="back" /></button>
        )}
        <h1>{t`Coach`}</h1>
        {!onboarding && creditLine(integrations) && <span className="coach-head-credit">{creditLine(integrations)}</span>}
        {/* Setting up: no tabs, so the language and Settings are here. */}
        {onboarding && <span className="coach-head-end"><LanguageSwitch /><SettingsLink /></span>}
      </header>
      <div className="thread-wrap">
      <div className="thread" role="log" ref={threadRef} onScroll={() => void onScroll()}>
        {loadingOlder && <div className="thread-more" aria-label={t`Loading earlier messages`}><span className="spinner" /></div>}
        {shown.map((m, i) => (
          <Fragment key={m.id ?? `local-${i}`}>
          {(i === 0 || dayLabel(m.at) !== dayLabel(shown[i - 1].at)) && (
            <div className="day-sep"><span>{dayLabel(m.at)}</span></div>
          )}
          <div className={`msg ${m.role}${m.failed ? ' failed' : ''}${i > 0 && shown[i - 1].role === m.role ? ' follow' : ''}`} title={timeOf(m.at)}>
            {m.role === 'assistant'
              ? m.text.includes(RECAP_MARK)
                ? <>
                    {m.text.split(RECAP_MARK)[0].trim() && <Markdown text={m.text.split(RECAP_MARK)[0].trim()} />}
                    {!(i === recapAt && recap) && <PastRecap text={m.text.split(RECAP_MARK)[1] ?? ''} />}
                  </>
                : <Markdown text={m.text} />
              : <>
                  {m.photo && <img className="msg-photo" src={m.photo} alt={t`Your photo`} />}
                  {m.text && <p>{m.text}</p>}
                </>}
            {i === recapAt && recap && !finishing && (
              <RecapCard
                recap={recap}
                busy={busy || tapsPaused}
                onItem={(step) => setEditing(screenOf(step))}
                onEdit={() => setEditing(0)}
                onBuild={() => void tap({ kind: 'build' }, recap.build_label)}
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
            {/* A change that can't be applied is never shown: the reply says why and what
                else works (the plan checks' own words are for the coach, not the athlete). */}
            {m.planDiff && !m.dismissed && m.planDiff.ops.length > 0 && m.planDiff.applicable && (
              <div className={`diff${m.undone ? ' undone' : ''}`} data-testid="plan-diff-card">
                <div className="diff-head">
                  <Icon name={m.undone ? 'sync' : 'check'} size={16} /> {m.undone ? t`Undone` : t`Plan updated`}
                  {!m.undone && plan?.version === m.planDiff.expected_version && (
                    <button className="btn ghost small diff-undo" disabled={busy} onClick={() => void undo(i)}>{t`Undo`}</button>
                  )}
                </div>
                {/* The reply above says what changed and why (a saved change, or one with a
                    summary): the card says what, where and the time, so the reason isn't
                    read twice. */}
                {m.planDiff.rationale && !m.planDiff.summary?.length && !m.planDiff.applied && <p className="diff-why">{m.planDiff.rationale}</p>}
                {weekChanges(m.planDiff).length ? (
                  // Weeks written around their days: the day it's about, then each workout.
                  <>
                    {m.planDiff.event && <p className="diff-why">{eventName(m.planDiff.event)}, {eventWhen(m.planDiff.event)}</p>}
                    {!m.undone && <ChangeList changes={weekChanges(m.planDiff)} />}
                  </>
                ) : m.planDiff.summary?.length ? (
                  <ChangeSummary preview={m.planDiff} />
                ) : (
                  <ul className="ops">
                    {m.planDiff.ops.map((op, j) => <DiffOpRow key={j} op={op} />)}
                  </ul>
                )}
                {!m.planDiff.summary?.length && !weekChanges(m.planDiff).length && (m.planDiff.over_time ?? []).map((o) => (
                  <p key={o.session_id} className="diff-time" data-testid="over-time">
                    <Icon name="clock" size={14} /> {t`${o.day.split(' ')[0]}: about ${o.minutes} min, over your usual ${o.window_minutes}`}
                  </p>
                ))}
              </div>
            )}
          </div>
          {m.failed && (
            <button className="msg-failed" data-testid="message-not-sent" disabled={busy || paused} onClick={() => resend(i)}>
              <Icon name="alert" size={14} /> {t`Not sent. Tap to try again.`}
            </button>
          )}
          </Fragment>
        ))}
        {busy && draft && (
          <div className="msg assistant drafting" aria-busy="true" data-testid="coach-draft">
            <Markdown text={draft} />
          </div>
        )}
        {(busy || weekOnly) && !draft && (
          <div className="msg assistant typing" aria-label={t`Coach is writing`} data-testid="coach-typing">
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
        {photo && (
          <div className="composer-photo" data-testid="photo-to-send">
            <img src={photo} alt={t`Photo to send`} />
            <button className="icon-btn" onClick={() => setPhoto(null)} aria-label={t`Remove photo`}><Icon name="close" size={16} /></button>
          </div>
        )}
        <div className={`composer${photoOn && !onboarding ? ' with-photo' : ''}`}>
          {photoOn && !onboarding && (
            <>
              <button className="icon-btn composer-photo-btn" onClick={() => photoInput.current?.click()} disabled={busy || paused} aria-label={t`Add a photo of your workout`}>
                <Icon name="camera" />
              </button>
              <input ref={photoInput} type="file" accept="image/*" hidden data-testid="photo-input"
                onChange={async (e) => {
                  const file = e.target.files?.[0]
                  e.target.value = ''
                  if (!file) return
                  try { setPhoto(await shrinkPhoto(file)) } catch { toast(t`That photo couldn't be opened.`, 'error') }
                }} />
            </>
          )}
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
                // Says what the coach is for, in the box itself: nothing floats over the chat.
                : coachOverWorkout ? t`How's the workout going?`
                : photoOn ? t`Type, or send a photo` : t`How's your week going?`}
            aria-label={t`Message`}
            enterKeyHint={coarse ? 'enter' : 'send'}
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
          <button className="icon-btn accent composer-send" onClick={() => void send()} disabled={busy || (!input.trim() && !photo) || paused} aria-label={t`Send`}
            // Tapping send keeps the keyboard up, as messaging apps do.
            onPointerDown={(e) => { if (coarse) e.preventDefault() }}>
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
 *  the server reads in code like any tap. Everyone starts in cm / kg (US English too);
 *  ft / lb is one tap away. */
function BodyFields({ label, onSave, onBack }: {
  label: string; onSave: (text: string) => void; onBack: () => void
}) {
  const [imperial, setImperial] = useState(false)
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

/** Every answer on one card: each line reopens its question; one button builds the plan.
 *  Only when the build was held for their words and didn't happen (the coach was busy):
 *  the last answer builds the plan by itself. */
function RecapCard({ recap, busy, onItem, onEdit, onBuild }: {
  recap: OnboardingRecap; busy: boolean; onItem: (step: string, label: string) => void; onEdit: () => void; onBuild: () => void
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
      <button className="btn primary block" disabled={busy} onClick={onBuild}>{recap.build_label}</button>
      <button className="btn ghost block recap-edit" disabled={busy} onClick={onEdit}>{t`Change answers`}</button>
    </div>
  )
}

/** The coach building the programme, with nothing else to do meanwhile. */
export function Building({ status }: { status: string | null }) {
  return (
    <div className="welcome" data-testid="setup-saving" aria-busy="true">
      <div className="welcome-card">
        <div className="welcome-figure"><Figure movement={MOVEMENTS.goblet_squat} bare /></div>
        <p className="welcome-coach">
          <span className="flow-coach-ic" aria-hidden="true"><Icon name="coach" size={15} /></span>
          <span>{status ?? t`Building your plan`}…</span>
        </p>
      </div>
    </div>
  )
}

type Waiting = 'message' | 'photo' | 'tap' | 'build' | 'week' | null

/** Staged lines for a wait the server says nothing about yet (and for taps, which never
 *  call the model): each holds until the next one's time, in ms from the start. */
const STAGED: Record<Exclude<Waiting, null>, [number, MessageDescriptor][]> = {
  message: [[0, msg`Reading your message`], [2500, msg`Thinking it over`], [7000, msg`Putting your answer together`]],
  photo: [[0, msg`Reading your photo`], [4000, msg`Thinking it over`], [9000, msg`Putting your answer together`]],
  tap: [[1200, msg`Noting that`]],
  build: [[0, msg`Building your plan`], [3000, msg`Picking exercises that fit you`], [7000, msg`Setting up your first week`]],
  week: [[0, msg`Adjusting your plan`]],
}
/** A line that has held this long starts taking turns with these, for as long as the wait
 *  runs (a plan change written around their days can take half a minute): the screen never
 *  looks stuck. */
const HOLD_MS = 5000
const TURN_MS = 3500
const STILL: MessageDescriptor[] = [msg`Still working on it`, msg`Making sure it all fits together`]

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
  // When the line last changed (the server's step, or the next staged line).
  const since = useRef<{ line: string | null; at: number }>({ line: null, at: 0 })
  useEffect(() => {
    setServer(null)
    setDraft(null)
    setElapsed(0)
    since.current = { line: null, at: 0 }
    if (!waiting) return
    const start = Date.now()
    let stop = false
    let drafting = false
    const tick = window.setInterval(() => setElapsed(Date.now() - start), 500)
    const poll = async () => {
      while (!stop && (waiting === 'message' || waiting === 'photo')) {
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
  const lines = waiting ? STAGED[waiting].filter(([at]) => elapsed >= at) : []
  const base = server ?? (lines.length ? i18n._(lines[lines.length - 1][1]) : null)
  if (since.current.line !== base) since.current = { line: base, at: elapsed }
  if (!waiting) return { line: null, draft: null }
  const held = elapsed - since.current.at
  if (!base || waiting === 'tap' || held < HOLD_MS) return { line: base, draft }
  const turn = Math.floor((held - HOLD_MS) / TURN_MS) % (STILL.length + 1)
  return { line: turn < STILL.length ? i18n._(STILL[turn]) : base, draft }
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

/** Less than this off the screen's height is a browser bar sliding, not a keyboard. */
const KEYBOARD_MIN_PX = 150

/** On a phone, with the keyboard up in the chat: the chat fits the space above it (the
 *  message box sits on the keyboard, the newest message stays in view) and the tab bar
 *  steps aside. Browsers that only shrink the visible part (iOS Safari, Chrome on Android)
 *  get the chat placed on that part (--kb-top, --kb-bottom); `kb-open` on <html> hides the
 *  tab bar.
 *
 *  The keyboard counts as up only while the box has focus AND the screen is shorter than
 *  it was without it: Android's back gesture (and a hardware keyboard) closes or skips the
 *  on-screen keyboard while the box keeps focus, and focus alone left the tab bar hidden. */
function useKeyboardInset(active: boolean, taRef: RefObject<HTMLTextAreaElement | null>) {
  useEffect(() => {
    const vv = window.visualViewport
    const root = document.documentElement
    if (!active) return
    const coarse = window.matchMedia?.('(pointer: coarse)').matches
    if (!coarse) return
    // The tallest the visible part has been at this width: the screen with no keyboard.
    // Both kinds of app shrink it for a keyboard (the visible part, or the whole page).
    let full = { width: 0, height: 0 }
    let wasOpen = false
    const update = () => {
      const width = window.innerWidth
      const height = vv?.height ?? window.innerHeight
      if (width !== full.width || height > full.height) full = { width, height }
      const keyboard = full.height - height > KEYBOARD_MIN_PX
      const focused = document.activeElement === taRef.current
      const open = focused && keyboard
      // Keyboard closed with the box still focused (Android back): let go of the box too,
      // so the next tap on it opens the keyboard again the usual way.
      if (wasOpen && focused && !keyboard) taRef.current?.blur()
      wasOpen = open
      const bottom = vv ? Math.max(0, window.innerHeight - vv.height - vv.offsetTop) : 0
      root.classList.toggle('kb-open', open)
      root.style.setProperty('--kb-bottom', `${open ? bottom : 0}px`)
      root.style.setProperty('--kb-top', `${open && vv ? vv.offsetTop : 0}px`)
    }
    const ta = taRef.current
    // Leaving the box: the chat grows back a moment later, so the tap that left it (a
    // chip, "Undo") lands on what was under the finger, not on what slid there.
    let later = 0
    const blurred = () => { later = window.setTimeout(update, 250) }
    const focused = () => { window.clearTimeout(later); update() }
    vv?.addEventListener('resize', update)
    vv?.addEventListener('scroll', update)
    window.addEventListener('resize', update)
    ta?.addEventListener('focus', focused)
    ta?.addEventListener('blur', blurred)
    update()
    return () => {
      window.clearTimeout(later)
      vv?.removeEventListener('resize', update)
      vv?.removeEventListener('scroll', update)
      window.removeEventListener('resize', update)
      ta?.removeEventListener('focus', focused)
      ta?.removeEventListener('blur', blurred)
      root.classList.remove('kb-open')
      root.style.removeProperty('--kb-bottom')
      root.style.removeProperty('--kb-top')
    }
  }, [active, taRef])
}
