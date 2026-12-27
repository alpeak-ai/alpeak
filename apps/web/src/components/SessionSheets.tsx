import { useEffect, useState } from 'react'
import { setSessionStatus, undoChange } from '../api'
import { useStore } from '../store'
import { useLifeActions } from './LifeCard'
import type { Activity, Prescription, Session } from '../types'
import { formatNumber } from '../i18n'
import {
  actualRestBetweenSets, actualScheme, lastActual, afterWorkout, exerciseBlocks, findSession, isMobility, isRoutine, fmtDay, fmtRest, fmtWork, focusLabel, isoDay, lastLoadFor,
  liftCue, oneSet, scheme, steadyTime,
} from '../lib/plan'
import {
  asPrescribedEntries, deleteLog, deleteRemovesSession, errMsg, hasManualLog, moveSession, patchSession, saveLog, skipSession,
} from '../lib/sessionOps'
import { DeleteActivitySheet } from './Activities'
import { ActionSheet, Sheet } from './ui/Sheet'
import { WhySheet, type WhySection } from './WhySheet'
import { KnownWeightsSheet } from './KnownWeights'
import { afterWorkoutSaved } from './Feedback'
import { HowToSheet } from './HowToSheet'
import { SwapSheet } from './SwapSheet'
import { WarmUpRow, WarmUpSheet, lighterLine } from './WarmUp'
import { useFeature } from '../lib/features'
import { Icon } from './ui/Icon'
import { FigureThumb } from '../figure/Figure'
import type { Movement } from '../figure/skeleton'
import { plural, t } from '@lingui/core/macro'
import { Trans } from '@lingui/react/macro'

/** Logging a workout after the fact: one exercise at a time (LogReview). */
export { LogSheet } from './LogReview'

/** Put a workout on another day ("Do it today", "Move to another day"): the rest of the
 *  plan follows, and the toast says what else moved, with a heads-up when the day strains
 *  the week. Resolves true once it moved. */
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
  const look = useFeature('new_look')
  const askWeights = session.status !== 'done' && !offline && session.prescriptions.some(needsWeight)
  const startable = !!onStart && session.status !== 'done' && session.date === isoDay()
  const doToday = canDoToday(session, offline)
  const { main, after: afterList } = afterWorkout(session)
  const blocks = exerciseBlocks(session, main)
  // New look: the effort every exercise shares is said once, at the top.
  const effort = look && main.length > 1 && main.every((p) => effortOf(p) === effortOf(main[0])) ? effortOf(main[0]) : null
  const sets = main.reduce((n, p) => n + p.sets, 0)
  const hasWhy = (session.why?.length ?? 0) > 0 || session.prescriptions.some((p) => (p.why?.length ?? 0) > 0)
  // A stretch stays as the coach picked it (one per body area), and a mobility workout
  // follows where they feel it: no swap.
  const swappable = !offline && !isMobility(session) && !isRoutine(session) && (session.status === 'planned' || session.status === 'synced')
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
      look={look ? { title: focusLabel(session.focus), small: session.date === isoDay() ? t`Today` : fmtDay(session.date) } : undefined}
      onClose={onClose}
      footer={session.status !== 'skipped' && (startable || doToday || !isRoutine(session)) ? (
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
        {startable && !isRoutine(session) && <button className="why-link log-after" onClick={onLog}>{alreadyDone()}</button>}
        </>
      ) : undefined}
    >
      <p className="wo-sum num">
        {session.estimated_minutes != null && <><b><Trans>~{session.estimated_minutes} min</Trans></b><span className="sep">·</span></>}
        {isMobility(session)
          ? plural(main.length, { one: '# stretch', other: '# stretches' })
          : isRoutine(session) ? plural(main.length, { one: '# exercise', other: '# exercises' })
          : <>{plural(main.length, { one: '# exercise', other: '# exercises' })}<span className="sep">·</span>{plural(sets, { one: '# set', other: '# sets' })}</>}
      </p>
      {effort && <p className="wo-effort">{t`Every set: ${effort}`}</p>}
      {session.load_note && session.status !== 'done' && <p className="load-note">{session.load_note}</p>}
      {session.change && session.status !== 'done' && session.change.lines.length > 0 && (
        <div className="wo-changed" data-testid="workout-changed">
          <p className="wo-changed-head"><Icon name="sync" size={14} /> <Trans>Changed</Trans></p>
          {session.change.lines.map((l) => <p key={l} className="change-line">{l}</p>)}
        </div>
      )}
      {(hasWhy || askWeights) && (
        <div className="link-row">
          {hasWhy && <button className="why-link" onClick={whyWorkout}><Trans>Why this workout?</Trans></button>}
          {askWeights && (
            <button className="why-link" onClick={() => setWeights(true)}>
              {/* Every row already shows a first guess: the link changes it, it isn't a step to do first. */}
              {main.some((p) => p.guess_kg != null) ? t`Add the weights you usually use` : t`Set starting weights`}
            </button>
          )}
        </div>
      )}
      <ol className="wo">
        {session.warm_up && session.status !== 'done' && (
          <WarmUpRow warmUp={session.warm_up} figures={figures} look={look} onOpen={() => setWarmUpOpen(true)} />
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
                const prevKg = plan ? lastLoadFor(plan, p.display_name, session.date) : null
                const prev = prevKg == null ? null : formatNumber(prevKg)
                const kg = look && session.status !== 'done' ? p.start_kg ?? p.guess_kg : null
                const cue = kg == null && !isRoutine(session) ? ownCue(p) : null
                const lighter = session.status !== 'done' ? session.lighter_sets?.[p.id] : undefined
                const lighterSets = lighter?.length ? lighterLine(lighter) : null
                // On its own line: next to the rest, the rest read as the one between warm-up sets.
                const warmUpSets = lighterSets ? (lighter?.length === 1 ? t`Warm-up set: ${lighterSets}` : t`Warm-up sets: ${lighterSets}`) : null
                const meta = [
                  !superset && !isRoutine(session) ? restLine(block, after) : null,
                  p.tempo ? t`tempo ${p.tempo}` : null,
                  prev != null && prevKg !== (p.start_kg ?? p.guess_kg) ? t`last ${prev} kg` : null,
                  p.planned_display_name ? t`done instead of ${p.planned_display_name}` : null,
                  p.added_in_log ? t`added when logged` : null,
                ].filter(Boolean)
                const figure = figures?.[p.exercise_id]
                const done = lastActual(p)
                const didLine = done ? actualScheme(done) : null
                return (
                  <div className="wo-ex" key={p.id}>
                    <button className="wo-row" aria-label={t`How to do ${p.display_name}`} onClick={() => setHowTo(p)}>
                      <span className="wo-thumb">{figure ? <FigureThumb id={p.exercise_id} movement={figure} /> : <Icon name="dumbbell" size={20} />}</span>
                      <span className="wo-main">
                        <span className="wo-line">
                          <span className="ex-name">
                            <span className="ex-title">{p.display_name}</span>
                          </span>
                        </span>
                        {/* "3 sets · 6–12 reps · 2–3 reps in reserve", then the weight: the
                            way fitness apps lay it out. */}
                        <span className="wo-scheme num" data-testid="wo-scheme">{[...(isRoutine(session) && p.sets === 1 ? oneSet(p) : scheme(p)).split(' · '), effort ? null : effortOf(p)].filter(Boolean).map((part, i) => <span key={i} className="nowrap">{i > 0 && <span className="wo-dot"> · </span>}{part}</span>)}</span>
                        {/* A done workout says what was done, under what was planned. */}
                        {session.status === 'done' && didLine && <span className="wo-meta num"><span className="ok">{t`Done: ${didLine}`}</span></span>}
                        {/* Done: the weight to try is past, what was used is above. */}
                        {cue && !didLine && <span className="wo-cue">{cue}</span>}
                        {warmUpSets && <span className="wo-meta num">{warmUpSets}</span>}
                        {meta.length > 0 && <span className="wo-meta num">{meta.join(' · ')}</span>}
                        {p.notes && <span className="wo-meta">{p.notes}</span>}
                      </span>
                      {kg != null && <span className="wo-kg num"><b>{p.start_kg == null && '~'}{formatNumber(kg)}</b> {p.load_per && !p.one_implement ? t`kg each` : t`kg`}</span>}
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
                    <span className="wo-thumb">{figure ? <FigureThumb id={p.exercise_id} movement={figure} /> : <Icon name="dumbbell" size={20} />}</span>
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

/** The effort on the row's sets line, when it isn't already part of a sentence of its own
 *  ("Pick a weight that leaves 2–3 reps in reserve" says it). */
function effortOf(p: Prescription): string | null {
  const c = liftCue(p)
  return p.effort && (c === p.effort || c.endsWith(` · ${p.effort}`)) ? p.effort : null
}

/** A row's weight line: the cue without the effort, which the sets line carries ("Try a
 *  14 kg dumbbell", "Bodyweight"); nothing when the cue was only the effort. */
export function ownCue(p: Prescription): string | null {
  const c = liftCue(p)
  const e = effortOf(p)
  if (!e) return c
  return c === e ? null : c.slice(0, -(e.length + 3))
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
          ? t`One set of each with ${p} between, then rest ${r}. After the last set, rest ${a}`
          : t`One set of each, then rest ${r}. After the last set, rest ${a}`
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

/** The per-session overflow menu: done as prescribed, move, skip, delete a log (the watch
 *  follows on the next Sync) or the imported workout it was counted `from`. */
export function SessionMenu({ session, from, onClose, onLog, onDetails }: { session: Session; from?: Activity; onClose: () => void; onLog: () => void; onDetails?: () => void }) {
  const { plan, offline, replacePlan, reloadPlan, reloadProfile, refreshPending, toast } = useStore()
  const [moving, setMoving] = useState(false)
  const [deleting, setDeleting] = useState(false)
  const [deletingFrom, setDeletingFrom] = useState(false)
  const [busy, setBusy] = useState(false)
  const [date, setDate] = useState(session.date)
  const move = useMoveWorkout()
  const life = useLifeActions()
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
    const last: Record<string, number | null> = {}
    for (const p of session.prescriptions) last[p.id] = lastLoadFor(plan, p.display_name, session.date)
    replacePlan(patchSession(plan, session.id, { status: 'done' }))
    try {
      const r = await saveLog(planId, session, asPrescribedEntries(session, last), offline)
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

  if (deletingFrom && from) return <DeleteActivitySheet a={from} counted={session} onClose={onClose} />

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
        ...(!isRoutine(session) ? [{ label: done ? t`Edit log` : t`Log workout`, onClick: onLog }] : []),
        ...(!done && !isRoutine(session) ? [{ label: t`Done as prescribed`, onClick: () => void asPrescribed() }] : []),
        ...(!offline ? [
          { label: t`Move to another day`, keepOpen: true, onClick: () => setMoving(true) },
        ] : []),
        ...(session.date === isoDay() && !done && !offline && life.on && !life.sick
          ? [{ label: t`I'm sick`, onClick: () => void life.sayingSick() }]
          : []),
        ...(session.status !== 'skipped' && !done && !offline
          ? [{ label: t`Skip workout`, danger: true, onClick: () => {
              replacePlan(patchSession(plan, session.id, { status: 'skipped' }))
              void run(() => skipSession(planId, session), t`Workout skipped`)
            } }]
          : []),
        ...(done && !manual && !offline
          ? [{ label: t`Mark as not done`, onClick: () => {
              void run(() => setSessionStatus(planId, session.id, 'planned'), t`Workout back on ${fmtDay(session.date, { weekday: 'long' })}`)
            } }]
          : []),
        ...(manual && !offline
          ? [{ label: deleteRemovesSession(session) ? t`Delete workout` : t`Delete log`, danger: true, keepOpen: true, onClick: () => setDeleting(true) }]
          : []),
        ...(from && !offline
          ? [{ label: t`Delete the recorded workout`, danger: true, keepOpen: true, onClick: () => setDeletingFrom(true) }]
          : []),
      ]}
    />
  )
}

const whyOf = (p: Prescription) => (p.why?.length ?? 0) > 0
