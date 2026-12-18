import { useEffect, useState } from 'react'
import { MoveWarning, setSessionStatus, undoChange } from '../api'
import { useStore } from '../store'
import type { Prescription, Session } from '../types'
import {
  actualRestBetweenSets, afterWorkout, exerciseBlocks, findSession, isMobility, fmtDay, fmtRest, fmtWork, focusLabel, isoDay, lastLoadFor,
  liftCue, scheme, steadyTime,
} from '../lib/plan'
import {
  asPrescribedEntries, deleteLog, deleteRemovesSession, errMsg, hasManualLog, moveSession, patchSession, saveLog, skipSession,
} from '../lib/sessionOps'
import { ActionSheet, Sheet } from './ui/Sheet'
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

/** Logging a workout after the fact: one exercise at a time (LogReview). */
export { LogSheet } from './LogReview'

/** A move the plan checks warn about, waiting for the athlete's call (MoveWarningHost). */
interface MoveAsk { session: Session; date: string; warning: string; otherDay: string | null }
const moveAsks = new Set<(ask: MoveAsk) => void>()

/** Put a workout on another day ("Do it today", "Move to another day"): the rest of the
 *  plan follows, and the toast says what else moved. A day the checks only warn about
 *  asks first (MoveWarningHost): do it anyway, or the day that works. Resolves true once
 *  it moved. */
export function useMoveWorkout(): (session: Session, date: string, anyway?: boolean) => Promise<boolean> {
  const { plan, replacePlan, reloadPlan, toast } = useStore()
  return async (session, date, anyway = false) => {
    if (!plan) return false
    try {
      const r = await moveSession(plan.id, session, date, anyway)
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
      if (e instanceof MoveWarning && moveAsks.size) {
        moveAsks.forEach((l) => l({ session, date, warning: e.warning, otherDay: e.otherDay }))
      } else {
        toast(errMsg(e), 'error')
      }
      return false
    }
  }
}

/** The athlete's call on a move the plan checks warn about: why in one sentence, then do
 *  it anyway (the later workouts make up for it) or take the day that works. A heads-up,
 *  not an error: nothing is refused. Mounted once, next to the toasts. */
export function MoveWarningHost() {
  const [ask, setAsk] = useState<MoveAsk | null>(null)
  const [busy, setBusy] = useState(false)
  const move = useMoveWorkout()
  useEffect(() => {
    const l = (a: MoveAsk) => setAsk(a)
    moveAsks.add(l)
    return () => { moveAsks.delete(l) }
  }, [])
  if (!ask) return null
  const today = ask.date === isoDay()
  const day = fmtDay(ask.date, { weekday: 'long', day: 'numeric', month: 'long' })
  const close = () => setAsk(null)
  const go = (date: string, anyway: boolean) => {
    setBusy(true)
    void move(ask.session, date, anyway).finally(() => { setBusy(false); setAsk(null) })
  }
  const other = ask.otherDay
  const otherLabel = other ? fmtDay(other, { weekday: 'long', day: 'numeric', month: 'short' }) : ''
  return (
    <Sheet
      title={today ? t`Do it today?` : t`Move it to ${day}?`}
      onClose={close}
      footer={
        <div className="sheet-actions">
          <button className="btn primary block" disabled={busy} onClick={() => go(ask.date, true)}>
            {today ? <Trans>Do it today anyway</Trans> : <Trans>Move it anyway</Trans>}
          </button>
          {other && (
            <button className="btn block" disabled={busy} onClick={() => go(other, false)}>
              {t`${otherLabel} instead`}
            </button>
          )}
        </div>
      }
    >
      <p data-testid="move-warning">{ask.warning}</p>
    </Sheet>
  )
}

/** A planned workout on a later day: it can be done today instead. */
export function canDoToday(s: Session, offline: boolean): boolean {
  return !offline && (s.status === 'planned' || s.status === 'synced') && s.date > isoDay()
}

/** A loaded exercise with no starting weight yet: "Pick a weight …" (so "I know my
 *  weights" can help). */
/** The log button next to Start: logging is for a workout already done, so it says that
 *  ("Log workout" beside "Start workout" read as two ways to do the same thing;
 *  "Already done" left people asking done where, "Log what I did" whether to log as they go). */
export function alreadyDone(): string {
  return t({ context: 'log a workout already done, next to Start', message: 'Already did it? Log it' })
}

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
  const session = (plan && findSession(plan, given.id)) || given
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
  const { main, after: afterList } = afterWorkout(session)
  const blocks = exerciseBlocks(session, main)
  const sets = main.reduce((n, p) => n + p.sets, 0)
  const hasWhy = (session.why?.length ?? 0) > 0 || session.prescriptions.some((p) => (p.why?.length ?? 0) > 0)
  const shared = sharedCue(main)
  // A stretch stays as the coach picked it (one per body area): no swap.
  const swappable = !offline && !isMobility(session) && (session.status === 'planned' || session.status === 'synced')
  // A sheet opened from this one: Back returns here, Close closes both (one tap gets out).
  if (why) return <WhySheet title={why.title} sections={why.sections} onClose={onClose} onBack={() => setWhy(null)} />
  if (weights) return <KnownWeightsSheet onClose={onClose} onBack={() => setWeights(false)} />
  if (warmUpOpen && session.warm_up) return <WarmUpSheet warmUp={session.warm_up} figures={figures} onClose={onClose} onBack={() => setWarmUpOpen(false)} />
  if (swapFor) {
    return <SwapSheet session={session} presc={swapFor} onClose={onClose} onBack={() => setSwapFor(null)} onDone={() => { setSwapFor(null); setHowTo(null) }} />
  }
  if (howTo) {
    const p = howTo
    const options = session.status !== 'done'
      ? [p.easier && t`Too hard? Try ${p.easier.display_name}`, p.harder && t`Too easy? Try ${p.harder.display_name}`].filter(Boolean)
      : []
    return (
      <HowToSheet exerciseId={p.exercise_id} name={p.display_name} onClose={onClose} onBack={() => setHowTo(null)}>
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
        <>
        <div className="row-end upnext-actions" style={{ marginTop: 0 }}>
          {!doToday && !startable && (
            <button className={`btn ${session.status === 'done' ? 'secondary' : 'primary'}`} onClick={onLog}>
              {session.status === 'done' ? t`Edit log` : t`Log workout`}
            </button>
          )}
          {startable && (
            <button className="btn primary" onClick={() => onStart?.(session)}>{t({ context: 'workout card button', message: 'Start workout' })}</button>
          )}
          {doToday && (
            <button
              className="btn primary"
              disabled={moving}
              onClick={() => { setMoving(true); void move(session, isoDay()).finally(() => setMoving(false)) }}
            >
              {moving ? t`Moving…` : t`Do it today`}
            </button>
          )}
        </div>
        {/* Today's, not done: one main action (Start); logging a workout done without the
            app is a link under it. */}
        {startable && <button className="why-link log-after" onClick={onLog}>{alreadyDone()}</button>}
        </>
      ) : undefined}
    >
      <p className="wo-sum num">
        {session.estimated_minutes != null && <><b><Trans>~{session.estimated_minutes} min</Trans></b><span className="sep">·</span></>}
        {isMobility(session)
          ? plural(main.length, { one: '# stretch', other: '# stretches' })
          : <>{plural(main.length, { one: '# exercise', other: '# exercises' })}<span className="sep">·</span>{plural(sets, { one: '# set', other: '# sets' })}</>}
      </p>
      {session.load_note && session.status !== 'done' && <p className="load-note">{session.load_note}</p>}
      {session.change && session.status !== 'done' && session.change.lines.length > 0 && (
        <div className="wo-changed" data-testid="workout-changed">
          <p className="wo-changed-head"><Icon name="sync" size={14} /> <Trans>Changed</Trans></p>
          {session.change.lines.map((l) => <p key={l} className="change-line">{l}</p>)}
        </div>
      )}
      {shared && <p className="wo-cue wo-shared" data-testid="shared-cue">{sharedLine(shared, main)}</p>}
      {(hasWhy || askWeights) && (
        <div className="link-row">
          {hasWhy && <button className="why-link" onClick={whyWorkout}><Trans>Why this workout?</Trans></button>}
          {askWeights && (
            <button className="why-link" onClick={() => setWeights(true)}>
              {/* Every row already shows a first guess: the link changes it, it isn't a step to do first. */}
              {main.some((p) => p.guess_kg != null) ? t`Add the weights you usually lift` : t`Set starting weights`}
            </button>
          )}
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
                : superset && <p className="wo-meta"><Trans>Back to back</Trans></p>}
              {block.map((p) => {
                const prev = plan ? lastLoadFor(plan, p.display_name, session.date) : null
                const cue = ownCue(p, shared)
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
                        {cue && <span className="wo-cue">{cue}</span>}
                        {meta.length > 0 && <span className="wo-meta num">{meta.join(' · ')}</span>}
                        {p.notes && <span className="wo-meta">{p.notes}</span>}
                      </span>
                      {!swappable && <Icon name="chevron" size={16} className="wo-chev" />}
                    </button>
                    {/* Swapping is right on the row, where people look for it. */}
                    {swappable && (
                      <button className="wo-swap" aria-label={t`Swap ${p.display_name}`} data-testid="row-swap" onClick={() => setSwapFor(p)}>
                        <Icon name="swap" size={18} />
                        {/* Named under the icon: alone, the arrows left people guessing. */}
                        <span className="wo-swap-label" aria-hidden>{t({ context: 'swap an exercise, word under the icon', message: 'Swap' })}</span>
                      </button>
                    )}
                  </div>
                )
              })}
              {blockRest && <p className="wo-meta wo-rest num">{blockRest}</p>}
            </li>
          )
        })}
        {afterList.length > 0 && (
          <li className="wo-block wo-after" data-testid="wo-after">
            <p className="wo-meta">{t`After your workout`}</p>
            {afterList.map((p) => {
              const figure = figures?.[p.exercise_id]
              const a = p.actuals.length ? p.actuals[p.actuals.length - 1] : null
              return (
                <div className="wo-ex" key={p.id}>
                  <button className="wo-row" aria-label={t`How to do ${p.display_name}`} onClick={() => setHowTo(p)}>
                    <span className="wo-thumb">{figure ? <FigureThumb movement={figure} /> : <Icon name="dumbbell" size={20} />}</span>
                    <span className="wo-main">
                      <span className="wo-line">
                        <span className="ex-name"><span className="ex-title">{p.display_name}</span></span>
                        <span className="ex-scheme num">{a?.duration_seconds ? fmtWork(a.duration_seconds) : steadyTime(p)}</span>
                      </span>
                      <span className="wo-cue">{liftCue(p)}</span>
                    </span>
                    <Icon name="chevron" size={16} className="wo-chev" />
                  </button>
                </div>
              )
            })}
          </li>
        )}
      </ol>
    </Sheet>
  )
}

/** What most exercises share, said once above the list instead of on every row: the effort
 *  ("stop when you could do 2 to 3 more"), or a whole cue that names no weight ("Pick a
 *  weight you could lift 2 to 3 more times than the reps shown"). A weight is never shared:
 *  it belongs to its exercise, so every row keeps its own ("Try 14 kg per dumbbell first").
 *  Null when nothing is shared by two or more exercises. */
export function sharedCue(ps: Prescription[]): string | null {
  const counts = new Map<string, number>()
  for (const p of ps) {
    const c = liftCue(p)
    const part = p.effort && c.endsWith(` · ${p.effort}`) ? p.effort
      : p.start_kg == null && p.guess_kg == null ? c : null
    if (part) counts.set(part, (counts.get(part) ?? 0) + 1)
  }
  let best: string | null = null
  let n = 1
  for (const [c, k] of counts) if (k > n) { best = c; n = k }
  return best
}

/** A row's own cue once the shared one is said above the list: nothing when it is the same,
 *  the weight alone when the shared part is its effort ("Try 14 kg per dumbbell first"). */
export function ownCue(p: Prescription, shared: string | null): string | null {
  const c = liftCue(p)
  if (!shared) return c
  if (c === shared) return null
  return c.endsWith(` · ${shared}`) ? c.slice(0, -(shared.length + 3)) : c
}

/** The shared line as a sentence of its own. The effort says it is for every set ("Every
 *  set: stop when you could do 2 to 3 more"): alone, "Stop when…" read as ending the
 *  workout. A whole cue ("Pick a weight…") stands as it is. */
function sharedLine(shared: string, ps: Prescription[]): string {
  if (ps.some((p) => p.effort === shared)) return t`Every set: ${shared}`
  return shared.charAt(0).toLocaleUpperCase() + shared.slice(1)
}

/** The rest for one block, in one line: "Rest 2:30" when the rest before the next exercise
 *  is the same as between sets (the usual case), else "Rest 1:30 · 3:00 before next exercise";
 *  a pair or circuit says it as one set of each, then the rest. Adds the rest the watch recorded. */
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
      // Said as what to do: a set of each, then the rest. The pause inside the round is
      // named only when there is one (back to back is the block's heading).
      const pauses = block.slice(0, -1).map((p) => p.rest_after_seconds ?? 0)
      const pause = pauses.length && pauses.every((x) => x === pauses[0]) ? pauses[0] : null
      const p = pause ? fmtRest(pause) : ''
      // A different rest before the next exercise is said in the same sentence, so it's
      // clear which rest is when ("1:30 · 2:00 before next exercise" wasn't).
      const a = after && after !== between ? fmtRest(after) : null
      if (a) {
        line = pause
          ? t`One set of each with ${p} between. Rest ${r} between rounds, ${a} before the next exercise`
          : t`One set of each. Rest ${r} between rounds, ${a} before the next exercise`
      } else line = pause ? t`One set of each with ${p} between, then rest ${r}` : t`One set of each, then rest ${r}`
    }
  }
  const parts = [line]
  if (after && after !== between && !(superset && line)) {
    const a = fmtRest(after)
    parts.push(line ? t`${a} after the last set` : t`Rest ${a} before next exercise`)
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
  if (session.status === 'skipped' && session.date >= isoDay()) {
    // A rest day now: the only thing to do is change their mind.
    return (
      <ActionSheet
        title={fmtDay(session.date, { weekday: 'long', day: 'numeric', month: 'long' })}
        onClose={onClose}
        actions={offline ? [] : [{ label: t`Bring the workout back`, onClick: () => {
          replacePlan(patchSession(plan, session.id, { status: 'planned' }))
          void run(() => setSessionStatus(planId, session.id, 'planned'), t`Workout back on ${fmtDay(session.date, { weekday: 'long' })}`)
        } }]}
      />
    )
  }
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
