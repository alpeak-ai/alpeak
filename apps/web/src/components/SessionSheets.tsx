import { useState } from 'react'
import { parseDecimal } from '../i18n'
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
import { HowToSheet } from './HowToSheet'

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
        kg: a?.weight_kg != null ? String(a.weight_kg) : prev != null ? String(prev) : p.start_kg != null ? String(p.start_kg) : '',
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
      toast(r === 'queued' ? 'Saved offline, will sync' : 'Workout logged')
      onClose()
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
      footer={<button className="btn primary block" onClick={() => void save()} disabled={busy}>{busy ? 'Saving…' : 'Save workout'}</button>}
    >
      <div className="log-grid">
        <div className="log-head"><span /><span>Sets</span><span>{session.prescriptions.some(isTimed) ? 'Reps/s' : 'Reps'}</span><span>kg</span><span>Left</span></div>
        {session.prescriptions.map((p) => (
          <div className="log-ex" key={p.id}>
            <div className="log-name">
              <button className="ex-link" aria-label={`How to do ${p.display_name}`} onClick={() => setHowTo(p)}>{p.display_name}</button>
              <small>{scheme(p)}{p.rest_seconds ? ` · rest ${fmtRest(p.rest_seconds)}` : ''}</small>
            </div>
            {p.load_per && <LoadPerHint per={p.load_per} />}
            <div className="log-inputs">
              <span />
              {(['sets', 'reps', 'kg', 'left'] as const).map((f) => (
                <input
                  key={f}
                  inputMode="decimal"
                  aria-label={`${p.display_name} ${f === 'reps' && isTimed(p) ? 'seconds' : f === 'left' ? 'reps left in the tank' : f}`}
                  value={rows[p.id][f]}
                  placeholder={f === 'reps' && isTimed(p) ? 's' : '–'}
                  onChange={(e) => set(p.id, f, e.target.value)}
                />
              ))}
            </div>
          </div>
        ))}
      </div>
      <p className="log-hint">Left: how many more reps you could have done on the last set. Optional.</p>
    </Sheet>
  )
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

/** One workout, drilled down: every exercise with its load target, intensity and tempo,
 * the rest between sets and before the next exercise, and the rest actually taken when the
 * watch recorded it. The only place rest times are shown. */
export function WorkoutSheet({ session: given, onClose, onLog }: { session: Session; onClose: () => void; onLog: () => void }) {
  const { plan, offline } = useStore()
  // The plan's current copy: starting weights change under an open sheet ("Set starting weights").
  const session = (plan && allSessions(plan).find((s) => s.id === given.id)) || given
  const [why, setWhy] = useState<{ title: string; sections: WhySection[] } | null>(null)
  const [weights, setWeights] = useState(false)
  const [howTo, setHowTo] = useState<Prescription | null>(null)
  const askWeights = session.status !== 'done' && !offline && session.prescriptions.some(needsWeight)
  const blocks = exerciseBlocks(session)
  const sets = session.prescriptions.reduce((n, p) => n + p.sets, 0)
  const hasWhy = (session.why?.length ?? 0) > 0 || session.prescriptions.some((p) => (p.why?.length ?? 0) > 0)
  if (why) return <WhySheet title={why.title} sections={why.sections} onClose={() => setWhy(null)} />
  if (weights) return <KnownWeightsSheet onClose={() => setWeights(false)} />
  if (howTo) return <HowToSheet exerciseId={howTo.exercise_id} name={howTo.display_name} onClose={() => setHowTo(null)} />
  const whyWorkout = () => setWhy({
    title: 'Why this workout',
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
          <button className={`btn block ${session.status === 'done' ? 'secondary' : 'primary'}`} onClick={onLog}>
            {session.status === 'done' ? 'Edit log' : 'Log workout'}
          </button>
        </div>
      ) : undefined}
    >
      <p className="wo-sum num">
        {session.estimated_minutes != null && <><b>~{session.estimated_minutes} min</b><span className="sep">·</span></>}
        {session.prescriptions.length} exercises<span className="sep">·</span>{sets} sets
      </p>
      {session.load_note && session.status !== 'done' && <p className="load-note">{session.load_note}</p>}
      {(hasWhy || askWeights) && (
        <div className="link-row">
          {hasWhy && <button className="why-link" onClick={whyWorkout}>Why this workout?</button>}
          {askWeights && <button className="why-link" onClick={() => setWeights(true)}>Set starting weights</button>}
        </div>
      )}
      <ol className="wo">
        {blocks.map((block, bi) => {
          const last = block[block.length - 1]
          const superset = block.length > 1
          const took = actualRestBetweenSets(last)
          const pauses = block.slice(0, -1).map((p) => p.rest_after_seconds ?? 0)
          const pause = pauses.length && pauses.every((x) => x === pauses[0]) ? pauses[0] : null
          const rounds = Math.max(...block.map((p) => p.sets))
          return (
            <li key={last.id} className="wo-block">
              {block.length > 2 && <p className="wo-meta num">Circuit · {rounds} rounds</p>}
              {block.map((p, i) => {
                const prev = plan ? lastLoadFor(plan, p.display_name, session.date) : null
                const meta = [p.tempo ? `tempo ${p.tempo}` : null, prev != null && prev !== p.start_kg ? `last ${prev} kg` : null].filter(Boolean)
                return (
                  <div className="wo-ex" key={p.id}>
                    <div className="wo-line">
                      <span className="ex-name">
                        {superset && <span className="ss">{`${p.superset_group}${i + 1}`}</span>}
                        <button className="ex-link" aria-label={`How to do ${p.display_name}`} onClick={() => setHowTo(p)}>{p.display_name}</button>
                      </span>
                      <span className="ex-scheme num">{scheme(p)}</span>
                    </div>
                    <p className="wo-cue">{liftCue(p)}</p>
                    {(meta.length > 0 || whyOf(p)) && (
                      <p className="wo-meta">
                        {meta.join(' · ')}
                        {whyOf(p) && (
                          <>
                            {meta.length > 0 && <span className="sep"> · </span>}
                            <button className="why-link small" aria-label={`Why ${p.display_name}?`} onClick={() => setWhy({ title: p.display_name, sections: [{ why: p.why ?? [] }] })}>
                              Why?
                            </button>
                          </>
                        )}
                      </p>
                    )}
                    {p.load_per && <LoadPerHint per={p.load_per} />}
                    {p.planned_display_name && <p className="wo-meta">Done instead of {p.planned_display_name}</p>}
                    {p.added_in_log && <p className="wo-meta">Added when logged</p>}
                    {p.notes && <p className="wo-meta">{p.notes}</p>}
                    {session.status !== 'done' && (p.easier || p.harder) && (
                      <p className="wo-meta">
                        {[p.easier && `Too hard? Try ${p.easier.display_name}`, p.harder && `Too easy? Try ${p.harder.display_name}`].filter(Boolean).join(' · ')}
                      </p>
                    )}
                  </div>
                )
              })}
              {last.rest_seconds != null && (
                <p className="wo-rest num">
                  <span>
                    Rest {fmtRest(last.rest_seconds)}
                    <span className="dim">
                      {' '}
                      {!superset
                        ? 'between sets'
                        : pause
                          ? `per round · ${fmtRest(pause)} between exercises`
                          : pause === 0 ? 'per round, none between' : 'per round'}
                    </span>
                  </span>
                  {took != null && <span className="took">took {fmtRest(took)}</span>}
                </p>
              )}
              {bi < blocks.length - 1 && last.rest_after_seconds ? (
                <p className="wo-next num"><span>Rest {fmtRest(last.rest_after_seconds)}</span><span className="dim">before next exercise</span></p>
              ) : null}
            </li>
          )
        })}
      </ol>
    </Sheet>
  )
}

/** The per-session overflow menu: done as prescribed, move, skip, delete a log (the watch follows on the next Sync). */
export function SessionMenu({ session, onClose, onLog, onDetails }: { session: Session; onClose: () => void; onLog: () => void; onDetails?: () => void }) {
  const { plan, offline, replacePlan, reloadPlan, reloadProfile, refreshPending, toast } = useStore()
  const [moving, setMoving] = useState(false)
  const [deleting, setDeleting] = useState(false)
  const [busy, setBusy] = useState(false)
  const [date, setDate] = useState(session.date)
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
      toast(r === 'queued' ? 'Saved offline, will sync' : 'Logged as prescribed')
      void refreshPending()
    } catch (e) {
      toast(errMsg(e), 'error')
    }
    void reloadPlan()
  }

  if (moving) {
    return (
      <Sheet
        title="Move workout"
        onClose={onClose}
        footer={
          <button
            className="btn primary block"
            disabled={!date || date === session.date}
            onClick={() => { onClose(); void run(() => moveSession(planId, session, date), `Moved to ${fmtDay(date)}`) }}
          >
            Move
          </button>
        }
      >
        <label className="field">
          <span>New date</span>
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
        toast(removes ? 'Workout deleted' : 'Log deleted')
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
        title={removes ? 'Delete workout?' : 'Delete log?'}
        onClose={onClose}
        footer={
          <div className="row-end" style={{ marginTop: 0 }}>
            <button className="btn secondary" disabled={busy} onClick={onClose}>Cancel</button>
            <button className="btn danger" disabled={busy} onClick={() => void del()}>{busy ? 'Deleting…' : 'Delete'}</button>
          </div>
        }
      >
        <p>
          {removes
            ? `${focusLabel(session.focus)} on ${fmtDay(session.date)} leaves your plan and profile.`
            : session.prescriptions.some((p) => p.actuals.some((a) => a.source === 'garmin'))
              ? `The sets you entered for ${fmtDay(session.date)} are removed from your history and profile. What your watch recorded stays.`
              : `The sets you logged for ${fmtDay(session.date)} are removed from your history and profile. The workout goes back to planned.`}
          {' '}This can't be undone.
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
        ...(onDetails ? [{ label: 'Workout details', onClick: onDetails }] : []),
        { label: done ? 'Edit log' : 'Log workout', onClick: onLog },
        ...(!done ? [{ label: 'Done as prescribed', onClick: () => void asPrescribed() }] : []),
        ...(!offline ? [
          { label: 'Move to another day', keepOpen: true, onClick: () => setMoving(true) },
        ] : []),
        ...(session.status !== 'skipped' && !done && !offline
          ? [{ label: 'Skip workout', danger: true, onClick: () => {
              replacePlan(patchSession(plan, session.id, { status: 'skipped' }))
              void run(() => skipSession(planId, session), 'Workout skipped')
            } }]
          : []),
        ...(manual && !offline
          ? [{ label: deleteRemovesSession(session) ? 'Delete workout' : 'Delete log', danger: true, keepOpen: true, onClick: () => setDeleting(true) }]
          : []),
      ]}
    />
  )
}

const whyOf = (p: Prescription) => (p.why?.length ?? 0) > 0
