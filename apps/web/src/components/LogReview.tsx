import { useEffect, useRef, useState } from 'react'
import { t } from '@lingui/core/macro'
import { parseDecimal } from '../i18n'
import { useStore } from '../store'
import type { ActualEntry, Prescription, Session, SkipReason } from '../types'
import { fmtDay, focusLabel, isTimed, lastActual, lastLoadFor, scheme } from '../lib/plan'
import { errMsg, patchSession, saveLog } from '../lib/sessionOps'
import { SKIP_REASONS, skipReasonLabel, useAfterSkips } from '../lib/skips'
import { numberFit, weightStep } from '../lib/weights'
import { oddEntry } from '../lib/oddEntry'
import { formatNumber } from '../i18n'
import { Figure } from '../figure/Figure'
import type { Movement } from '../figure/skeleton'
import { HowToSheet } from './HowToSheet'
import { Icon } from './ui/Icon'
import { afterWorkoutSaved } from './Feedback'
import { DoneInsteadSheet } from './DoneInsteadSheet'
import { LikeAsk } from './LikeAsk'
import { asDone, insteadEntry, useAfterInstead, useAfterTaste, type Instead } from '../lib/doneInstead'

/** How an exercise felt, as the live workout asks it: the reps left in the tank it stands
 *  for (stored as effort, 10 − left), which the next workouts' weights are set from. */
type Feel = 'easy' | 'right' | 'hard'
const LEFT: Record<Feel, number> = { easy: 4, right: 2, hard: 0 }
const feelOf = (rpe: number | null | undefined): Feel | null =>
  rpe == null ? null : 10 - rpe >= 3.5 ? 'easy' : 10 - rpe <= 0.5 ? 'hard' : 'right'

/** One exercise as reviewed: the numbers done (filled in as planned, or as the watch or an
 *  earlier log has them), how it felt, or skipped and why. */
type Row = { sets: string; reps: string; kg: string; feel: Feel | null; rpe: number | null; liked: boolean | null; skipped: boolean; why: SkipReason | null; instead?: Instead }

/** A workout logged after the fact, one exercise at a time like the live workout: each
 *  screen is filled in, so a workout done as planned is Next, Next, Save (or Save at once);
 *  any number can change, how it felt is one tap, and an exercise not done is "Skipped it"
 *  with why, which the coach acts on the same way as in the live workout. Another exercise
 *  done in its place is one tap on its name; liked it or not is one more (optional) tap. Also how a workout the watch recorded gets how
 *  it felt. */
export function LogSheet({ session, onClose }: { session: Session; onClose: () => void }) {
  const { plan, offline, replacePlan, reloadPlan, refreshPending, toast } = useStore()
  const afterSkips = useAfterSkips()
  const afterInstead = useAfterInstead()
  const afterTaste = useAfterTaste()
  const [picking, setPicking] = useState(false)
  const list = session.prescriptions
  const [busy, setBusy] = useState(false)
  const [howTo, setHowTo] = useState<Prescription | null>(null)
  const [at, setAt] = useState(0)
  const [figures, setFigures] = useState<Record<string, Movement> | null>(null)
  const [rows, setRows] = useState<Record<string, Row>>(() => Object.fromEntries(list.map((p) => {
    const a = lastActual(p)
    const prev = plan ? lastLoadFor(plan, p.display_name, session.date) : null
    const skippedWhole = a?.sets === 0 && !!a?.skipped_sets
    return [p.id, {
      sets: String(skippedWhole ? p.sets : a?.sets ?? p.sets),
      // a timed exercise logs seconds per set in the same column
      reps: String(isTimed(p) ? (a?.duration_seconds ?? p.work_seconds ?? '') : (a?.reps ?? p.rep_high ?? p.rep_low ?? '')),
      // Nothing measured yet: the first guess the workout suggested, as the live workout
      // fills it in (so the two ways to log a workout agree).
      kg: a?.weight_kg != null ? String(a.weight_kg) : prev != null ? String(prev) : p.start_kg != null ? String(p.start_kg)
        : !isTimed(p) && p.guess_kg != null ? String(p.guess_kg) : '',
      feel: feelOf(a?.rpe), rpe: a?.rpe ?? null, liked: a?.liked ?? null,
      skipped: skippedWhole, why: (a?.skip_reason as SkipReason | null | undefined) ?? null,
    } satisfies Row]
  })))
  /** The numbers each exercise started from: a number far from them looks mistyped. */
  const startRows = useRef(rows).current
  /** A number that looks mistyped stopped Next or Save: which exercise, and what was tapped. */
  const [odd, setOdd] = useState<{ pid: string; then: 'next' | 'save' } | null>(null)
  /** Numbers the athlete said were right ("pid kg reps"): never asked about again. */
  const [sure, setSure] = useState<string[]>([])
  useEffect(() => {
    let live = true
    import('../figure/variants').then((m) => live && setFigures(m.FIGURES)).catch(() => {})
    return () => { live = false }
  }, [])

  if (!plan || !list.length) return null
  if (howTo) return <HowToSheet exerciseId={howTo.exercise_id} name={howTo.display_name} onClose={() => setHowTo(null)} />

  const planned = list[Math.min(at, list.length - 1)]
  const row = rows[planned.id]
  // The slot as done: another exercise picked in its place shows (and logs) as that one.
  const p = asDone(planned, row.instead)
  const timed = isTimed(p)
  const last = at >= list.length - 1
  const set = (patch: Partial<Row>) => setRows((r) => ({ ...r, [p.id]: { ...r[p.id], ...patch } }))
  /** Another exercise done in its place: its weight is its own (the last one logged for
   *  it, else typed in), not the planned exercise's. */
  const pickInstead = (x: Instead) => {
    const as = asDone(planned, x)
    const prev = lastLoadFor(plan, as.display_name, session.date)
    const kg = prev != null ? String(prev) : as.start_kg != null ? String(as.start_kg) : !isTimed(as) && as.guess_kg != null ? String(as.guess_kg) : ''
    set({ instead: x.exercise_id === planned.exercise_id && !planned.planned_exercise_id ? undefined : x, kg })
  }
  const num = (v: string) => (v.trim() === '' ? null : parseDecimal(v))
  const bump = (f: 'sets' | 'reps' | 'kg', by: number) => {
    const n = Math.max(0, Math.round(((num(row[f]) ?? 0) + by) * 10) / 10)
    set({ [f]: n ? String(n) : '' })
  }
  const showKg = !timed && (row.kg !== '' || p.needs_weight === true)
  const sureKey = (x: Prescription) => `${x.id} ${rows[x.id].kg} ${rows[x.id].reps}`
  /** Which number of this exercise looks mistyped, against what it started from (a first
   *  guess at the weight isn't something they did, so only its reps count). */
  const oddOf = (x: Prescription, sureNow = sure) => {
    const r = rows[x.id]
    if (r.skipped || r.instead || isTimed(x) || sureNow.includes(sureKey(x))) return null
    const guessed = lastActual(x)?.weight_kg == null && lastLoadFor(plan, x.display_name, session.date) == null && x.start_kg == null
    const s0 = startRows[x.id]
    return oddEntry({ kg: num(r.kg), reps: num(r.reps) }, { kg: guessed ? null : num(s0.kg), reps: num(s0.reps) })
  }
  /** Next or Save, unless a number looks mistyped: then that exercise asks first. */
  function go(then: 'next' | 'save', sureNow = sure) {
    const check = then === 'next' ? [planned] : list
    const i = check.findIndex((x) => oddOf(x, sureNow))
    if (i >= 0) {
      setAt(list.indexOf(check[i]))
      setOdd({ pid: check[i].id, then })
      return
    }
    setOdd(null)
    if (then === 'next') setAt(at + 1)
    else void save()
  }
  const askOdd = odd?.pid === planned.id ? oddOf(planned) : null
  const weightNow = formatNumber(num(row.kg) ?? 0)
  const repsNow = row.reps
  const s0 = startRows[planned.id]

  function entryOf(x: Prescription): ActualEntry {
    const r = rows[x.id]
    const instead = insteadEntry(x, r.instead)
    const liked = r.liked == null ? {} : { liked: r.liked }
    if (r.skipped) return { prescription_id: x.id, sets: 0, skipped_sets: x.sets, skip_reason: r.why, ...instead, ...liked }
    // How it felt: the tap, else what an earlier log said (kept exactly when unchanged).
    const rpe = r.feel ? (feelOf(r.rpe) === r.feel ? r.rpe : 10 - LEFT[r.feel]) : null
    return {
      prescription_id: x.id,
      sets: num(r.sets),
      ...(isTimed(x) ? { reps: null, duration_seconds: num(r.reps) } : { reps: num(r.reps) }),
      weight_kg: num(r.kg),
      rpe,
      ...instead,
      ...liked,
    }
  }

  async function save() {
    if (!plan) return
    setBusy(true)
    const entries = list.map(entryOf)
    try {
      const r = await saveLog(plan.id, session, entries, offline)
      replacePlan(patchSession(plan, session.id, { status: 'done' }))
      toast(r === 'queued' ? t`Saved offline, will sync` : t`Workout logged`)
      onClose()
      if (r !== 'queued') afterWorkoutSaved(entries.map((e) => e.rpe ?? null))
      void refreshPending()
      await afterSkips(plan, session, list.filter((x) => rows[x.id].skipped).map((x) => ({ presc: asDone(x, rows[x.id].instead), why: rows[x.id].why })))
      if (r !== 'queued') await afterInstead(plan, session, entries.some((e) => e.exercise_id))
      // Newly marked as not liked: the workouts ahead swap it.
      if (r !== 'queued') await afterTaste(plan, session, list.some((x) => rows[x.id].liked === false && lastActual(x)?.liked !== false))
      void reloadPlan()
    } catch (e) {
      toast(errMsg(e), 'error')
    } finally {
      setBusy(false)
    }
  }

  const movement = figures?.[p.exercise_id]
  const stepper = (f: 'sets' | 'reps' | 'kg', label: string, by: number) => (
    <div className="live-stepper">
      <label htmlFor={`log-${f}`}>{label}</label>
      <div>
        <button onClick={() => bump(f, -by)} aria-label={t`Less`}>−</button>
        <input id={`log-${f}`} className={numberFit(row[f])} inputMode="decimal" value={row[f]} placeholder="—"
          aria-label={`${p.display_name} ${f === 'sets' ? t`sets` : f === 'kg' ? 'kg' : timed ? t`seconds` : t`reps`}`}
          onChange={(e) => set({ [f]: e.target.value.replace(/[^\d.,]/g, '') })} />
        <button onClick={() => bump(f, by)} aria-label={t`More`}>+</button>
      </div>
    </div>
  )

  return (
    <>
    <div className="live-screen" role="dialog" aria-modal="true" aria-label={`${focusLabel(session.focus)} · ${fmtDay(session.date)}`} data-testid="log-review">
      <div className="live-top">
        <button className="live-round" aria-label={t`Close`} onClick={onClose}><Icon name="close" /></button>
        <span className="live-title">{focusLabel(session.focus)} · {fmtDay(session.date)}</span>
        <button className="live-pill" disabled={busy} onClick={() => go('save')}>{t`Save`}</button>
      </div>
      <div className="live-dots" role="group" aria-label={t`Exercises`}>
        {list.map((x, i) => (
          <button key={x.id} aria-label={asDone(x, rows[x.id].instead).display_name} aria-current={i === at ? 'step' : undefined}
            className={`${i === at ? 'on' : ''}${i < at ? ' done' : ''}`} onClick={() => setAt(i)} />
        ))}
      </div>
      <div className="live-body" key={p.id}>
        {movement && <button className="live-fig small" onClick={() => setHowTo(p)} aria-label={t`How to do ${p.display_name}`}><Figure movement={movement} bare /></button>}
        <h1 className="live-name">
          <button className="live-name-pick" onClick={() => setPicking(true)} aria-label={t`${p.display_name}, change exercise`} data-testid="log-exercise-name">
            {p.display_name}<span className="live-name-icon" aria-hidden="true"><Icon name="down" size={20} /></span>
          </button>
        </h1>
        {p.planned_display_name && <p className="live-instead">{t`Instead of ${p.planned_display_name}`}</p>}
        <p className="live-cue">{scheme(p)}{!movement && <> · <button className="live-link" onClick={() => setHowTo(p)}>{t`How to`}</button></>}</p>
        {row.skipped ? (
          <section className="live-why" aria-label={t`Why skip ${p.display_name}?`} data-testid="log-why">
            <h2>{t`Why skip ${p.display_name}?`}</h2>
            <div className="live-why-row" role="radiogroup">
              {SKIP_REASONS.map((w) => (
                <button key={w} role="radio" aria-checked={row.why === w} className={row.why === w ? 'on' : ''} onClick={() => set({ why: w })}>
                  {skipReasonLabel(w)}
                </button>
              ))}
            </div>
          </section>
        ) : (
          <>
            <div className={`live-steppers log${showKg ? '' : ' two'}`}>
              {stepper('sets', t`sets`, 1)}
              {stepper('reps', timed ? t`seconds` : t`reps`, timed ? 5 : 1)}
              {showKg && stepper('kg', p.one_implement ? t`kg` : p.load_per === 'dumbbell' ? t`kg per dumbbell` : p.load_per === 'kettlebell' ? t`kg per kettlebell` : t`kg`, weightStep(p, num(row.kg) ?? 0))}
            </div>
            <section className="live-ask log" aria-label={t`How did ${p.display_name} feel?`} data-testid="log-feel">
              <h2 aria-hidden="true">{t`How did it feel?`}</h2>
              <div className="live-ask-row" role="radiogroup">
                {(['easy', 'right', 'hard'] as Feel[]).map((f) => (
                  <button key={f} role="radio" aria-checked={row.feel === f} className={row.feel === f ? 'on' : ''}
                    onClick={() => set({ feel: row.feel === f ? null : f })}>
                    {{ easy: t`Too easy`, right: t`About right`, hard: t`Too hard` }[f]}
                  </button>
                ))}
              </div>
              <LikeAsk name={p.display_name} value={row.liked} onChange={(liked) => set({ liked })} testId="log-like" />
            </section>
          </>
        )}
        <button className="live-link center" onClick={() => set({ skipped: !row.skipped })}>
          {row.skipped ? t`I did it` : t`Skipped it`}
        </button>
      </div>
      <div className="live-foot">
        {askOdd && odd && (
          <section className="live-why" aria-label={t`Check the number`} data-testid="log-odd">
            <h2>{askOdd === 'kg'
              ? t`${formatNumber(num(row.kg) ?? 0)} kg instead of ${formatNumber(num(s0.kg) ?? 0)} kg, is that right?`
              : t`${row.reps} reps instead of ${s0.reps}, is that right?`}</h2>
            <div className="live-why-row">
              <button onClick={() => { const now = [...sure, sureKey(planned)]; setSure(now); go(odd.then, now) }}>{askOdd === 'kg' ? t`Yes, log ${weightNow} kg` : t`Yes, log ${repsNow} reps`}</button>
              <button onClick={() => { setOdd(null); document.getElementById(`log-${askOdd}`)?.focus() }}>{askOdd === 'kg' ? t`Change the weight` : t`Change the reps`}</button>
            </div>
          </section>
        )}
        <div className="live-foot-row">
          {at > 0 && <button className="live-skip" onClick={() => setAt(at - 1)}>{t`Back`}</button>}
          {last
            ? <button className="live-cta" disabled={busy} onClick={() => go('save')}>{busy ? t`Saving…` : t`Save workout`}</button>
            : <button className="live-cta" onClick={() => go('next')}>{t`Next`}</button>}
        </div>
      </div>
    </div>
    {picking && (
      <div className="live-overlay">
        <DoneInsteadSheet planId={plan.id} session={session} presc={planned} shown={p.exercise_id}
          onPick={pickInstead} onClose={() => setPicking(false)} />
      </div>
    )}
    </>
  )
}
