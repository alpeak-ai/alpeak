import { useEffect, useState } from 'react'
import { parseDecimal } from '../i18n'
import { undoChange } from '../api'
import { useStore } from '../store'
import type { Prescription, Session } from '../types'
import {
  actualRestBetweenSets, allSessions, exerciseBlocks, fmtDay, fmtRest, focusLabel, isoDay, isTimed, lastActual, lastLoadFor, liftCue, scheme,
} from '../lib/plan'
import {
  asPrescribedEntries, deleteLog, deleteRemovesSession, errMsg, hasManualLog, moveSession, patchSession, saveLog, skipSession,
} from '../lib/sessionOps'
import { ActionSheet, Sheet } from './ui/Sheet'
import { LoadPerHint } from './LoadPerHint'
import { WhySheet, type WhySection } from './WhySheet'
import { KnownWeightsSheet } from './KnownWeights'
import { afterWorkoutSaved } from './Feedback'
import { HowToSheet } from './HowToSheet'
import { SwapSheet } from './SwapSheet'
import { WarmUpRow, WarmUpSheet, lighterLine } from './WarmUp'
import { Icon } from './ui/Icon'
import { FigureThumb } from '../figure/Figure'
import type { Movement } from '../figure/skeleton'
import { plural, t } from '@lingui/core/macro'
import { Trans } from '@lingui/react/macro'

/** `left`: reps left in the tank on the last set (stored as RPE = 10 − left). */
type Row = { sets: string; reps: string; kg: string; left: string }

/** Focused logging sheet: one row per exercise, pre-filled from the prescription and last load. */
export function LogSheet({ session, onClose }: { session: Session; onClose: () => void }) {
  const { plan, offline, replacePlan, reloadPlan, refreshPending, toast } = useStore()
  const [busy, setBusy] = useState(false)
  const [howTo, setHowTo] = useState<Prescription | null>(null)
  const [rows, setRows] = useState<Record<string, Row>>(() => {
    const init: Record<string, Row> = {}
    for (const p of session.prescriptions) {
      const a = lastActual(p)
      const prev = plan ? lastLoadFor(plan, p.display_name, session.date) : null
      init[p.id] = {
        sets: String(a?.sets ?? p.sets),
        // a timed exercise logs seconds per set in the same column
        reps: String(isTimed(p) ? (a?.duration_seconds ?? p.work_seconds ?? '') : (a?.reps ?? p.rep_high ?? p.rep_low ?? '')),
        // Nothing measured yet: the first guess the workout suggested, as the live workout
        // fills it in (so the two ways to log a workout agree).
        kg: a?.weight_kg != null ? String(a.weight_kg) : prev != null ? String(prev) : p.start_kg != null ? String(p.start_kg)
          : p.guess_kg != null ? String(p.guess_kg) : '',
        left: a?.rpe != null ? String(Math.max(0, 10 - a.rpe)) : '',
      }
    }
    return init
  })
  if (!plan) return null
  if (howTo) return <HowToSheet exerciseId={howTo.exercise_id} name={howTo.display_name} onClose={() => setHowTo(null)} />

  const set = (id: string, f: keyof Row, v: string) => setRows((r) => ({ ...r, [id]: { ...r[id], [f]: v } }))
  const num = (v: string) => (v.trim() === '' ? null : parseDecimal(v))

  async function save() {
    if (!plan) return
    setBusy(true)
    const entries = session.prescriptions.map((p) => ({
      prescription_id: p.id,
      sets: num(rows[p.id].sets),
      ...(isTimed(p) ? { reps: null, duration_seconds: num(rows[p.id].reps) } : { reps: num(rows[p.id].reps) }),
      weight_kg: num(rows[p.id].kg),
      rpe: rpeFromLeft(num(rows[p.id].left)),
    }))
    try {
      const r = await saveLog(plan.id, session, entries, offline)
      replacePlan(patchSession(plan, session.id, { status: 'done' }))
      toast(r === 'queued' ? t`Saved offline, will sync` : t`Workout logged`)
      onClose()
      if (r !== 'queued') afterWorkoutSaved(entries.map((e) => e.rpe))
      void refreshPending()
      void reloadPlan()
    } catch (e) {
      toast(errMsg(e), 'error')
    } finally {
      setBusy(false)
    }
  }

  return (
    <Sheet
      title={`${focusLabel(session.focus)} · ${fmtDay(session.date)}`}
      onClose={onClose}
      footer={<button className="btn primary block" onClick={() => void save()} disabled={busy}>{busy ? t`Saving…` : t`Save workout`}</button>}
    >
      <div className="log-grid">
        <div className="log-head"><span /><span><Trans>Sets</Trans></span><span>{session.prescriptions.some(isTimed) ? t`Reps/s` : t`Reps`}</span><span>kg</span><span><Trans>Left</Trans></span></div>
        {session.prescriptions.map((p) => (
          <div className="log-ex" key={p.id}>
            <div className="log-name">
              <button className="ex-link" aria-label={t`How to do ${p.display_name}`} onClick={() => setHowTo(p)}>{p.display_name}</button>
              <small>{scheme(p)}{p.rest_seconds ? ' · ' + (p.keep_moving ? t`easy ${fmtRest(p.rest_seconds)}` : t`rest ${fmtRest(p.rest_seconds)}`) : ''}</small>
            </div>
            {p.load_per && <LoadPerHint per={p.load_per} />}
            <div className="log-inputs">
              <span />
              {(['sets', 'reps', 'kg', 'left'] as const).map((f) => (
                <input
                  key={f}
                  inputMode="decimal"
                  aria-label={`${p.display_name} ${f === 'reps' && isTimed(p) ? t`seconds` : f === 'left' ? t`reps left in the tank` : f === 'sets' ? t`sets` : f === 'reps' ? t`reps` : f}`}
                  value={rows[p.id][f]}
                  placeholder={f === 'reps' && isTimed(p) ? 's' : '–'}
                  onChange={(e) => set(p.id, f, e.target.value)}
                />
              ))}
            </div>
          </div>
        ))}
      </div>
      <p className="log-hint"><Trans>Left: how many more reps you could have done on the last set. Optional.</Trans></p>
    </Sheet>
  )
}

/** Put a workout on another day ("Do it today", "Move to another day"): the rest of the
 *  plan follows, and the toast says what else moved. Resolves true once it moved. */
export function useMoveWorkout(): (session: Session, date: string) => Promise<boolean> {
  const { plan, replacePlan, reloadPlan, toast } = useStore()
  return async (session, date) => {
    if (!plan) return false
    try {
      const r = await moveSession(plan.id, session, date)
      if (r.plan) replacePlan(r.plan)
      const day = date === isoDay() ? t`Moved to today` : t`Moved to ${fmtDay(date)}`
      // A short date can end on its own full stop ("mar. 8 déc."): one stop, then the note.
      const text = r.note ? `${day.replace(/\.$/, '')}. ${r.note}` : day
      const version = r.undo_version
      const planId = plan.id
      // Other workouts moved too: one tap puts the plan back as it was.
      toast(text, 'ok', version == null ? undefined : {
        label: t`Undo`,
        run: () => {
          undoChange(planId, version)
            .then((p) => { replacePlan(p); toast(t`Undone`) })
            .catch((e) => toast(errMsg(e), 'error'))
        },
      })
      void reloadPlan()
      return true
    } catch (e) {
      toast(errMsg(e), 'error')
      return false
    }
  }
}

/** A planned workout on a later day: it can be done today instead. */
export function canDoToday(s: Session, offline: boolean): boolean {
  return !offline && (s.status === 'planned' || s.status === 'synced') && s.date > isoDay()
}

/** Reps left in the tank → RPE (0 left = 10, 2 left = 8); blank stays blank. */
function rpeFromLeft(left: number | null): number | null {
  if (left == null || !Number.isFinite(left)) return null
  return Math.max(1, Math.min(10, 10 - left))
}

/** A loaded exercise with no starting weight yet: "Pick a weight …" (so "I know my
 *  weights" can help). */
export function needsWeight(p: Prescription): boolean {
  return p.needs_weight ?? false
}

/** One workout, drilled down, read on a phone between sets: one row per exercise (a still of
 * the movement, the name, sets × reps, then what to lift and the rest), each opening its
 * how-to. Guidance shared by most exercises is said once at the top, and the rest before the
 * next exercise is only spelled out when it differs from the rest between sets. Why an
 * exercise is there and its easier / harder options sit in its how-to. The only place rest
 * times are shown, with the rest actually taken when the watch recorded it. */
/** `onStart` (today's workout, not done yet) adds "Start workout", which runs it live. */
export function WorkoutSheet({ session: given, onClose, onLog, onStart }: { session: Session; onClose: () => void; onLog: () => void; onStart?: (s: Session) => void }) {
  const { plan, offline } = useStore()
  const move = useMoveWorkout()
  const [moving, setMoving] = useState(false)
  // The plan's current copy: starting weights change under an open sheet ("Set starting weights").
  const session = (plan && allSessions(plan).find((s) => s.id === given.id)) || given
  const [why, setWhy] = useState<{ title: string; sections: WhySection[] } | null>(null)
  const [weights, setWeights] = useState(false)
  const [howTo, setHowTo] = useState<Prescription | null>(null)
  const [swapFor, setSwapFor] = useState<Prescription | null>(null)
  const [warmUpOpen, setWarmUpOpen] = useState(false)
  const [figures, setFigures] = useState<Record<string, Movement> | null>(null)
  useEffect(() => {
    let live = true
    // Loaded on demand, like the how-to's moving figure, so the main bundle stays small.
    import('../figure/variants').then((m) => live && setFigures(m.FIGURES)).catch(() => {})
    return () => { live = false }
  }, [])
  const askWeights = session.status !== 'done' && !offline && session.prescriptions.some(needsWeight)
  const startable = !!onStart && session.status !== 'done' && session.date === isoDay()
  const doToday = canDoToday(session, offline)
  const blocks = exerciseBlocks(session)
  const sets = session.prescriptions.reduce((n, p) => n + p.sets, 0)
  const hasWhy = (session.why?.length ?? 0) > 0 || session.prescriptions.some((p) => (p.why?.length ?? 0) > 0)
  const shared = sharedCue(session.prescriptions)
  if (why) return <WhySheet title={why.title} sections={why.sections} onClose={() => setWhy(null)} />
  if (weights) return <KnownWeightsSheet onClose={() => setWeights(false)} />
  if (warmUpOpen && session.warm_up) return <WarmUpSheet warmUp={session.warm_up} figures={figures} onClose={() => setWarmUpOpen(false)} />
  if (swapFor) {
    return <SwapSheet session={session} presc={swapFor} onClose={() => setSwapFor(null)} onDone={() => { setSwapFor(null); setHowTo(null) }} />
  }
  if (howTo) {
    const p = howTo
    const options = session.status !== 'done'
      ? [p.easier && t`Too hard? Try ${p.easier.display_name}`, p.harder && t`Too easy? Try ${p.harder.display_name}`].filter(Boolean)
      : []
    const swappable = !offline && (session.status === 'planned' || session.status === 'synced')
    return (
      <HowToSheet exerciseId={p.exercise_id} name={p.display_name} onClose={() => setHowTo(null)}>
        {(options.length > 0 || whyOf(p) || swappable) && (
          <div className="how-to-more">
            {options.map((o) => <p key={o as string} className="how-to-note">{o}</p>)}
            {swappable && (
              <button className="btn secondary block" data-testid="swap-exercise" onClick={() => setSwapFor(p)}>{t`Swap exercise`}</button>
            )}
            {whyOf(p) && (
              <button className="why-link" onClick={() => setWhy({ title: p.display_name, sections: [{ why: p.why ?? [] }] })}>
                <Trans>Why this exercise?</Trans>
              </button>
            )}
          </div>
        )}
      </HowToSheet>
    )
  }
  const whyWorkout = () => setWhy({
    title: t`Why this workout`,
    sections: [
      { why: session.why ?? [] },
      ...session.prescriptions.map((p) => ({ heading: p.display_name, why: (p.why ?? []).filter((w) => w.kind === 'selection' || w.kind === 'change') })),
    ],
  })
  return (
    <Sheet
      title={`${focusLabel(session.focus)} · ${fmtDay(session.date)}`}
      onClose={onClose}
      footer={session.status !== 'skipped' ? (
        <div className="row-end" style={{ marginTop: 0 }}>
          {!doToday && (
            <button className={`btn block ${session.status === 'done' || startable ? 'secondary' : 'primary'}`} onClick={onLog}>
              {session.status === 'done' ? t`Edit log` : t`Log workout`}
            </button>
          )}
          {startable && (
            <button className="btn block primary" onClick={() => onStart?.(session)}>{t`Start workout`}</button>
          )}
          {doToday && (
            <button
              className="btn block primary"
              disabled={moving}
              onClick={() => { setMoving(true); void move(session, isoDay()).finally(() => setMoving(false)) }}
            >
              {moving ? t`Moving…` : t`Do it today`}
            </button>
          )}
        </div>
      ) : undefined}
    >
      <p className="wo-sum num">
        {session.estimated_minutes != null && <><b><Trans>~{session.estimated_minutes} min</Trans></b><span className="sep">·</span></>}
        {plural(session.prescriptions.length, { one: '# exercise', other: '# exercises' })}<span className="sep">·</span>{plural(sets, { one: '# set', other: '# sets' })}
      </p>
      {session.load_note && session.status !== 'done' && <p className="load-note">{session.load_note}</p>}
      {shared && <p className="wo-cue wo-shared" data-testid="shared-cue">{shared}</p>}
      {(hasWhy || askWeights) && (
        <div className="link-row">
          {hasWhy && <button className="why-link" onClick={whyWorkout}><Trans>Why this workout?</Trans></button>}
          {askWeights && <button className="why-link" onClick={() => setWeights(true)}><Trans>Set starting weights</Trans></button>}
        </div>
      )}
      <ol className="wo">
        {session.warm_up && session.status !== 'done' && (
          <WarmUpRow warmUp={session.warm_up} figures={figures} onOpen={() => setWarmUpOpen(true)} />
        )}
        {blocks.map((block, bi) => {
          const last = block[block.length - 1]
          const superset = block.length > 1
          const after = bi < blocks.length - 1 ? last.rest_after_seconds ?? null : null
          const rounds = Math.max(...block.map((p) => p.sets))
          const blockRest = superset ? restLine(block, after) : null
          return (
            <li key={last.id} className={superset ? 'wo-block paired' : 'wo-block'}>
              {block.length > 2
                ? <p className="wo-meta num"><Trans>Circuit · {rounds} rounds</Trans></p>
                : superset && <p className="wo-meta"><Trans>Done back to back</Trans></p>}
              {block.map((p) => {
                const prev = plan ? lastLoadFor(plan, p.display_name, session.date) : null
                const cue = liftCue(p)
                const lighter = session.status !== 'done' ? session.lighter_sets?.[p.id] : undefined
                const lighterSets = lighter?.length ? lighterLine(lighter) : null
                const meta = [
                  lighterSets ? t`Lighter sets first: ${lighterSets}` : null,
                  !superset ? restLine(block, after) : null,
                  p.tempo ? t`tempo ${p.tempo}` : null,
                  prev != null && prev !== p.start_kg ? t`last ${prev} kg` : null,
                  p.planned_display_name ? t`done instead of ${p.planned_display_name}` : null,
                  p.added_in_log ? t`added when logged` : null,
                ].filter(Boolean)
                const figure = figures?.[p.exercise_id]
                return (
                  <div className="wo-ex" key={p.id}>
                    <button className="wo-row" aria-label={t`How to do ${p.display_name}`} onClick={() => setHowTo(p)}>
                      <span className="wo-thumb">{figure ? <FigureThumb movement={figure} /> : <Icon name="dumbbell" size={20} />}</span>
                      <span className="wo-main">
                        <span className="wo-line">
                          <span className="ex-name">
                            <span className="ex-title">{p.display_name}</span>
                          </span>
                          <span className="ex-scheme num">{scheme(p)}</span>
                        </span>
                        {cue !== shared && <span className="wo-cue">{cue}</span>}
                        {meta.length > 0 && <span className="wo-meta num">{meta.join(' · ')}</span>}
                        {p.notes && <span className="wo-meta">{p.notes}</span>}
                      </span>
                      <Icon name="chevron" size={16} className="wo-chev" />
                    </button>
                  </div>
                )
              })}
              {blockRest && <p className="wo-meta wo-rest num">{blockRest}</p>}
            </li>
          )
        })}
      </ol>
    </Sheet>
  )
}

/** The lift cue most exercises share ("Pick a weight you could lift 2 to 3 more times than
 *  the reps shown"), said once above the list instead of on every row; null when no cue is
 *  shared by two or more exercises. */
export function sharedCue(ps: Prescription[]): string | null {
  const counts = new Map<string, number>()
  for (const p of ps) { const c = liftCue(p); counts.set(c, (counts.get(c) ?? 0) + 1) }
  let best: string | null = null
  let n = 1
  for (const [c, k] of counts) if (k > n) { best = c; n = k }
  return best
}

/** The rest for one block, in one line: "Rest 2:30" when the rest before the next exercise
 *  is the same as between sets (the usual case), else "Rest 1:30 · 3:00 before next exercise";
 *  supersets and circuits say it per round. Adds the rest the watch recorded. */
function restLine(block: Prescription[], after: number | null): string | null {
  const last = block[block.length - 1]
  const between = last.rest_seconds
  const superset = block.length > 1
  const took = actualRestBetweenSets(last)
  let line: string | null = null
  if (between != null) {
    const r = fmtRest(between)
    if (last.keep_moving) line = t`Easy ${r} between efforts, keep moving`
    else if (!superset) line = t`Rest ${r}`
    else {
      const pauses = block.slice(0, -1).map((p) => p.rest_after_seconds ?? 0)
      const pause = pauses.length && pauses.every((x) => x === pauses[0]) ? pauses[0] : null
      const p = pause ? fmtRest(pause) : ''
      line = pause ? t`Rest ${r} per round · ${p} between exercises` : pause === 0 ? t`Rest ${r} per round, none between` : t`Rest ${r} per round`
    }
  }
  const parts = [line]
  if (after && after !== between) {
    const a = fmtRest(after)
    parts.push(line ? t`${a} before next exercise` : t`Rest ${a} before next exercise`)
  }
  if (took != null) { const tk = fmtRest(took); parts.push(t`took ${tk}`) }
  const out = parts.filter(Boolean).join(' · ')
  return out || null
}

/** The per-session overflow menu: done as prescribed, move, skip, delete a log (the watch follows on the next Sync). */
export function SessionMenu({ session, onClose, onLog, onDetails }: { session: Session; onClose: () => void; onLog: () => void; onDetails?: () => void }) {
  const { plan, offline, replacePlan, reloadPlan, reloadProfile, refreshPending, toast } = useStore()
  const [moving, setMoving] = useState(false)
  const [deleting, setDeleting] = useState(false)
  const [busy, setBusy] = useState(false)
  const [date, setDate] = useState(session.date)
  const move = useMoveWorkout()
  if (!plan) return null
  const planId = plan.id

  async function run(fn: () => Promise<unknown>, ok: string) {
    try {
      await fn()
      toast(ok)
      void reloadPlan()
    } catch (e) {
      toast(errMsg(e), 'error')
    }
  }

  async function asPrescribed() {
    if (!plan) return
    const loads: Record<string, number | null> = {}
    for (const p of session.prescriptions) loads[p.id] = lastLoadFor(plan, p.display_name, session.date) ?? p.start_kg ?? null
    replacePlan(patchSession(plan, session.id, { status: 'done' }))
    try {
      const r = await saveLog(planId, session, asPrescribedEntries(session, loads), offline)
      toast(r === 'queued' ? t`Saved offline, will sync` : t`Logged as prescribed`)
      if (r !== 'queued') afterWorkoutSaved([])
      void refreshPending()
    } catch (e) {
      toast(errMsg(e), 'error')
    }
    void reloadPlan()
  }

  if (moving) {
    return (
      <Sheet
        title={t`Move workout`}
        onClose={onClose}
        footer={
          <button
            className="btn primary block"
            disabled={!date || date === session.date}
            onClick={() => { onClose(); void move(session, date) }}
          >
            <Trans>Move</Trans>
          </button>
        }
      >
        <label className="field">
          <span><Trans>New date</Trans></span>
          <input type="date" value={date} min={isoDay()} onChange={(e) => setDate(e.target.value)} />
        </label>
      </Sheet>
    )
  }

  if (deleting) {
    const removes = deleteRemovesSession(session)
    const del = async () => {
      setBusy(true)
      try {
        await deleteLog(planId, session)
        toast(removes ? t`Workout deleted` : t`Log deleted`)
        onClose()
        void reloadPlan()
        void reloadProfile()
      } catch (e) {
        toast(errMsg(e), 'error')
        setBusy(false)
      }
    }
    return (
      <Sheet
        title={removes ? t`Delete workout?` : t`Delete log?`}
        onClose={onClose}
        footer={
          <div className="row-end" style={{ marginTop: 0 }}>
            <button className="btn secondary" disabled={busy} onClick={onClose}><Trans>Cancel</Trans></button>
            <button className="btn danger" disabled={busy} onClick={() => void del()}>{busy ? t`Deleting…` : t`Delete`}</button>
          </div>
        }
      >
        <p>
          {removes
            ? t`${focusLabel(session.focus)} on ${fmtDay(session.date)} leaves your plan and profile.`
            : session.prescriptions.some((p) => p.actuals.some((a) => a.source === 'garmin'))
              ? t`The sets you entered for ${fmtDay(session.date)} are removed from your history and profile. What your watch recorded stays.`
              : t`The sets you logged for ${fmtDay(session.date)} are removed from your history and profile. The workout goes back to planned.`}
          {' '}<Trans>This can't be undone.</Trans>
        </p>
      </Sheet>
    )
  }

  const done = session.status === 'done'
  const manual = hasManualLog(session)
  return (
    <ActionSheet
      title={`${focusLabel(session.focus)} · ${fmtDay(session.date)}`}
      onClose={onClose}
      actions={[
        ...(onDetails ? [{ label: t`Workout details`, onClick: onDetails }] : []),
        { label: done ? t`Edit log` : t`Log workout`, onClick: onLog },
        ...(!done ? [{ label: t`Done as prescribed`, onClick: () => void asPrescribed() }] : []),
        ...(!offline ? [
          { label: t`Move to another day`, keepOpen: true, onClick: () => setMoving(true) },
        ] : []),
        ...(session.status !== 'skipped' && !done && !offline
          ? [{ label: t`Skip workout`, danger: true, onClick: () => {
              replacePlan(patchSession(plan, session.id, { status: 'skipped' }))
              void run(() => skipSession(planId, session), t`Workout skipped`)
            } }]
          : []),
        ...(manual && !offline
          ? [{ label: deleteRemovesSession(session) ? t`Delete workout` : t`Delete log`, danger: true, keepOpen: true, onClick: () => setDeleting(true) }]
          : []),
      ]}
    />
  )
}

const whyOf = (p: Prescription) => (p.why?.length ?? 0) > 0
