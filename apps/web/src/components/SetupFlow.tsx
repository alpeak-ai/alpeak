import { useEffect, useMemo, useRef, useState, type ChangeEvent, type ReactNode } from 'react'
import type { OnboardingQuestion } from '../types'
import { useBack } from '../lib/back'
import { BodySpots } from './BodySpots'
import { Icon } from './ui/Icon'
import type { MessageDescriptor } from '@lingui/core'
import { msg, t } from '@lingui/core/macro'
import { i18n } from '../i18n'
import { coachLine } from './setupCoach'
import { LanguageSwitch } from './ui/LanguageSwitch'
import { useStore } from '../store'
import { addDays, fmtDay, isoDay, parseDay } from '../lib/plan'

/** What the setup flow sends: each question's picked values, the dumbbells' weight, and
 *  anything they wrote in their own words (read by the coach as a message). */
export interface SetupAnswers {
  answers: Record<string, string[]>
  dumbbell_max_kg?: number
  note: string
  /** What they typed, as typed: a goal of their own, what to work around (the flow shows
   *  it again when reopened after a reload). */
  words?: SetupWords
}

export interface SetupWords { goal?: string; care?: string }

const ANY = 'any'
const HEIGHT_CM = [120, 230]
const WEIGHT_KG = [30, 300]
const DUMBBELL_KG = [0.5, 100]
const LB_PER_KG = 2.20462

/** The screens, in order, and the questions each one holds. */
export const SCREENS: { id: string; eyebrow: MessageDescriptor; title: MessageDescriptor; sub: MessageDescriptor; steps: string[] }[] = [
  { id: 'goal', eyebrow: msg`Your goal`, title: msg`What do you want from training?`,
    sub: msg`Pick the one that matters most right now.`, steps: ['goal'] },
  { id: 'experience', eyebrow: msg`Where you start`, title: msg`Done any strength training before?`,
    sub: msg`So the first weeks feel right, not too easy or too hard.`, steps: ['experience'] },
  { id: 'about', eyebrow: msg`About you`, title: msg`A little about you`,
    sub: msg`This sets a safe pace for your first weeks.`, steps: ['age', 'activity', 'sex', 'body'] },
  { id: 'week', eyebrow: msg`Your week`, title: msg`When can you train?`,
    sub: msg`We'll build the week around you.`, steps: ['days_per_week', 'training_days', 'session_minutes'] },
  { id: 'equipment', eyebrow: msg`Equipment`, title: msg`What can you train with?`,
    sub: msg`Pick everything you have.`, steps: ['kit'] },
  { id: 'care', eyebrow: msg`Your body`, title: msg`Anything to work around?`,
    sub: msg`An injury, a sore spot, a health condition.`, steps: ['injuries'] },
]

/** The mobility programme's screens (goal "mobility", app/coach/routine_programme.py): what it
 *  doesn't need to know isn't asked. */
const MOBILITY_SCREENS: Record<string, Partial<(typeof SCREENS)[number]>> = {
  goal: {},
  about: { title: msg`How old are you?`, sub: msg`The moves that help aren't the same at 30 and at 70.` },
  week: { title: msg`When do you have a few minutes?`, sub: msg`Short and often works better than long and rare.` },
  care: { title: msg`Where do you feel stiff or sore?`, sub: msg`Tap where it's stiff or sore.` },
}
/** Asked what to plan around: getting down to the floor, balance, weak bones. */
const OLDER = ['60_69', '70_plus']

/** How far ahead a start day may be (the server refuses later ones). */
export const START_MAX_DAYS = 60

/** The start days offered: next Monday, and in December the first Monday of
 *  January (the new-year start). ISO days, in order, none past `START_MAX_DAYS`. */
export function startChoices(today = isoDay()): string[] {
  const d = parseDay(today)
  const nextMonday = addDays(today, ((8 - d.getDay()) % 7) || 7)
  const out = [nextMonday]
  if (d.getMonth() === 11) {
    const jan1 = `${d.getFullYear() + 1}-01-01`
    const firstMonday = addDays(jan1, (8 - parseDay(jan1).getDay()) % 7)
    if (firstMonday !== nextMonday) out.push(firstMonday)
  }
  return out.filter((x) => x <= addDays(today, START_MAX_DAYS))
}

/** The screen that asks a recap line's question (recap steps use "equipment"). */
export function screenOf(step: string): number {
  const key = step === 'equipment' ? 'kit' : step
  return Math.max(0, SCREENS.findIndex((s) => s.steps.includes(key)))
}

const ICONS: Record<string, string> = {
  build_muscle: 'muscle', get_stronger: 'barbell', lose_fat: 'flame', get_fitter: 'run',
  feel_healthier: 'heart', mobility: 'stretch', after_baby: 'stroller', get_back: 'sync', other: 'pencil',
  new: 'seed', some: 'bars', few_years: 'barbell', many_years: 'mountain', returning: 'sync',
  full_gym: 'gym', dumbbells: 'dumbbell', bands: 'band', bench: 'bench', pull_up_bar: 'pullup',
  kettlebells: 'kettlebell', barbell: 'barbell', machines: 'machine', none: 'bodyweight',
}
/** Body areas: the value sent is the English word (read in code), the label is shown. */
const AREAS: [string, MessageDescriptor][] = [
  ['Neck', msg`Neck`], ['Shoulder', msg`Shoulder`], ['Elbow', msg`Elbow`], ['Wrist', msg`Wrist`],
  ['Upper back', msg`Upper back`], ['Lower back', msg`Lower back`], ['Hip', msg`Hip`], ['Knee', msg`Knee`],
  ['Ankle', msg`Ankle`],
]

/** The same areas on the body the mobility programme shows (BodySpots). */
const SPOTS: [string, string, MessageDescriptor][] = [
  ['neck', 'Neck', msg`Neck`], ['shoulder', 'Shoulder', msg`Shoulders`], ['upper_back', 'Upper back', msg`Upper back`],
  ['low_back', 'Lower back', msg`Lower back`], ['hip', 'Hip', msg`Hips`], ['knee', 'Knee', msg`Knees`],
  ['ankle', 'Ankle', msg`Ankles or feet`], ['hand', 'Wrist', msg`Wrists or hands`],
]

/** Setup, one screen at a time (the one-card setup still read as a wall
 *  of text). Big tiles and plain choices, a progress bar, Back; a screen with a single
 *  question moves on as soon as it is answered. The last screen hands back to the coach.
 *  `start`: the screen to open on (a recap line reopens its question). */
export function SetupFlow({ questions, active = true, busy, start = 0, reopen = 0, words, onDone, onClose, onLeave, closeIsBack = false, onType, corner = <span className="guest-corner"><LanguageSwitch /><SettingsLink /></span> }: {
  questions: OnboardingQuestion[]; busy: boolean; start?: number
  /** On screen now (it stays mounted under other screens): the phone's back steps it back. */
  active?: boolean
  /** What they had typed, to show again (setup before signing in, after a reload). */
  words?: SetupWords
  /** Bumped to show `start` again in a flow kept open (setup before signing in keeps its
   *  answers while the programme is on screen). */
  reopen?: number
  onDone: (a: SetupAnswers) => void; onClose?: () => void
  /** Where the phone's back goes from the first screen when it has no way out of its own. */
  onLeave?: () => void
  /** The first screen's top-left goes back (to the programme) rather than closing. */
  closeIsBack?: boolean
  /** "Tell the coach in my own words": back to the chat, to type it all instead. */
  onType?: () => void
  /** Top right: Settings once signed in; nothing before. */
  corner?: ReactNode
}) {
  const byStep = useMemo(() => Object.fromEntries(questions.map((q) => [q.step, q])), [questions])
  // Body areas tapped earlier come back as the answer's values ("knee"): shown again as
  // "Yes" with those areas picked.
  const tappedAreas = (byStep.injuries?.preselected ?? [])
    .map((v) => AREAS.find(([a]) => a.toLowerCase() === v)?.[0]).filter((a): a is string => !!a)
  const [picked, setPicked] = useState<Record<string, string[]>>(() =>
    Object.fromEntries(questions.map((q) => [q.step,
      q.step === 'injuries' && tappedAreas.length ? ['explain'] : q.preselected ?? []])))
  const mobility = picked.goal?.[0] === 'mobility'
  const screens = useMemo(() => SCREENS.filter((s) => s.steps.some((k) => byStep[k]) && (!mobility || MOBILITY_SCREENS[s.id]))
    .map((s) => (mobility ? { ...s, ...MOBILITY_SCREENS[s.id] } : s)), [byStep, mobility])
  const opened = () => Math.max(0, screens.findIndex((s) => s.id === SCREENS[start]?.id))
  const [at, setAt] = useState(opened)
  const [goalText, setGoalText] = useState(words?.goal ?? '')
  const [areas, setAreas] = useState<string[]>(tappedAreas)
  const [careText, setCareText] = useState(words?.care ?? '')
  // cm / kg for everyone, whatever the browser language; ft / lb is one tap away.
  const [imperial, setImperial] = useState(false)
  const [cm, setCm] = useState('')
  const [kg, setKg] = useState('')
  const [ft, setFt] = useState('')
  const [inch, setInch] = useState('')
  const [lb, setLb] = useState('')
  const [dbKg, setDbKg] = useState('')
  // When the first workout can be: '' as soon as their days allow, else an ISO day.
  const [startOn, setStartOn] = useState('')
  const [pickingStart, setPickingStart] = useState(false)
  const advance = useRef<number | null>(null)
  const bodyRef = useRef<HTMLDivElement>(null)

  useEffect(() => () => { if (advance.current) window.clearTimeout(advance.current) }, [])
  useEffect(() => { if (reopen) setAt(opened()) }, [reopen]) // eslint-disable-line react-hooks/exhaustive-deps
  useEffect(() => {
    bodyRef.current?.scrollTo?.({ top: 0 })
    // Moved by hand (Back, Continue): a pending move-on is dropped.
    return () => { if (advance.current) { window.clearTimeout(advance.current); advance.current = null } }
  }, [at])

  const get = (step: string) => picked[step] ?? []
  const num = (v: string) => (v.trim() ? Number(v.replace(',', '.')) : null)
  const r1 = (n: number) => Math.round(n * 10) / 10
  const days = Number(get('days_per_week')[0] ?? 0)
  // Left alone, the coach picks (upper and lower days).
  const splitPick = get('split')[0] ?? 'auto'

  const heightCm = imperial ? (num(ft) !== null ? ((num(ft) ?? 0) * 12 + (num(inch) ?? 0)) * 2.54 : null) : num(cm)
  const weightKg = imperial ? (num(lb) !== null ? (num(lb) ?? 0) / LB_PER_KG : null) : num(kg)
  const heightBad = heightCm !== null && !(heightCm >= HEIGHT_CM[0] && heightCm <= HEIGHT_CM[1])
  const weightBad = weightKg !== null && !(weightKg >= WEIGHT_KG[0] && weightKg <= WEIGHT_KG[1])
  const bodySaved = byStep.body?.preselected?.[0] === 'add'
  const dumbbells = get('kit').includes('dumbbells')
  const dbVal = num(dbKg)
  const dbBad = dbVal !== null && !(dbVal >= DUMBBELL_KG[0] && dbVal <= DUMBBELL_KG[1])
  const careYes = get('injuries')[0] === 'explain'
  const minutesStep = mobility ? 'routine_minutes' : 'session_minutes'
  const askLimits = mobility && !!byStep.routine_limits && OLDER.includes(get('age')[0])
  const startOk = startOn > isoDay() && startOn <= addDays(isoDay(), START_MAX_DAYS)

  function screenReady(i: number): boolean {
    const s = screens[i]
    if (!s) return false
    switch (s.id) {
      case 'goal': return get('goal').length > 0 && (get('goal')[0] !== 'other' || goalText.trim().length > 0)
      case 'experience': return get('experience').length > 0
      case 'about': return get('age').length > 0 && (mobility || !byStep.sex || get('sex').length > 0) && !heightBad && !weightBad
      case 'week': {
        const td = get('training_days')
        return days > 0 && get(minutesStep).length > 0 && (td.includes(ANY) || td.length === days)
          && (!pickingStart || startOk)
      }
      case 'equipment': return get('kit').length > 0 && !dbBad
      case 'care': return mobility || get('injuries').length > 0 && (!careYes || areas.length > 0 || careText.trim().length > 0
        // Reopened after they told the coach about it: their words are already in.
        || (byStep.injuries?.preselected?.[0] === 'explain'))
      default: return true
    }
  }

  function set(step: string, values: string[]) {
    setPicked((p) => ({ ...p, [step]: values }))
  }

  /** One pick; on a one-question screen it also moves on (except a choice that opens a box). */
  function pickOne(step: string, value: string, autoNext = false) {
    const cur = get(step)
    const next = cur[0] === value && !autoNext ? [] : [value]
    if (step === 'days_per_week') {
      const n = next.length ? Number(value) : 0
      const td = get('training_days')
      setPicked((p) => ({ ...p, days_per_week: next, training_days: td.includes(ANY) || td.length === n ? td : [] }))
      return
    }
    set(step, next)
    if (autoNext && value !== 'other' && at < screens.length - 1) {
      if (advance.current) window.clearTimeout(advance.current)
      const target = at + 1
      advance.current = window.setTimeout(() => setAt(target), 260)
    }
  }

  function toggle(step: string, value: string, exclusive: string[]) {
    const cur = get(step)
    if (exclusive.includes(value)) { set(step, cur.includes(value) ? [] : [value]); return }
    const base = cur.filter((v) => !exclusive.includes(v))
    set(step, base.includes(value) ? base.filter((v) => v !== value) : [...base, value])
  }

  function toggleDay(value: string) {
    const cur = get('training_days').filter((v) => v !== ANY)
    if (cur.includes(value)) { set('training_days', cur.filter((v) => v !== value)); return }
    // Already as many days as they train: the oldest pick makes room.
    set('training_days', days && cur.length >= days ? [...cur.slice(1), value] : [...cur, value])
  }

  function stepDumbbell(dir: 1 | -1) {
    const v = dbVal ?? 0
    const step = (dir > 0 ? v >= 10 : v > 10) ? 2.5 : 1
    const next = v === 0 && dir > 0 ? 5 : Math.min(DUMBBELL_KG[1], Math.max(0, v + dir * step))
    setDbKg(next ? String(next) : '')
  }

  function finish() {
    if (busy) return
    // A screen still missing an answer opens, rather than Finish doing nothing.
    const missing = screens.findIndex((_, i) => !screenReady(i))
    if (missing >= 0) { setAt(missing); return }
    const answers: Record<string, string[]> = {}
    // Only what was on a screen.
    const asked = (step: string) => (step === 'routine_minutes' ? mobility : step === 'routine_limits' ? askLimits
      : !mobility || ['goal', 'age', 'days_per_week', 'training_days'].includes(step))
    if (mobility) answers.injuries = areas.length ? areas.map((a) => a.toLowerCase()) : ['none']
    if (askLimits) answers.routine_limits = get('routine_limits')
    for (const q of questions.filter((x) => asked(x.step))) {
      const v = get(q.step)
      if (q.step === 'body') {
        const parts = imperial
          ? [heightCm !== null ? `${Math.trunc(num(ft) ?? 0)} ft ${Math.round(num(inch) ?? 0)} in` : '',
             weightKg !== null ? `${r1(num(lb) ?? 0)} lb` : '']
          : [heightCm !== null ? `${r1(heightCm)} cm` : '', weightKg !== null ? `${r1(weightKg)} kg` : '']
        const text = parts.filter(Boolean).join(', ')
        // Left empty: a skip, so it isn't asked again later (it was on screen, and optional).
        if (text) answers.body = [text]
        else if (!bodySaved) answers.body = ['skip']
        continue
      }
      if (!v.length) continue
      // How the week is split only means something from 4 days a week.
      if (q.step === 'split' && days < 4) continue
      // Tapped body areas answer it by themselves; their words follow as a message.
      if (q.step === 'injuries' && v[0] === 'explain' && areas.length) {
        answers.injuries = areas.map((a) => a.toLowerCase())
        continue
      }
      answers[q.step] = v
    }
    const notes: string[] = []
    if (get('goal')[0] === 'other' && goalText.trim()) notes.push(t`What I want from training: ${goalText.trim()}`)
    if (mobility) {
      if (careText.trim()) notes.push(careText.trim())
    } else if (careYes && (areas.length || careText.trim())) {
      const named = areas.map((a) => { const m = AREAS.find(([v]) => v === a)?.[1]; return (m ? i18n._(m) : a).toLowerCase() }).join(', ')
      const where = areas.length ? t`Something to work around: ${named}.` : ''
      notes.push([where, careText.trim()].filter(Boolean).join(' '))
    }
    if (startOn && startOk) answers.start_on = [startOn]
    onDone({
      answers,
      dumbbell_max_kg: dumbbells && dbVal !== null && !dbBad ? dbVal : undefined,
      note: notes.join('\n'),
      words: {
        goal: get('goal')[0] === 'other' ? goalText.trim() : undefined,
        care: careYes || mobility ? careText.trim() || undefined : undefined,
      },
    })
  }

  const backTo = at > 0 ? () => setAt(at - 1) : onClose ?? onLeave
  useBack({ back: () => backTo?.() }, active && !!backTo)

  const s = screens[at]
  if (!s) return null
  const last = at === screens.length - 1
  const tapMovesOn = !last && (s.id === 'experience' || (mobility && s.id === 'about') || (s.id === 'goal' && get('goal')[0] !== 'other'))
  const ready = screenReady(at)
  const digits = (fn: (v: string) => void) => (e: ChangeEvent<HTMLInputElement>) => fn(e.target.value.replace(/[^\d.,]/g, ''))
  const q = (step: string) => byStep[step] as OnboardingQuestion | undefined
  const title = i18n._(s.title)
  const said = coachLine(s.id, picked)

  return (
    <div className="flow" data-testid="setup-flow" data-screen={s.id}>
      <div className="flow-top">
        {at > 0 ? (
          <button className="flow-back" aria-label={t`Back`} onClick={() => setAt(at - 1)}><Icon name="back" /></button>
        ) : onClose ? (
          <button className="flow-back" aria-label={closeIsBack ? t`Back` : t`Close`} onClick={onClose}>
            <Icon name={closeIsBack ? 'back' : 'close'} />
          </button>
        ) : <span className="flow-back placeholder" />}
        <div className="flow-progress" role="progressbar" aria-valuemin={1} aria-valuemax={screens.length}
          aria-valuenow={at + 1} aria-label={t`Step ${at + 1} of ${screens.length}`}>
          {screens.map((x, i) => <i key={x.id} className={i <= at ? 'on' : ''} />)}
        </div>
        {corner ?? <span className="flow-back placeholder" />}
      </div>

      <div className="flow-body" ref={bodyRef} key={s.id}>
        {said && (
          // The coach answers the last screen in a line, as a coach would (no model call).
          <p className="flow-coach" data-testid="setup-coach-line">
            <span className="flow-coach-ic" aria-hidden="true"><Icon name="coach" size={15} /></span>
            <span>{said}</span>
          </p>
        )}
        <p className="flow-eyebrow">{i18n._(s.eyebrow)}</p>
        <h1 className="flow-title">{title}</h1>
        <p className="flow-sub">{i18n._(s.sub)}</p>

        {s.id === 'goal' && q('goal') && (
          <>
            <div className="flow-tiles" role="radiogroup" aria-label={title}>
              {q('goal')!.choices.map((c) => (
                <Tile key={c.value} icon={ICONS[c.value]} label={c.label} on={get('goal')[0] === c.value}
                  wide={c.value === 'other' && q('goal')!.choices.length % 2 === 1} role="radio" onClick={() => pickOne('goal', c.value, true)} />
              ))}
            </div>
            {get('goal')[0] === 'other' && (
              <textarea className="flow-text" rows={2} maxLength={500} autoFocus value={goalText}
                aria-label={t`What you want from training`} placeholder={t`Tell me what you want from training`}
                onChange={(e) => setGoalText(e.target.value)} />
            )}
          </>
        )}

        {s.id === 'experience' && q('experience') && (
          <div className="flow-list" role="radiogroup" aria-label={title}>
            {q('experience')!.choices.map((c) => (
              <Option key={c.value} icon={ICONS[c.value]} label={c.label.split(', ')[0]}
                sub={c.label.split(', ')[1]?.replace(/^\w/, (x) => x.toUpperCase())}
                on={get('experience')[0] === c.value} onClick={() => pickOne('experience', c.value, true)} />
            ))}
          </div>
        )}

        {s.id === 'about' && (
          <>
            {(mobility ? ['age'] as const : ['age', 'activity', 'sex'] as const).map((k) => q(k) && (
              <section key={k} className="flow-field">
                {!mobility && <h2 className="flow-label">{{ age: t`Age`, activity: t`Day to day`, sex: t`Plan for` }[k]}
                  {k === 'activity' && <span>{t`Optional`}</span>}</h2>}
                <div className="flow-pills" role="radiogroup" aria-label={q(k)!.text}>
                  {q(k)!.choices.map((c) => (
                    <button key={c.value} role="radio" aria-checked={get(k)[0] === c.value}
                      className={`flow-pill${get(k)[0] === c.value ? ' on' : ''}`}
                      onClick={() => pickOne(k, c.value, mobility)}>{c.label}</button>
                  ))}
                </div>
              </section>
            ))}
            {!mobility && q('body') && (
              <section className="flow-field">
                <h2 className="flow-label">{t`Height and weight`} <span>{t`Optional`}</span></h2>
                <div className="flow-body-row">
                  {imperial ? (
                    <>
                      <label className="flow-num"><input inputMode="numeric" aria-label={t`Height, feet`} placeholder="—"
                        value={ft} onChange={digits(setFt)} /><span>ft</span></label>
                      <label className="flow-num"><input inputMode="numeric" aria-label={t`Height, inches`} placeholder="—"
                        value={inch} onChange={digits(setInch)} /><span>in</span></label>
                      <label className="flow-num"><input inputMode="decimal" aria-label={t`Weight in lb`} placeholder="—"
                        value={lb} onChange={digits(setLb)} /><span>lb</span></label>
                    </>
                  ) : (
                    <>
                      <label className="flow-num"><input inputMode="decimal" aria-label={t`Height in cm`} placeholder="—"
                        value={cm} onChange={digits(setCm)} /><span>cm</span></label>
                      <label className="flow-num"><input inputMode="decimal" aria-label={t`Weight in kg`} placeholder="—"
                        value={kg} onChange={digits(setKg)} /><span>kg</span></label>
                    </>
                  )}
                </div>
                <div className="flow-row-end">
                  {bodySaved && !cm && !kg && !ft && !lb && <span className="flow-hint">{t`Saved. Type to change.`}</span>}
                  <button className="flow-link small" onClick={() => setImperial(!imperial)}>
                    {imperial ? t`Use cm / kg` : t`Use ft / lb`}
                  </button>
                </div>
                {(heightBad || weightBad) && (
                  <p className="error-text" role="alert">
                    {[heightBad ? t`That height looks off.` : '', weightBad ? t`That weight looks off.` : ''].filter(Boolean).join(' ')}
                  </p>
                )}
              </section>
            )}
          </>
        )}

        {s.id === 'week' && (
          <>
            {q('days_per_week') && (
              <section className="flow-field">
                <h2 className="flow-label">{t`Days a week`}</h2>
                <div className="flow-seg big" role="radiogroup" aria-label={q('days_per_week')!.text}>
                  {q('days_per_week')!.choices.map((c) => (
                    <button key={c.value} role="radio" aria-checked={get('days_per_week')[0] === c.value}
                      className={get('days_per_week')[0] === c.value ? 'on' : ''}
                      onClick={() => pickOne('days_per_week', c.value)}>{c.label}</button>
                  ))}
                </div>
              </section>
            )}
            {q('training_days') && (
              <section className="flow-field">
                <h2 className="flow-label">{t`Which days`}
                  {days > 0 && !get('training_days').includes(ANY) && <span>{t`${get('training_days').length} of ${days} picked`}</span>}
                </h2>
                <div className="flow-days" role="group" aria-label={q('training_days')!.text}>
                  {q('training_days')!.choices.filter((c) => c.value !== ANY).map((c) => {
                    const on = get('training_days').includes(c.value)
                    return (
                      <button key={c.value} aria-pressed={on} aria-label={c.label} className={on ? 'on' : ''}
                        onClick={() => toggleDay(c.value)}>{c.label.slice(0, 1)}</button>
                    )
                  })}
                </div>
                <button className={`flow-pill any${get('training_days').includes(ANY) ? ' on' : ''}`}
                  aria-pressed={get('training_days').includes(ANY)}
                  onClick={() => set('training_days', get('training_days').includes(ANY) ? [] : [ANY])}>
                  {t`Any days work`}
                </button>
              </section>
            )}
            {q(minutesStep) && (
              <section className="flow-field">
                <h2 className="flow-label">{mobility ? t`Each time` : t`Each workout`}</h2>
                <div className="flow-seg" role="radiogroup" aria-label={q(minutesStep)!.text}>
                  {q(minutesStep)!.choices.map((c) => (
                    <button key={c.value} role="radio" aria-checked={get(minutesStep)[0] === c.value}
                      className={get(minutesStep)[0] === c.value ? 'on' : ''}
                      onClick={() => pickOne(minutesStep, c.value)}>{c.label}</button>
                  ))}
                </div>
              </section>
            )}
            {q('days_per_week') && (
              <section className="flow-field" data-testid="setup-start">
                <h2 className="flow-label">{t`When to start`}</h2>
                <div className="flow-pills" role="radiogroup" aria-label={t`When to start`}>
                  <button role="radio" aria-checked={!startOn && !pickingStart}
                    className={`flow-pill${!startOn && !pickingStart ? ' on' : ''}`}
                    onClick={() => { setStartOn(''); setPickingStart(false) }}>{t`As soon as I can`}</button>
                  {startChoices().map((d) => (
                    <button key={d} role="radio" aria-checked={startOn === d && !pickingStart}
                      className={`flow-pill${startOn === d && !pickingStart ? ' on' : ''}`}
                      onClick={() => { setStartOn(d); setPickingStart(false) }}>
                      {d === addDays(isoDay(), 1) ? t`Tomorrow` : fmtDay(d, { weekday: 'long', day: 'numeric', month: 'long' })}
                    </button>
                  ))}
                  <button role="radio" aria-checked={pickingStart}
                    className={`flow-pill${pickingStart ? ' on' : ''}`}
                    onClick={() => setPickingStart(true)}>{t`Another day`}</button>
                </div>
                {pickingStart && (
                  <label className="flow-num flow-date"><input type="date" aria-label={t`Start day`}
                    min={addDays(isoDay(), 1)} max={addDays(isoDay(), START_MAX_DAYS)}
                    value={startOn} onChange={(e) => setStartOn(e.target.value)} /></label>
                )}
              </section>
            )}
            {!mobility && q('split') && days >= 4 && (
              <section className="flow-field">
                <h2 className="flow-label">{t`How to split the week`}</h2>
                <div className="flow-seg stack" role="radiogroup" aria-label={q('split')!.text}>
                  {q('split')!.choices.map((c) => (
                    <button key={c.value} role="radio" aria-checked={splitPick === c.value}
                      className={splitPick === c.value ? 'on' : ''}
                      onClick={() => set('split', [c.value])}>{c.label}</button>
                  ))}
                </div>
                <p className="flow-hint">
                  {splitPick === 'ppl'
                    ? (days === 4 ? t`Legs twice a week, the rest once.` : t`Every muscle about twice a week.`)
                    : t`Upper-body and lower-body days: every muscle twice a week.`}
                </p>
              </section>
            )}
          </>
        )}

        {s.id === 'equipment' && q('kit') && (
          <>
            <div className="flow-tiles three" role="group" aria-label={title}>
              {q('kit')!.choices.map((c) => (
                <Tile key={c.value} icon={ICONS[c.value]} label={c.label.replace(/^An? /, '').replace(/^\w/, (x) => x.toUpperCase())}
                  on={get('kit').includes(c.value)} small onClick={() => toggle('kit', c.value, ['none'])} />
              ))}
            </div>
            {dumbbells && (
              <div className="flow-stepper">
                <div><b>{t`Heaviest dumbbell`}</b><small>{t`If you know it`}</small></div>
                <button aria-label={t`Lighter`} onClick={() => stepDumbbell(-1)}><Icon name="minus" size={18} /></button>
                <label className="flow-stepper-n">
                  <input inputMode="decimal" aria-label={t`Heaviest dumbbell in kg`} placeholder="—" value={dbKg}
                    onChange={digits(setDbKg)} /><span>kg</span>
                </label>
                <button aria-label={t`Heavier`} onClick={() => stepDumbbell(1)}><Icon name="plus" size={18} /></button>
              </div>
            )}
            {dbBad && <p className="error-text" role="alert">{t`That weight looks off.`}</p>}
          </>
        )}

        {s.id === 'care' && mobility && (
          <>
            <section className="flow-field">
              <BodySpots areas={SPOTS.map(([id, , name]) => ({ id, name: i18n._(name) }))} disabled={false}
                on={SPOTS.filter(([, a]) => areas.includes(a)).map(([id]) => id)}
                onTap={(id) => { const a = SPOTS.find(([v]) => v === id)![1]; setAreas((x) => (x.includes(a) ? x.filter((y) => y !== a) : [...x, a])) }} onAll={() => setAreas([])} />
            </section>
            {askLimits && (
              <section className="flow-field">
                <h2 className="flow-label">{q('routine_limits')!.text} <span>{t`Optional`}</span></h2>
                <div className="flow-pills" role="group" aria-label={q('routine_limits')!.text}>
                  {q('routine_limits')!.choices.map((c) => (
                    <button key={c.value} aria-pressed={get('routine_limits').includes(c.value)} className={`flow-pill${get('routine_limits').includes(c.value) ? ' on' : ''}`}
                      onClick={() => toggle('routine_limits', c.value, [])}>{c.label}</button>
                  ))}
                </div>
              </section>
            )}
            <section className="flow-field">
              <h2 className="flow-label">{t`Anything else I should know?`} <span>{t`Optional`}</span></h2>
              <textarea className="flow-text" rows={2} maxLength={1000} value={careText}
                aria-label={t`Anything else I should know?`} placeholder={t`What happened, what hurts, what your doctor said…`}
                onChange={(e) => setCareText(e.target.value)} />
            </section>
          </>
        )}

        {s.id === 'care' && !mobility && q('injuries') && (
          <>
            <div className="flow-list" role="radiogroup" aria-label={title}>
              <Option icon="okcircle" label={t`All good`} sub={t`Nothing to note`} on={get('injuries')[0] === 'none'}
                onClick={() => pickOne('injuries', 'none')} />
              <Option icon="bandage" label={t`Yes, something`} on={careYes} onClick={() => pickOne('injuries', 'explain')} />
            </div>
            {careYes && (
              <>
                <section className="flow-field">
                  <h2 className="flow-label">{t`Where?`}</h2>
                  <div className="flow-pills" role="group" aria-label={t`Where`}>
                    {AREAS.map(([a, label]) => (
                      <button key={a} aria-pressed={areas.includes(a)} className={`flow-pill${areas.includes(a) ? ' on' : ''}`}
                        onClick={() => setAreas((x) => (x.includes(a) ? x.filter((y) => y !== a) : [...x, a]))}>{i18n._(label)}</button>
                    ))}
                  </div>
                </section>
                <section className="flow-field">
                  <h2 className="flow-label">{t`Tell me more`} <span>{t`Optional`}</span></h2>
                  <textarea className="flow-text" rows={3} maxLength={1000} value={careText}
                    aria-label={t`Tell me more`} placeholder={t`What happened, what hurts, what your doctor said…`}
                    onChange={(e) => setCareText(e.target.value)} />
                </section>
              </>
            )}
          </>
        )}
      </div>

      <div className="flow-foot">
        {/* A tap already moves on here (tapping the chosen answer again does too). */}
        {!tapMovesOn && (
          <button className="btn primary block flow-next" disabled={!ready || busy}
            onClick={() => (last ? finish() : setAt(at + 1))}>
            {last ? t`Finish` : t`Continue`}
          </button>
        )}
        {at === 0 && onType && (
          <button className="flow-link small center" onClick={onType}>{t`Or tell the coach in your own words`}</button>
        )}
        {s.id === 'week' && !ready && days > 0 && get(minutesStep).length > 0 && (
          <p className="flow-hint center">{t`Pick ${days} days, or Any days work.`}</p>
        )}
      </div>
    </div>
  )
}

/** Setup has no tabs: Settings (language, account, Admin) stays one tap away. */
export function SettingsLink() {
  const { setTab } = useStore()
  return (
    <button className="flow-back" aria-label={t`Settings`} onClick={() => { setTab('settings'); window.scrollTo({ top: 0 }) }}>
      <Icon name="settings" size={18} />
    </button>
  )
}

function Tile({ icon, label, on, small, wide, role, onClick }: {
  icon?: string; label: string; on: boolean; small?: boolean; wide?: boolean; role?: 'radio'; onClick: () => void
}) {
  return (
    <button className={`flow-tile${on ? ' on' : ''}${small ? ' small' : ''}${wide ? ' wide' : ''}`} onClick={onClick}
      role={role} aria-checked={role ? on : undefined} aria-pressed={role ? undefined : on}>
      {on && <span className="flow-tick" aria-hidden="true"><Icon name="check" size={13} /></span>}
      <span className="flow-ic"><Icon name={icon ?? 'check'} size={22} /></span>
      <span className="flow-tile-label">{label}</span>
    </button>
  )
}

function Option({ icon, label, sub, on, onClick }: {
  icon?: string; label: string; sub?: string; on: boolean; onClick: () => void
}) {
  return (
    <button className={`flow-opt${on ? ' on' : ''}`} role="radio" aria-checked={on} onClick={onClick}>
      <span className="flow-ic"><Icon name={icon ?? 'check'} size={20} /></span>
      <span className="flow-opt-text"><b>{label}</b>{sub && <small>{sub}</small>}</span>
      <span className="flow-radio" aria-hidden="true" />
    </button>
  )
}
