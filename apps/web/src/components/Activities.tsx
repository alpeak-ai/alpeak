import { useEffect, useState } from 'react'
import { deleteActivity, getActivities, undoChange } from '../api'
import { errMsg, hasManualLog } from '../lib/sessionOps'
import { useStore } from '../store'
import type { Activity, Plan, Session } from '../types'
import { addDays, allSessions, focusLabel, fmtDay, trainedOn, walkSessions, weekStart } from '../lib/plan'
import { muscleName } from '../lib/muscles'
import { intlLocale } from '../i18n'
import { Icon } from './ui/Icon'
import { Sheet } from './ui/Sheet'
import { t } from '@lingui/core/macro'
import { Trans } from '@lingui/react/macro'

/** The workouts that came in from a watch or phone over the plan's dates. Reloaded when
 *  the plan is reloaded (a sync marks workouts done, one was deleted) and when a sync
 *  ends. Empty while offline, before sign-in or on an older server: it's extra information. */
export function usePlanActivities(plan: Plan | null): Activity[] {
  const { offline, syncJob } = useStore()
  const [list, setList] = useState<Activity[]>([])
  const sessions = plan ? allSessions(plan) : []
  const days = sessions.map((s) => s.date).sort()
  // From the Monday of its first week (the week list shows whole weeks), or earlier when a
  // workout was done before its planned day: one done on the Sunday before the plan starts
  // counts as Monday's, and its row shows where it came from.
  const trained = sessions.map(trainedOn).filter((d): d is string => !!d).sort()
  const first = [days[0], trained[0]].filter(Boolean).sort()[0]
  const start = first ? weekStart(first) : undefined
  const end = days.length ? addDays(weekStart(days[days.length - 1]), 6) : undefined
  const synced = syncJob && syncJob.state !== 'running' ? syncJob.id : null
  useEffect(() => {
    if (!plan || !start || offline) return
    let live = true
    void getActivities({ start, end, planId: plan.id }).then((a) => { if (live) setList(a) })
    return () => { live = false }
  }, [plan, start, end, offline, synced])
  return plan ? list : []
}

/** Garmin's sport keys ("strength_training", "trail_running") as one word for the icon. */
function sportIcon(a: { kind: string; sport: string | null; name: string | null }): string {
  const s = `${a.sport ?? ''} ${a.name ?? ''}`.toLowerCase()
  if (a.kind === 'strength') return 'dumbbell'
  if (/hik|ski|climb|boulder|mountain/.test(s)) return 'mountain'
  if (/run|walk|trail/.test(s)) return 'run'
  return 'heart'
}

export function activityTitle(a: { name: string | null }): string {
  return a.name || t`Workout`
}

type Sourced = { source_name?: string; source?: string; device?: string | null }

/** Where it came from, with the device when the provider names it: "Garmin Forerunner 965",
 *  else "Garmin". Some providers ask for this credit wherever their data shows. */
export function sourceLabel(a: Sourced): string {
  const from = a.source_name ?? a.source ?? ''
  const device = a.device?.trim()
  if (!device) return from
  return device.toLowerCase().startsWith(from.toLowerCase()) ? device : `${from} ${device}`
}

/** "45 min · Garmin Forerunner 965" */
export function activityMeta(a: { minutes: number | null } & Sourced): string {
  return [a.minutes ? t`${a.minutes} min` : '', sourceLabel(a)].filter(Boolean).join(' · ')
}

function weekday(d: string): string {
  return fmtDay(d, { weekday: 'long' })
}

/** One plain line on what it meant for the plan. */
export function activityEffect(a: Activity, sessions: Session[], walks = false): string {
  const counted = a.session_id ? sessions.find((s) => s.id === a.session_id) : undefined
  if (counted) {
    const name = focusLabel(counted.focus)
    return counted.date === a.day
      ? t`Counted as your ${name} workout.`
      : t`Counted as your ${name} workout planned on ${weekday(counted.date)}.`
  }
  const eased = a.eased ? sessions.find((s) => s.id === a.eased?.session_id) : undefined
  if (a.eased && eased) {
    const name = focusLabel(eased.focus)
    return eased.date === a.day
      ? t`Outside your plan, so today's ${name} workout is lighter for the muscles it worked.`
      : t`Outside your plan, so ${weekday(eased.date)}'s ${name} workout is lighter for the muscles it worked.`
  }
  const next = a.overlap ? sessions.find((s) => s.id === a.overlap?.session_id) : undefined
  if (a.overlap && next) {
    const muscles = new Intl.ListFormat(intlLocale(), { type: 'conjunction' }).format(a.overlap.muscles.map(muscleName))
    const name = focusLabel(next.focus)
    return next.date === a.day
      ? t`Outside your plan. It worked your ${muscles}, which today's ${name} workout trains too.`
      : t`Outside your plan. It worked your ${muscles}, which ${weekday(next.date)}'s ${name} workout trains too.`
  }
  return walks && a.moving ? t`Outside your plan. It adds to your moving minutes this week.` : t`Outside your plan. Nothing to change.`
}

/** An imported workout outside the plan, on its day in the week list. */
export function ActivityRow({ a, sessions, onOpen }: { a: Activity; sessions: Session[]; onOpen: () => void }) {
  return (
    <div className="srow activity">
      <button className="srow-main" onClick={onOpen} title={activityEffect(a, sessions)}>
        <span className="srow-date">
          <span className="dow">{fmtDay(a.day, { weekday: 'short' })}</span>
          <span className="dnum num">{fmtDay(a.day, { day: 'numeric' })}</span>
        </span>
        <span className="srow-body">
          <span className="srow-title">{activityTitle(a)}</span>
          <span className="srow-sub">{activityMeta(a)}</span>
        </span>
        <span className="activity-icon" aria-hidden="true"><Icon name={sportIcon(a)} size={18} /></span>
      </button>
    </div>
  )
}

/** "Delete it?" for an imported workout. `counted`: the plan workout it ticked off. */
export function DeleteActivitySheet({ a, counted, onClose }: { a: Activity; counted?: Session; onClose: () => void }) {
  const { reloadPlan, reloadProfile, toast } = useStore()
  const [busy, setBusy] = useState(false)
  const reopens = !!counted && !hasManualLog(counted)
  const name = focusLabel(counted?.focus ?? '')
  const del = async () => {
    setBusy(true)
    try {
      await deleteActivity(a.id)
      await reloadPlan()
      void reloadProfile()
      toast(reopens ? t`Workout deleted, ${name} is back on your plan` : t`Workout deleted`)
      onClose()
    } catch (e) {
      toast(errMsg(e), 'error')
      setBusy(false)
    }
  }
  return (
    <Sheet
      title={counted ? t`Delete the recorded workout?` : t`Delete workout?`}
      onClose={onClose}
      footer={
        <div className="row-end" style={{ marginTop: 0 }}>
          <button className="btn secondary" disabled={busy} onClick={onClose}><Trans>Cancel</Trans></button>
          <button className="btn danger" disabled={busy} onClick={() => void del()}>{busy ? t`Deleting…` : t`Delete`}</button>
        </div>
      }
    >
      <p className="sub activity-when">{counted ? '' : `${activityTitle(a)} · `}{fmtDay(a.day)} · {activityMeta(a)}</p>
      <p className="activity-effect">
        <Trans>It leaves Alpeak for good: the next sync won't bring it back.</Trans>
        {counted && <>{' '}{reopens
          ? t`Your ${name} workout will go back to not done.`
          : t`The sets you logged yourself stay.`}</>}
      </p>
    </Sheet>
  )
}

/** Tapped: what it was, and what it meant for the plan. */
export function ActivitySheet({ a, sessions, onClose, onAsk }: {
  a: Activity; sessions: Session[]; onClose: () => void; onAsk?: (text: string) => void
}) {
  const time = new Date(a.start).toLocaleTimeString(intlLocale(), { hour: '2-digit', minute: '2-digit', timeZone: 'UTC' })
  const { plan, offline, replacePlan, toast } = useStore()
  const [deleting, setDeleting] = useState(false)
  const [undone, setUndone] = useState(false)
  const next = a.overlap ? sessions.find((s) => s.id === a.overlap?.session_id) : undefined
  const canUndo = !undone && !!plan && a.eased?.undo_version != null && plan.version === a.eased.undo_version
  const undo = async () => {
    if (!plan || a.eased?.undo_version == null) return
    try {
      replacePlan(await undoChange(plan.id, a.eased.undo_version))
      setUndone(true)
    } catch (e) { toast(errMsg(e), 'error') }
  }
  const ask = next && !a.eased && onAsk
    ? () => onAsk((a.minutes ? t`I did “${activityTitle(a)}” (${a.minutes} min) on ${weekday(a.day)}. Should I change ${weekday(next.date)}'s workout?` : t`I did “${activityTitle(a)}” on ${weekday(a.day)}. Should I change ${weekday(next.date)}'s workout?`))
    : null
  if (deleting) return <DeleteActivitySheet a={a} onClose={onClose} />
  return (
    <Sheet
      title={activityTitle(a)}
      onClose={onClose}
      footer={ask ? <button className="btn secondary block" onClick={ask}><Trans>Ask the coach</Trans></button> : undefined}
    >
      <p className="sub activity-source">{sourceLabel(a)}</p>
      <p className="sub activity-when">
        {fmtDay(a.day, { weekday: 'long', day: 'numeric', month: 'long' })} · {time}
        {a.minutes ? ` · ${t`${a.minutes} min`}` : ''}
      </p>
      <p className="activity-effect">{undone ? t`Outside your plan. Nothing to change.` : activityEffect(a, sessions, !!plan && walkSessions(plan).length > 0)}</p>
      {canUndo && <div className="row-end"><button className="btn ghost small" onClick={() => void undo()}><Trans>Undo</Trans></button></div>}
      {!offline && <div className="link-row"><button className="why-link" onClick={() => setDeleting(true)}>{t`Delete workout`}</button></div>}
    </Sheet>
  )
}

/** "Via Garmin Forerunner 965 · 50 min": a plan workout counted from an imported one. */
export function viaLine(a: Activity): string {
  return [t`Via ${sourceLabel(a)}`, a.minutes ? t`${a.minutes} min` : ''].filter(Boolean).join(' · ')
}

/** The imported workout a plan workout was counted from, by session id. */
export function countedFrom(activities: Activity[]): Map<string, Activity> {
  return new Map(activities.filter((a) => a.session_id).map((a) => [a.session_id as string, a]))
}
