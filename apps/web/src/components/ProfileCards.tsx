import { useEffect, useState } from 'react'
import { revealSoon } from '../lib/reveal'
import type { ReactNode } from 'react'
import { searchExercises } from '../api'
import type { CoachNote, ExerciseSuggestion, Ladder, ProfileField, ProfileOptions, RungInfo, StructuredProfile } from '../types'
import { ValueEditor } from './ValueEditor'
import { Sheet } from './ui/Sheet'
import { Icon } from './ui/Icon'
import { KnownWeightsSheet } from './KnownWeights'
import { useStore } from '../store'
import { creditLine } from '../lib/integrations'
import { t } from '@lingui/core/macro'
import { Trans } from '@lingui/react/macro'
import { intlLocale, weekdayName } from '../i18n'

/**
 * The Profile tab over the structured profile (DESIGN.md §5, §13). The overview is short:
 * quick questions (to confirm + not known yet), then one line per section. Each section
 * (goals and schedule, equipment, exercises, body, level, coaching style, what the coach
 * has learned) opens on its own screen. Every write is a declared trait
 * (POST /profile/traits on the field's trait key), so it wins over any inference.
 */

export type Save = (pairs: [string, unknown][], ok: string) => Promise<boolean>

interface Props {
  sp: StructuredProfile
  options: ProfileOptions
  /** Raw trait values the cards merge into (measured / declared capability maps). */
  measuredRungs: Record<string, RungInfo>
  declaredRungs: Record<string, RungInfo>
  offline: boolean
  busy: boolean
  save: Save
  notify: (msg: string) => void
  /** "Is this right?" rows for facts the coach picked up; they join the quick questions. */
  toConfirm: { rows: ReactNode; count: number }
  /** Facts no section shows, with where each came from ("What the coach has learned"). */
  otherFacts: ReactNode
  /** What the athlete said to keep in mind that no field holds, as plain facts. */
  notes: CoachNote[]
  onRemoveNote: (id: string) => void
  /** The section open on its own screen, or null for the overview. */
  section: string | null
  onOpen: (section: string) => void
}

// ------------------------------------------------------------------------------ vocab

const WEEKDAYS = ['Monday', 'Tuesday', 'Wednesday', 'Thursday', 'Friday', 'Saturday', 'Sunday']

const KIND_LABEL = (): Record<string, string> => ({
  barbell: t`Barbell`,
  dumbbell: t`Dumbbells`,
  machine: t`Machines`,
  cable: t`Cables`,
  kettlebell: t`Kettlebells`,
  'body only': t`Body weight`,
  'pull-up bar': t`Pull-up bar`,
  bench: t`Bench`,
  bands: t`Resistance bands`,
})
const PRESET_LABEL = (): Record<string, string> => ({
  full_gym: t`Full gym`,
  home_gym: t`Home gym`,
  dumbbells_only: t`Dumbbells only`,
  bands_home: t`Resistance bands`,
  bodyweight_only: t`Body weight only`,
  travel: t`Travel`,
  custom: t`Custom`,
})
const STYLE_DIALS = (): { key: 'push' | 'novelty' | 'explanation'; label: string }[] => [
  { key: 'push', label: t`How hard to push` },
  { key: 'novelty', label: t`New exercises` },
  { key: 'explanation', label: t`How much to explain` },
]
const LEVELS = ['low', 'moderate', 'high']
/** What each dial setting means for you, in your words (the server's meanings are
 *  written for the coach). */
const STYLE_HINT = (): Record<string, Record<string, string>> => ({
  push: {
    low: t`Stays well inside what you can do.`,
    moderate: t`Now and then, one exercise a step harder, and the coach says why.`,
    high: t`Pushes the edge of what you can do, always within safe limits.`,
  },
  novelty: {
    low: t`Sticks to exercises you know, and changes them only when needed.`,
    moderate: t`One or two new exercises every few weeks, each with a reason.`,
    high: t`Your exercises change from one workout to the next. Every few weeks, you also get up to three brand new ones.`,
  },
  explanation: {
    low: t`One plain line of why, only when it matters.`,
    moderate: t`A line or two of why, in plain words.`,
    high: t`The full reasoning, with the research when you ask for it.`,
  },
})

type Choice = { value: string | number; label: string }
type Editor =
  | { kind: 'choice'; choices: Choice[]; free?: 'text' | 'number'; unit?: string }
  | { kind: 'days' }
  | { kind: 'number'; unit?: string; min: number; max: number }
  | { kind: 'text'; placeholder?: string }
  | { kind: 'list'; placeholder?: string }

interface FieldDef {
  label: string
  editor: Editor
  unit?: string
}

/** How each editable field is labelled and answered. */
const FIELDS = (): Record<string, FieldDef> => ({
  'goals.primary': {
    label: t`Main goal`,
    editor: {
      kind: 'choice', free: 'text',
      choices: [
        { value: 'strength', label: t`Get stronger` },
        { value: 'hypertrophy', label: t`Build muscle` },
        { value: 'general fitness', label: t`Get fit and healthy` },
        { value: 'fat loss', label: t`Lose weight` },
      ],
    },
  },
  'goals.secondary': { label: t`Other goals`, editor: { kind: 'list' } },
  'goals.target_event': { label: t`Target event`, editor: { kind: 'text', placeholder: t`Half marathon in May` } },
  'schedule.days_per_week': {
    label: t`Days per week`,
    editor: { kind: 'choice', choices: [1, 2, 3, 4, 5, 6, 7].map((n) => ({ value: n, label: String(n) })) },
  },
  'schedule.training_days': { label: t`Training days`, editor: { kind: 'days' } },
  'schedule.session_minutes': {
    label: t`Workout length`,
    unit: t`min`,
    editor: {
      kind: 'choice', free: 'number', unit: t`min`,
      choices: [20, 30, 45, 60, 75, 90].map((n) => ({ value: n, label: t`${n} min` })),
    },
  },
  'schedule.training_time': {
    label: t`Usual time`,
    editor: {
      kind: 'choice',
      choices: [
        { value: 'early morning', label: t`Early morning` },
        { value: 'morning', label: t`Morning` },
        { value: 'lunchtime', label: t`Lunchtime` },
        { value: 'afternoon', label: t`Afternoon` },
        { value: 'evening', label: t`Evening` },
      ],
    },
  },
  'capabilities.experience_level': {
    label: t`Experience`,
    editor: {
      kind: 'choice',
      choices: [
        { value: 'beginner', label: t`Beginner` },
        { value: 'returning', label: t`Returning` },
        { value: 'intermediate', label: t`Intermediate` },
        { value: 'advanced', label: t`Advanced` },
      ],
    },
  },
  'body.age': { label: t`Age`, unit: t`yrs`, editor: { kind: 'number', unit: t`yrs`, min: 10, max: 100 } },
  'body.sex': {
    label: t`Sex`,
    // Only these three (first-user feedback, 2026-11-29); the API refuses anything else.
    editor: { kind: 'choice', choices: [{ value: 'male', label: t`Male` }, { value: 'female', label: t`Female` }, { value: 'unsaid', label: t`Prefer not to say` }] },
  },
  'body.body_mass_kg': { label: t`Body weight`, unit: 'kg', editor: { kind: 'number', unit: 'kg', min: 30, max: 250 } },
  'body.injuries': { label: t`Injuries`, editor: { kind: 'list', placeholder: t`left knee` } },
  'body.limitations': { label: t`Limitations`, editor: { kind: 'list', placeholder: t`no overhead pressing` } },
  'equipment.available': { label: t`Equipment`, editor: { kind: 'list' } },
})

// ---------------------------------------------------------------------------- helpers

/** A coaching-style setting's word ("low" -> "Low"). */
function levelWord(lv: string): string {
  return ({ low: t`Low`, moderate: t`Moderate`, high: t`High` } as Record<string, string>)[lv] ?? cap(lv)
}

/** An experience level as its choice reads ("intermediate" -> "Intermediate"). */
function levelLabel(value: string): string {
  const ed = FIELDS()['capabilities.experience_level'].editor
  return (ed.kind === 'choice' && ed.choices.find((c) => c.value === value)?.label) || cap(value)
}

function cap(s: string): string {
  return s ? s.charAt(0).toUpperCase() + s.slice(1) : s
}

function num(n: number): string {
  return Number.isInteger(n) ? String(n) : n.toFixed(1).replace(/\.0$/, '')
}

function fmt(value: unknown, unit?: string): string {
  if (value === null || value === undefined || value === '') return '—'
  if (typeof value === 'number') return unit ? `${num(value)} ${unit}` : num(value)
  if (typeof value === 'boolean') return value ? t`Yes` : t`No`
  if (Array.isArray(value)) return value.length ? value.map((v) => fmt(v)).join(', ') : t`None`
  if (typeof value === 'object') {
    return Object.entries(value as Record<string, unknown>)
      .map(([k, v]) => `${cap(k.replace(/_/g, ' '))} ${fmt(v)}`)
      .join(' · ')
  }
  return cap(String(value))
}

/** "18:00-19:30" in the reader's own clock ("6:00 – 7:30 PM", "18:00 – 19:30"). */
function timeRange(range: string): string {
  const m = /^(\d{2}):(\d{2})-(\d{2}):(\d{2})$/.exec(range)
  if (!m) return range
  const at = (h: string, min: string) => new Date(2000, 0, 1, Number(h), Number(min))
  const f = new Intl.DateTimeFormat(intlLocale(), { hour: 'numeric', minute: '2-digit' })
  return f.formatRange(at(m[1], m[2]), at(m[3], m[4]))
}

/** The usual training time learned from their workouts, weekdays and weekends apart. */
export function usualTime(value: unknown): string | null {
  if (!value || typeof value !== 'object' || Array.isArray(value)) return null
  const v = value as { weekdays?: string; weekend?: string }
  const parts = [
    v.weekdays ? t`Weekdays ${timeRange(v.weekdays)}` : '',
    v.weekend ? t`Weekends ${timeRange(v.weekend)}` : '',
  ].filter(Boolean)
  return parts.length ? parts.join('\n') : null
}

function fieldAt(sp: StructuredProfile, path: string): ProfileField | undefined {
  const [cat, name] = path.split('.')
  const group = (sp as unknown as Record<string, Record<string, ProfileField>>)[cat]
  return group?.[name]
}

function list(f: ProfileField | undefined): string[] {
  return Array.isArray(f?.value) ? (f!.value as unknown[]).map(String) : []
}

function same(a: string[], b: string[]): boolean {
  return a.length === b.length && a.every((x) => b.includes(x))
}

function Card({ title, children, extra, id }: { title?: string; children: ReactNode; extra?: ReactNode; id?: string }) {
  return (
    <section className="card" id={id}>
      {title && <div className="card-head"><h3>{title}</h3>{extra}</div>}
      {children}
    </section>
  )
}

/** One label / value row; tappable when the field has a trait key to write to. */
function FieldRow({ label, field, unit, onTap, sub }: {
  label: string; field: ProfileField | undefined; unit?: string; onTap?: () => void; sub?: string
}) {
  const known = !!field && field.source !== 'unknown'
  const body = (
    <>
      <span className="trait-label">{label}</span>
      <span className="trait-value">
        {known ? fmt(field!.value, unit) : onTap ? <span className="trait-add"><Trans>Add</Trans></span> : <span className="dim"><Trans>Not known yet</Trans></span>}
        {onTap && <Icon name="chevron" size={16} />}
      </span>
    </>
  )
  return (
    <div className="trait-row">
      {onTap ? <button className="trait-main" onClick={onTap}>{body}</button> : <div className="trait-main">{body}</div>}
      {sub && <p className="provenance">{sub}</p>}
    </div>
  )
}

// ------------------------------------------------------------------------------ cards

/** The profile's sections, in the order people change them most. Each opens on its own
 *  screen (/profile/<id>); the overview shows one line per section. */
const SECTION_IDS = ['training', 'equipment', 'exercises', 'body', 'level', 'style', 'learned'] as const

export type SectionId = (typeof SECTION_IDS)[number]

const SECTIONS = (): { id: SectionId; title: string }[] => [
  { id: 'training', title: t`Goals and schedule` },
  { id: 'equipment', title: t`Equipment` },
  { id: 'exercises', title: t`Exercises` },
  { id: 'body', title: t`Body and health` },
  { id: 'level', title: t`Level` },
  { id: 'style', title: t`Coaching style` },
  { id: 'learned', title: t`What the coach has learned` },
]

export function sectionTitle(id: string): string | null {
  return SECTIONS().find((s) => s.id === id)?.title ?? null
}

const DAY_SHORT = (d: string) => weekdayName(d, 'short')

/** How many movements the athlete has a level for (from their workouts or their pick). */
function movementCount(sp: StructuredProfile, options: ProfileOptions): { set: number; total: number } {
  const rungs = (sp.capabilities.rungs?.value ?? {}) as Record<string, RungInfo>
  return { set: options.ladders.filter((l) => rungs[l.key]).length, total: options.ladders.length }
}

/** "Not now" on the overview's movements card, remembered on this device only. */
const NUDGE_KEY = 'alpeak.movesNudgeHidden'
function readFlag(key: string): boolean {
  try { return localStorage.getItem(key) === '1' } catch { return false }
}
function writeFlag(key: string): void {
  try { localStorage.setItem(key, '1') } catch { /* private mode */ }
}

/** The overview's one line for a section: the values that matter, no field names. */
function summary(id: SectionId, sp: StructuredProfile, options: ProfileOptions): string {
  const known = (f: ProfileField | undefined) => !!f && f.source !== 'unknown' && f.value !== null && f.value !== ''
  switch (id) {
    case 'training': {
      const g = sp.goals.primary
      const s = sp.schedule
      const days = list(s.training_days)
      const parts = [
        known(g) ? fmt(g.value) : '',
        days.length ? days.map(DAY_SHORT).join(', ') : known(s.days_per_week) ? t`${fmt(s.days_per_week.value)} days a week` : '',
        known(s.session_minutes) ? fmt(s.session_minutes.value, t`min`) : '',
      ].filter(Boolean)
      return parts.join(' · ') || t`Not set yet`
    }
    case 'equipment': {
      const eq = sp.equipment
      const preset = eq.preset.value
      const base = preset && preset !== 'custom'
        ? PRESET_LABEL()[preset] ?? cap(preset)
        : eq.available.source !== 'unknown'
          ? list(eq.available).map((k) => KIND_LABEL()[k] ?? cap(k)).join(', ')
          : ''
      const extra = gearSummary(list(eq.preferred), list(eq.never)).toLowerCase()
      return [base, extra].filter(Boolean).join(' · ') || t`Not set yet`
    }
    case 'exercises': {
      const liked = list(sp.exercises.liked)
      const off = [...list(sp.exercises.disliked), ...list(sp.exercises.never)]
      const parts = [
        liked.length ? t`Likes ${liked.join(', ')}` : '',
        off.length ? t`Avoids ${off.join(', ')}` : '',
      ].filter(Boolean)
      return parts.join(' · ') || t`No favourites yet`
    }
    case 'body': {
      const hurts = [...list(sp.body.injuries), ...list(sp.body.limitations)]
      const sore = sp.body.soreness.source !== 'unknown' ? t`Sore right now` : ''
      return [hurts.length ? hurts.map(cap).join(', ') : sp.body.injuries.source !== 'unknown' ? t`No injuries` : '', sore]
        .filter(Boolean).join(' · ') || t`No injuries noted`
    }
    case 'level': {
      const lvl = sp.capabilities.experience_level
      const { set, total } = movementCount(sp, options)
      const moves = !total ? '' : set ? t`${set} of ${total} movements set` : t`Say what you can do`
      return [known(lvl) ? levelLabel(String(lvl.value)) : '', moves].filter(Boolean).join(' · ') || t`Not set yet`
    }
    case 'style': {
      const s = sp.coaching_style
      const words = [
        s.push.value === 'high' ? t`Pushes hard` : s.push.value === 'low' ? t`Easy pace` : '',
        s.novelty.value === 'high' ? t`Lots of variety` : s.novelty.value === 'low' ? t`Familiar exercises` : '',
        s.explanation.value === 'high' ? t`Full explanations` : s.explanation.value === 'low' ? t`Short explanations` : '',
      ].filter(Boolean)
      return words.join(' · ') || t`Balanced`
    }
    case 'learned':
      return t`From your workouts, health data and chats`
  }
}

export function ProfileCards(props: Props) {
  const { sp, options, offline, busy, save, notify, toConfirm, otherFacts, notes, onRemoveNote, section, onOpen } = props
  const [editing, setEditing] = useState<string | null>(null)
  const [exerciseTier, setExerciseTier] = useState<Tier | null>(null)
  const [ladder, setLadder] = useState<Ladder | null>(null)
  // Going through the movements one after another: the keys still to show, current first.
  const [queue, setQueue] = useState<string[]>([])
  const [hideNudge, setHideNudge] = useState(() => readFlag(NUDGE_KEY))
  const [weights, setWeights] = useState(false)
  const { plan, integrations } = useStore()

  const edit = (path: string) => (offline || !fieldAt(sp, path)?.trait_key ? undefined : () => setEditing(path))
  const row = (path: string, sub?: string) => {
    const def = FIELDS()[path]
    const field = fieldAt(sp, path)
    // A choice shows its own label ("Prefer not to say"), not the stored value.
    const pick = def.editor?.kind === 'choice' && field && typeof field.value === 'string'
      ? def.editor.choices.find((c) => c.value === field.value) : undefined
    const learned = path === 'schedule.training_time' ? usualTime(field?.value) : null
    const shown = pick && field ? { ...field, value: pick.label } : learned && field ? { ...field, value: learned } : field
    return <FieldRow key={path} label={def.label} unit={def.unit} field={shown} onTap={edit(path)} sub={sub} />
  }
  const saveField = async (path: string, value: unknown) => {
    const key = fieldAt(sp, path)?.trait_key
    if (!key) return
    if (await save([[key, value]], t`Saved`)) setEditing(null)
  }

  // Level
  const rungs = (sp.capabilities.rungs?.value ?? {}) as Record<string, RungInfo>
  const unknownLadders = options.ladders.filter((l) => !rungs[l.key])
  const setCount = options.ladders.length - unknownLadders.length
  const startMovements = () => {
    const keys = unknownLadders.map((l) => l.key)
    if (!keys.length) return
    setQueue(keys)
    setLadder(unknownLadders[0])
  }
  // After a save or a skip: the next movement of a run, or the end of it.
  const nextInQueue = (done: string) => {
    const rest = queue.filter((k) => k !== done)
    setQueue(rest)
    setLadder(options.ladders.find((l) => l.key === rest[0]) ?? null)
  }
  const strength = sp.capabilities.strength.value ?? {}

  const credit = creditLine(integrations)
  const recoveryRows = (['hrv_baseline_ms', 'rhr_baseline_bpm', 'sleep_baseline_hours', 'readiness', 'life_load'] as const)
    .filter((k) => sp.recovery[k].source !== 'unknown')
  const historyRows = (['sessions_per_week', 'weekly_sets_by_pattern', 'undertrained_patterns', 'consistency', 'activity_mix', 'endurance', 'races', 'lifetime'] as const)
    .filter((k) => sp.history[k].source !== 'unknown')
  const knowWell = list(sp.exercises.comfort_zone)
  const strengthRows = Object.entries(strength)

  const quickCount = sp.unknown.length + toConfirm.count

  const overview = (
    <>
      {quickCount > 0 && (
        <Card title={t`Quick questions`} extra={<span className="pill warn">{quickCount}</span>}>
          <div className="trait-rows">
            {toConfirm.rows}
            {sp.unknown.map((path) => (
              <UnknownRow
                key={path}
                path={path}
                options={options}
                disabled={busy || offline}
                onAnswer={(key, value) => void save([[key, value]], t`Saved`)}
                onMore={() => setEditing(path)}
                traitKey={fieldAt(sp, path)?.trait_key ?? null}
              />
            ))}
          </div>
        </Card>
      )}
      {plan && setCount === 0 && options.ladders.length > 0 && !hideNudge && !offline && (
        <section className="card moves-nudge" aria-labelledby="moves-nudge-title">
          <h3 id="moves-nudge-title"><Trans>What can you already do?</Trans></h3>
          <p className="muted"><Trans>Pick the hardest push-up, pull-up or squat you can do, so your workouts start at the right step.</Trans></p>
          <div className="row-split">
            <button className="btn ghost small" onClick={() => { writeFlag(NUDGE_KEY); setHideNudge(true) }}><Trans>Not now</Trans></button>
            <button className="btn primary small" onClick={() => { onOpen('level'); startMovements() }}><Trans>Start</Trans></button>
          </div>
        </section>
      )}
      <nav className="card section-list" aria-label={t`Profile`}>
        {SECTIONS().map((s) => (
          <button key={s.id} className="section-row" onClick={() => onOpen(s.id)}>
            <span className="grow">
              <span className="section-title">{s.title}</span>
              <span className="section-sum">{summary(s.id, sp, options)}</span>
            </span>
            <Icon name="chevron" size={16} />
          </button>
        ))}
      </nav>
    </>
  )

  let body: ReactNode
  switch (section as SectionId | null) {
    case 'training':
      body = (
        <>
        <Card>
          <div className="trait-rows">
            {row('goals.primary')}
            {row('goals.secondary')}
            {row('goals.target_event')}
            {row('schedule.days_per_week')}
            {row('schedule.training_days')}
            {row('schedule.session_minutes')}
            {sp.schedule.training_time && row('schedule.training_time')}
          </div>
        </Card>
        {notes.length > 0 && (
          <Card title={t`Keep in mind`}>
            <div className="trait-rows">
              {notes.map((n) => (
                <div className="trait-row" key={n.id}>
                  <div className="trait-main"><span className="trait-label">{n.text}</span></div>
                  {!offline && (
                    <button className="btn small ghost" disabled={busy} onClick={() => onRemoveNote(n.id)}>
                      <Trans>Remove</Trans>
                    </button>
                  )}
                </div>
              ))}
            </div>
            <p className="hint"><Trans>Your plan and your coach use these. Remove one that's no longer true.</Trans></p>
          </Card>
        )}
        </>
      )
      break
    case 'equipment':
      body = <EquipmentCard sp={sp} options={options} disabled={busy || offline} save={save} notify={notify} />
      break
    case 'exercises':
      body = (
        <Card>
          <div className="tiers">
            {TIERS().map((tier) => (
              <TierList
                key={tier.key}
                tier={tier}
                items={list(sp.exercises[tier.path])}
                disabled={busy || offline}
                onAdd={() => setExerciseTier(tier)}
                onRemove={(name) => void save([[tier.key, list(sp.exercises[tier.path]).filter((n) => n !== name)]], t`Removed`)}
              />
            ))}
          </div>
        </Card>
      )
      break
    case 'body':
      body = (
        <Card>
          <div className="trait-rows">
            {row('body.injuries')}
            {row('body.limitations')}
            {sp.body.soreness.source !== 'unknown' && (
              <FieldRow label={t`Sore right now`} field={sp.body.soreness} sub={t`Clears after 4 days, or as soon as you say it's fine.`} />
            )}
            {row('body.age')}
            {row('body.sex')}
            {row('body.body_mass_kg')}
          </div>
        </Card>
      )
      break
    case 'level':
      body = (
        <>
        <Card>
          <div className="trait-rows">
            {row('capabilities.experience_level')}
          </div>
          {plan && (
            <button className="why-link" disabled={offline} onClick={() => setWeights(true)}><Trans>Set starting weights</Trans></button>
          )}
          {weights && <KnownWeightsSheet onClose={() => setWeights(false)} />}
        </Card>
        <Card title={t`What you can do`} extra={<span className="pill">{t`${setCount} of ${options.ladders.length}`}</span>}>
          <p className="muted moves-intro">
            <Trans>Pick the hardest version you can do of each, so your workouts start at the right step.</Trans>
          </p>
          <div className="trait-rows">
            {options.ladders.map((l) => (
              <RungRow key={l.key} ladder={l} info={rungs[l.key]} onTap={offline ? undefined : () => { setQueue([]); setLadder(l) }} />
            ))}
          </div>
        </Card>
        </>
      )
      break
    case 'style':
      body = (
        <Card>
          <div className="dials">
            {STYLE_DIALS().map((d) => {
              const f = sp.coaching_style[d.key]
              const level = f.value ?? 'moderate'
              return (
                <div className="dial" key={d.key}>
                  <div className="tier-head">
                    <span className="tier-title">{d.label}</span>
                  </div>
                  <div className="seg" role="radiogroup" aria-label={d.label}>
                    {LEVELS.map((lv) => (
                      <button
                        key={lv}
                        role="radio"
                        aria-checked={level === lv}
                        className={level === lv ? 'on' : ''}
                        disabled={busy || offline || (level === lv && f.source === 'declared')}
                        onClick={() => f.trait_key && void save([[f.trait_key, lv]], t`Saved`)}
                      >
                        {levelWord(lv)}
                      </button>
                    ))}
                  </div>
                  <p className="hint">{STYLE_HINT()[d.key]?.[level] ?? options.style_meaning[d.key]?.[level] ?? ''}</p>
                </div>
              )
            })}
          </div>
        </Card>
      )
      break
    case 'learned':
      body = (
        <>
          {strengthRows.length > 0 && (
            <Card title={t`Your estimated bests`}>
              <div className="trait-rows">
                {strengthRows.map(([pattern, kg]) => (
                  <FieldRow
                    key={pattern}
                    label={cap(pattern.replace(/_/g, ' '))}
                    field={{ value: kg, source: 'measured', trait_key: null, confidence: null }}
                    unit="kg"
                  />
                ))}
              </div>
            </Card>
          )}
          <Card title={t`Exercises you know well`}>
            <div className="tag-list">
              {knowWell.length
                ? knowWell.map((n) => <span key={n} className="tag-chip static">{n}</span>)
                : <span className="dim"><Trans>Fills in as you log workouts</Trans></span>}
            </div>
            <p className="hint"><Trans>The coach tells you when a pick is new to you.</Trans></p>
          </Card>
          {recoveryRows.length > 0 && (
            <Card title={t`Recovery`}>
              <div className="trait-rows">
                {recoveryRows.map((k) => (
                  <FieldRow key={k} label={RECOVERY_LABEL()[k]} field={sp.recovery[k]} unit={RECOVERY_UNIT()[k]} />
                ))}
              </div>
              {credit && <p className="hint credit">{credit}</p>}
            </Card>
          )}
          {historyRows.length > 0 && (
            <Card title={t`Training history`}>
              <div className="trait-rows">
                {historyRows.map((k) => (
                  <FieldRow key={k} label={HISTORY_LABEL()[k]} field={sp.history[k]} />
                ))}
              </div>
            </Card>
          )}
          <Card title={t`Other details`}>{otherFacts}</Card>
        </>
      )
      break
    default:
      body = overview
  }

  return (
    <>
      {body}

      {editing && FIELDS()[editing] && (
        <FieldSheet
          def={FIELDS()[editing]}
          field={fieldAt(sp, editing)}
          busy={busy}
          onClose={() => setEditing(null)}
          onSave={(v) => void saveField(editing, v)}
        />
      )}
      {exerciseTier && (
        <ExerciseSheet
          tier={exerciseTier}
          busy={busy}
          onClose={() => setExerciseTier(null)}
          onPick={async (name) => {
            // One exercise lives in one tier: adding it here takes it out of the others.
            const pairs: [string, unknown][] = []
            for (const tier of TIERS()) {
              const cur = list(sp.exercises[tier.path])
              const without = cur.filter((n) => n.toLowerCase() !== name.toLowerCase())
              if (tier.key === exerciseTier.key) pairs.push([tier.key, [...without, name]])
              else if (without.length !== cur.length) pairs.push([tier.key, without])
            }
            if (await save(pairs, t`Added`)) setExerciseTier(null)
          }}
        />
      )}
      {ladder && (
        <RungSheet
          key={ladder.key}
          ladder={ladder}
          left={queue.length ? queue.length - 1 : undefined}
          info={rungs[ladder.key]}
          measured={props.measuredRungs[ladder.key]}
          declared={!!props.declaredRungs[ladder.key]}
          busy={busy}
          onClose={() => { setQueue([]); setLadder(null) }}
          onSkip={queue.length ? () => nextInQueue(ladder.key) : undefined}
          onSave={async (rung, reps) => {
            const next = { ...props.declaredRungs, [ladder.key]: { rung, ...(reps ? { reps } : {}) } }
            if (await save([['declared_capabilities', next]], t`Saved`)) nextInQueue(ladder.key)
          }}
          onUseData={async () => {
            const next = { ...props.declaredRungs }
            delete next[ladder.key]
            if (await save([['declared_capabilities', next]], t`Going by your workouts`)) setLadder(null)
          }}
        />
      )}
    </>
  )
}

const RECOVERY_LABEL = (): Record<string, string> => ({
  hrv_baseline_ms: t`HRV baseline`,
  rhr_baseline_bpm: t`Resting HR`,
  sleep_baseline_hours: t`Sleep`,
  readiness: t`Readiness`,
  life_load: t`Life load`,
})
const RECOVERY_UNIT = (): Record<string, string> => ({ hrv_baseline_ms: t`ms`, rhr_baseline_bpm: t`bpm`, sleep_baseline_hours: t`h` })
const HISTORY_LABEL = (): Record<string, string> => ({
  sessions_per_week: t`Workouts per week`,
  weekly_sets_by_pattern: t`Weekly sets by movement`,
  undertrained_patterns: t`Barely trained`,
  consistency: t`Consistency`,
  activity_mix: t`Activity mix`,
  endurance: t`Endurance`,
  races: t`Races`,
  lifetime: t`Background`,
})

// -------------------------------------------------------------------- not known yet

function UnknownRow({ path, options, disabled, traitKey, onAnswer, onMore }: {
  path: string; options: ProfileOptions; disabled: boolean; traitKey: string | null
  onAnswer: (key: string, value: unknown) => void; onMore: () => void
}) {
  const def = FIELDS()[path]
  if (!def || !traitKey) return null
  let chips: { label: string; key: string; value: unknown }[] | null = null
  if (path === 'equipment.available') {
    chips = Object.keys(options.equipment_presets).map((p) => ({ label: PRESET_LABEL()[p] ?? p, key: 'equipment_preset', value: p }))
  } else if (def.editor.kind === 'choice' && def.editor.choices.length <= 7) {
    chips = def.editor.choices.map((c) => ({ label: c.label, key: traitKey, value: c.value }))
  }
  return (
    <div className="trait-row unknown-row">
      <button className="trait-main" disabled={disabled} onClick={onMore}>
        <span className="trait-label">{def.label}</span>
        {!chips && <span className="trait-value link"><Trans>Answer</Trans></span>}
      </button>
      {chips && (
        <div className="chip-wrap">
          {chips.map((c) => (
            <button key={c.label} className="chip wide" disabled={disabled} onClick={() => onAnswer(c.key, c.value)}>{c.label}</button>
          ))}
        </div>
      )}
    </div>
  )
}

// ------------------------------------------------------------------------ equipment

type GearTier = 'prefer' | 'have' | 'never' | 'none'

/** Body weight is always there: it can be preferred or ruled out, never "not had". */
const ALWAYS_HAD = 'body only'

function EquipmentCard({ sp, options, disabled, save, notify }: {
  sp: StructuredProfile; options: ProfileOptions; disabled: boolean; save: Save; notify: (msg: string) => void
}) {
  const eq = sp.equipment
  const availableKnown = eq.available.source !== 'unknown'
  const available = list(eq.available)
  const preferred = list(eq.preferred)
  const never = list(eq.never)
  const preset = eq.preset.value
  // On its own screen each kind shows straight away; "Fine-tune" folds them away.
  const [fineTune, setFineTune] = useState(true)

  const tierOf = (kind: string): GearTier =>
    never.includes(kind) ? 'never' : preferred.includes(kind) ? 'prefer' : available.includes(kind) ? 'have' : 'none'

  function setTier(kind: string, tier: GearTier) {
    const nextAvail = available.filter((k) => k !== kind)
    if (tier === 'prefer' || tier === 'have' || (kind === ALWAYS_HAD && tier === 'none' && availableKnown)) nextAvail.push(kind)
    const nextPref = preferred.filter((k) => k !== kind)
    if (tier === 'prefer') nextPref.push(kind)
    const nextNever = never.filter((k) => k !== kind)
    if (tier === 'never') nextNever.push(kind)
    const pairs: [string, unknown][] = []
    // An unknown "available" stays unknown when only the never / prefer tiers change.
    if (!same(nextAvail, available) && (availableKnown || tier === 'have' || tier === 'prefer')) {
      if (!nextAvail.length) {
        notify(t`Keep at least one kind of equipment`)
        return
      }
      pairs.push(['equipment_access', nextAvail])
    }
    if (!same(nextPref, preferred)) pairs.push(['preferred_equipment', nextPref])
    if (!same(nextNever, never)) pairs.push(['never_equipment', nextNever])
    if (pairs.length) void save(pairs, t`Saved`)
  }

  return (
    <Card id="equipment-card">
      <div className="chip-wrap preset-chips" role="radiogroup" aria-label={t`Where you train`}>
        {[...Object.keys(options.equipment_presets), ...(preset === 'custom' ? ['custom'] : [])].map((p) => (
          <button
            key={p}
            role="radio"
            aria-checked={preset === p}
            className={`chip wide ${preset === p ? 'on' : ''}`}
            disabled={disabled || p === 'custom'}
            onClick={() => void save([['equipment_preset', p]], t`Saved`)}
          >
            {PRESET_LABEL()[p] ?? p}
          </button>
        ))}
      </div>
      {!availableKnown && <p className="hint"><Trans>Pick where you train first, then fine-tune each kind below.</Trans></p>}
      {availableKnown && (
        <button className="fine-tune" onClick={(e) => { if (!fineTune) revealSoon(e.currentTarget.closest('.card')); setFineTune(!fineTune) }} aria-expanded={fineTune}>
          <span className="grow"><Trans>Fine-tune</Trans></span>
          <span className="muted small-text">{gearSummary(preferred, never)}</span>
          <Icon name="down" size={16} className={fineTune ? 'flip' : ''} />
        </button>
      )}
      {fineTune && (
        <>
          <p className="hint"><Trans>The coach picks what you prefer first, and never what you mark Never. Tap again to clear.</Trans></p>
          <div className="gear-rows">
            {options.equipment_kinds.map((kind) => {
              const cur = tierOf(kind)
              return (
                <div className="gear-row" key={kind}>
                  <span className="trait-label">{KIND_LABEL()[kind] ?? cap(kind)}</span>
                  <div className="seg small" role="radiogroup" aria-label={KIND_LABEL()[kind] ?? kind}>
                    {(kind === ALWAYS_HAD ? (['prefer', 'never'] as const) : (['prefer', 'have', 'never'] as const)).map((tier) => (
                      <button
                        key={tier}
                        role="radio"
                        aria-checked={cur === tier}
                        className={`${cur === tier ? 'on' : ''} ${tier === 'never' ? 'neg' : ''}`}
                        disabled={disabled}
                        onClick={() => setTier(kind, cur === tier ? 'none' : tier)}
                      >
                        {tier === 'prefer' ? t`Prefer` : tier === 'have' ? t`Have` : t`Never`}
                      </button>
                    ))}
                  </div>
                </div>
              )
            })}
          </div>
        </>
      )}
    </Card>
  )
}

/** The collapsed "Fine-tune" line: what differs from a plain "have it". */
function gearSummary(preferred: string[], never: string[]): string {
  const name = (k: string) => (KIND_LABEL()[k] ?? k).toLowerCase()
  const parts: string[] = []
  if (preferred.length) parts.push(t`Prefer ${preferred.map(name).join(', ')}`)
  if (never.length) parts.push(t`Never ${never.map(name).join(', ')}`)
  return parts.join(' · ')
}

// ------------------------------------------------------------------------ exercises

interface Tier {
  key: string
  path: 'liked' | 'disliked' | 'never'
  title: string
  hint: string
  /** "Add to liked": the sheet's title and the button's label. */
  addTo: string
}

const TIERS = (): Tier[] => [
  { key: 'liked_exercises', path: 'liked', title: t`Liked`, hint: t`Picked first when they fit.`, addTo: t`Add to liked` },
  { key: 'avoided_exercises', path: 'disliked', title: t`Disliked`, hint: t`Left out unless you ask for them.`, addTo: t`Add to disliked` },
  { key: 'never_exercises', path: 'never', title: t`Never`, hint: t`Never given, even if you ask. "Squat" rules out every squat.`, addTo: t`Add to never` },
]

function TierList({ tier, items, disabled, onAdd, onRemove }: {
  tier: Tier; items: string[]; disabled: boolean; onAdd: () => void; onRemove: (name: string) => void
}) {
  return (
    <div className="tier">
      <div className="tier-head">
        <span className="tier-title">{tier.title}</span>
        <button className="link" disabled={disabled} onClick={onAdd} aria-label={tier.addTo}><Trans>Add</Trans></button>
      </div>
      <p className="hint">{tier.hint}</p>
      <div className="tag-list">
        {items.length === 0 && <span className="dim"><Trans>None</Trans></span>}
        {items.map((n) => (
          <span key={n} className={`tag-chip ${tier.path === 'never' ? 'neg' : ''}`}>
            {n}
            <button disabled={disabled} onClick={() => onRemove(n)} aria-label={t`Remove ${n}`}>
              <Icon name="close" size={14} />
            </button>
          </span>
        ))}
      </div>
    </div>
  )
}

function ExerciseSheet({ tier, busy, onClose, onPick }: {
  tier: Tier; busy: boolean; onClose: () => void; onPick: (name: string) => void
}) {
  const [q, setQ] = useState('')
  const [hits, setHits] = useState<ExerciseSuggestion[]>([])
  useEffect(() => {
    const text = q.trim()
    if (text.length < 2) {
      setHits([])
      return
    }
    let live = true
    const timer = setTimeout(() => {
      searchExercises(text).then((r) => live && setHits(r)).catch(() => live && setHits([]))
    }, 200)
    return () => {
      live = false
      clearTimeout(timer)
    }
  }, [q])
  const typed = q.trim()
  return (
    <Sheet title={tier.addTo} onClose={onClose}>
      <label className="field">
        <span><Trans>Exercise or movement</Trans></span>
        <input value={q} onChange={(e) => setQ(e.target.value)} placeholder={tier.path === 'never' ? t`burpees` : t`goblet squat`} autoFocus />
      </label>
      <div className="action-list">
        {typed && (
          <button className="action-row" disabled={busy} onClick={() => onPick(typed)}>
            <Trans>Add “{typed}”</Trans>
          </button>
        )}
        {hits.filter((h) => h.name.toLowerCase() !== typed.toLowerCase()).map((h) => (
          <button key={h.id} className="action-row" disabled={busy} onClick={() => onPick(h.name)}>
            {h.name}
            {h.equipment && <span className="dim"> · {h.equipment}</span>}
          </button>
        ))}
      </div>
    </Sheet>
  )
}

// --------------------------------------------------------------------- capabilities

function trendWord(trend: string | undefined): string {
  if (trend === 'up') return t`getting better`
  if (trend === 'down') return t`slipping lately`
  if (trend === 'flat') return t`holding steady`
  return ''
}

function rungDetail(info: RungInfo): string {
  const parts: string[] = []
  if (info.best_reps) parts.push(t`best ${info.best_reps} reps`)
  else if (info.reps) parts.push(t`${info.reps} reps`)
  if (info.best_e1rm_kg) parts.push(t`best about ${num(info.best_e1rm_kg)} kg`)
  const trend = trendWord(info.trend)
  if (trend) parts.push(trend)
  if (info.source === 'measured' && info.recent === false) parts.push(t`not done lately`)
  return parts.join(' · ')
}

const ladderTitle = (l: Ladder) => l.title || cap(l.label)

/** One movement on the Level screen: its everyday name, what it covers (easiest to
 *  hardest version) until there is a level, and the athlete's level on it, or "Pick". */
function RungRow({ ladder, info, onTap }: { ladder: Ladder; info?: RungInfo; onTap?: () => void }) {
  const name = info ? ladder.rung_names[info.rung] ?? info.rung_name ?? '' : ''
  const first = cap(ladder.rung_names[0])
  const last = ladder.rung_names[ladder.rung_names.length - 1]
  const detail = info ? rungDetail(info) : t`${first} to ${last}`
  const body = (
    <>
      <span className="trait-label rung-label">
        {ladderTitle(ladder)}
        {detail && <small>{detail}</small>}
      </span>
      <span className="trait-value">
        {info ? (
          <span className="rung-value">
            {cap(name)}
            <small className="muted num"><Trans>step {info.rung + 1} of {ladder.rung_names.length}</Trans></small>
          </span>
        ) : (
          <span className="rung-pick"><Trans>Pick</Trans></span>
        )}
        {onTap && <Icon name="chevron" size={16} />}
      </span>
    </>
  )
  return (
    <div className="trait-row">
      {onTap ? <button className="trait-main" onClick={onTap}>{body}</button> : <div className="trait-main">{body}</div>}
    </div>
  )
}

function RungSheet({ ladder, info, measured, declared, busy, left, onClose, onSave, onSkip, onUseData }: {
  ladder: Ladder; info?: RungInfo; measured?: RungInfo; declared: boolean; busy: boolean
  /** In a run through the movements: how many come after this one. */
  left?: number
  onClose: () => void; onSave: (rung: number, reps: number | null) => void; onSkip?: () => void; onUseData: () => void
}) {
  const [rung, setRung] = useState<number | null>(info?.rung ?? null)
  const [reps, setReps] = useState(info?.reps ? String(info.reps) : '')
  const repsNum = reps.trim() ? Number(reps) : null
  const repsOk = repsNum === null || (Number.isInteger(repsNum) && repsNum > 0 && repsNum < 200)
  const title = ladderTitle(ladder)
  return (
    <Sheet
      title={title}
      onClose={onClose}
      footer={
        <div className="row-split">
          {onSkip ? (
            <button className="btn ghost" disabled={busy} onClick={onSkip}>{left ? t`Skip` : t`Skip and finish`}</button>
          ) : declared && measured ? (
            <button className="btn ghost" disabled={busy} onClick={onUseData}><Trans>Go by my workouts</Trans></button>
          ) : declared ? (
            <button className="btn ghost" disabled={busy} onClick={onUseData}><Trans>Clear</Trans></button>
          ) : <span />}
          <button
            className="btn primary"
            disabled={busy || rung === null || !repsOk}
            onClick={() => rung !== null && onSave(rung, repsNum)}
          >
            {left ? t`Save and next` : t`Save`}
          </button>
        </div>
      }
    >
      <p className="hint"><Trans>The hardest one you can do with good form.</Trans></p>
      <div className="rung-list" role="radiogroup" aria-label={t`${title}: hardest you can do`}>
        {ladder.rung_names.map((name, i) => (
          <button
            key={name}
            role="radio"
            aria-checked={rung === i}
            className={`rung ${rung === i ? 'on' : ''}`}
            onClick={() => setRung(i)}
          >
            <span className="rung-n num">{i + 1}</span>
            <span className="grow">{cap(name)}</span>
            {measured?.rung === i && <span className="tag src-measured"><Trans>Your workouts</Trans></span>}
            {info?.rung === i && info.source === 'declared' && <span className="tag src-declared"><Trans>Your pick</Trans></span>}
          </button>
        ))}
      </div>
      {ladder.reps_based && (
        <label className="field rung-reps">
          <span><Trans>How many in a row can you do? (optional)</Trans></span>
          <input inputMode="numeric" value={reps} onChange={(e) => setReps(e.target.value.replace(/[^0-9]/g, ''))} placeholder="8" />
        </label>
      )}
      {measured && (
        <p className="provenance">
          <Trans>Your workouts show {ladder.rung_names[measured.rung] ?? measured.rung_name}</Trans>
          {rungDetail(measured) ? ` (${rungDetail(measured)})` : ''}. <Trans>What you pick here comes first.</Trans>
        </p>
      )}
    </Sheet>
  )
}

// ------------------------------------------------------------------- field editors

function FieldSheet({ def, field, busy, onClose, onSave }: {
  def: FieldDef; field: ProfileField | undefined; busy: boolean; onClose: () => void; onSave: (v: unknown) => void
}) {
  const initial = field && field.source !== 'unknown' ? field.value : null
  const [draft, setDraft] = useState<unknown>(initial ?? (def.editor.kind === 'list' || def.editor.kind === 'days' ? [] : ''))
  const ed = def.editor
  let valid = draft !== '' && draft !== null && draft !== undefined
  if (ed.kind === 'number') valid = typeof draft === 'number' && draft >= ed.min && draft <= ed.max
  if (ed.kind === 'days') valid = Array.isArray(draft) && draft.length > 0
  return (
    <Sheet
      title={def.label}
      onClose={onClose}
      footer={<button className="btn primary block" disabled={busy || !valid} onClick={() => onSave(draft)}><Trans>Save</Trans></button>}
    >
      {ed.kind === 'choice' && (
        <>
          <div className="chip-wrap">
            {ed.choices.map((c) => (
              <button key={String(c.value)} className={`chip wide ${draft === c.value ? 'on' : ''}`} onClick={() => setDraft(c.value)}>
                {c.label}
              </button>
            ))}
          </div>
          {ed.free && (
            <label className="field" style={{ marginTop: 14 }}>
              <span>{ed.free === 'number' ? (ed.unit ? t`Or type it (${ed.unit})` : t`Or type it`) : t`Or in your words`}</span>
              <input
                inputMode={ed.free === 'number' ? 'numeric' : undefined}
                value={ed.choices.some((c) => c.value === draft) ? '' : String(draft ?? '')}
                onChange={(e) => {
                  const v = e.target.value
                  setDraft(ed.free === 'number' ? (v.trim() ? Number(v.replace(/[^0-9]/g, '')) : '') : v)
                }}
              />
            </label>
          )}
        </>
      )}
      {ed.kind === 'days' && (
        <div className="chip-wrap">
          {WEEKDAYS.map((d) => {
            const on = Array.isArray(draft) && draft.includes(d)
            return (
              <button
                key={d}
                className={`chip ${on ? 'on' : ''}`}
                aria-pressed={on}
                onClick={() => {
                  const cur = Array.isArray(draft) ? (draft as string[]) : []
                  const next = on ? cur.filter((x) => x !== d) : [...cur, d]
                  setDraft(WEEKDAYS.filter((w) => next.includes(w)))
                }}
              >
                {weekdayName(d, 'short')}
              </button>
            )
          })}
        </div>
      )}
      {ed.kind === 'number' && (
        <label className="field">
          <span>{def.label}{ed.unit ? ` (${ed.unit})` : ''}</span>
          <input
            inputMode="decimal"
            value={draft === '' || draft === null ? '' : String(draft)}
            onChange={(e) => {
              const v = e.target.value.replace(',', '.').replace(/[^0-9.]/g, '')
              setDraft(v ? Number(v) : '')
            }}
            autoFocus
          />
        </label>
      )}
      {ed.kind === 'text' && (
        <label className="field">
          <span>{def.label}</span>
          <input value={String(draft ?? '')} onChange={(e) => setDraft(e.target.value)} placeholder={ed.placeholder} autoFocus />
        </label>
      )}
      {ed.kind === 'list' && (
        <ValueEditor initial={Array.isArray(initial) ? initial : []} onChange={(v) => setDraft(v ?? [])} />
      )}
    </Sheet>
  )
}
