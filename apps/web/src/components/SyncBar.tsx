import { useEffect, useState } from 'react'
import { useStore } from '../store'
import type { SyncJob, SyncStageStatus } from '../types'
import { Icon } from './ui/Icon'
import { Sheet } from './ui/Sheet'
import { activityTitle, sourceLabel } from './Activities'
import { fmtDay } from '../lib/plan'
import { plural, t } from '@lingui/core/macro'
import { Trans } from '@lingui/react/macro'

type Stage = SyncJob['stages'][number]

/** Workouts go to an account (Garmin Connect™), not straight to a watch: say which. */
function title(j: SyncJob): string {
  const one = j.kind === 'push' && !!j.session_id
  const to = j.target
  if (j.state === 'running') {
    if (j.kind !== 'push') return t`Syncing`
    if (one) return to ? t`Sending workout to ${to}` : t`Sending workout`
    return to ? t`Sending plan to ${to}` : t`Sending plan`
  }
  if (j.state === 'failed') return j.kind === 'push' ? t`Sending failed` : t`Sync failed`
  if (j.state === 'partial') return j.kind === 'push' ? t`Sent, with issues` : t`Synced, with issues`
  if (j.kind !== 'push') return t`Synced`
  if (one) return to ? t`Workout sent to ${to}` : t`Workout sent`
  return to ? t`Plan sent to ${to}` : t`Plan sent`
}

/** 0..1 across the stages that run (skipped ones don't count). */
function fraction(j: SyncJob): number {
  const live = j.stages.filter((s) => s.status !== 'skipped')
  if (!live.length) return 1
  const sum = live.reduce((n, s) => {
    if (s.status === 'running') return n + (s.total ? s.done / s.total : 0.3)
    return n + (s.status === 'pending' ? 0 : 1)
  }, 0)
  return Math.min(1, sum / live.length)
}

function current(j: SyncJob): Stage | undefined {
  return j.stages.find((s) => s.status === 'running') ?? j.stages.find((s) => s.status === 'error')
}

function stageLine(s: Stage): string {
  return s.total ? `${s.label} · ${s.done}/${s.total}` : s.label
}

function useElapsed(j: SyncJob): string {
  const [now, setNow] = useState(() => Date.now())
  useEffect(() => {
    if (j.state !== 'running') return
    const t = setInterval(() => setNow(Date.now()), 1000)
    return () => clearInterval(t)
  }, [j.state])
  const end = j.finished_at ? Date.parse(j.finished_at) : now
  const s = Math.max(0, Math.round((end - Date.parse(j.started_at)) / 1000))
  return s < 60 ? `${s}s` : `${Math.floor(s / 60)}m ${String(s % 60).padStart(2, '0')}s`
}

/** Persistent strip above the tab bar while a sync runs, then its outcome. */
export function SyncBar() {
  const { syncJob } = useStore()
  const [open, setOpen] = useState(false)
  if (!syncJob) return null
  return (
    <>
      <SyncStrip job={syncJob} onOpen={() => setOpen(true)} />
      {open && <SyncSheet job={syncJob} onClose={() => setOpen(false)} />}
    </>
  )
}

function SyncStrip({ job, onOpen }: { job: SyncJob; onOpen: () => void }) {
  const { dismissSync } = useStore()
  const elapsed = useElapsed(job)
  const cur = current(job)
  const sub = job.state === 'running'
    ? (cur ? stageLine(cur) : t`Starting…`)
    : job.state === 'failed'
      ? job.error ?? t`Unknown error`
      : job.state === 'partial'
        ? `${plural(job.warnings.length, { one: '# issue', other: '# issues' })} · ${job.summary}`
        : job.summary
  return (
    <div className={`syncbar ${job.state}`} role="status" aria-live="polite">
      <button className="syncbar-main" onClick={onOpen} aria-label={t`${title(job)}. Show details`}>
        <span className="syncbar-icon">
          {job.state === 'running' ? <span className="spinner" /> : <Icon name={job.state === 'succeeded' ? 'check' : 'alert'} size={18} />}
        </span>
        <span className="grow">
          <span className="syncbar-title">{title(job)}<span className="syncbar-time num">{elapsed}</span></span>
          <span className="syncbar-sub">{sub}</span>
        </span>
        <Icon name="chevron" size={18} className="dim" />
      </button>
      {job.state !== 'running' && (
        <button className="icon-btn" onClick={dismissSync} aria-label={t`Dismiss`}><Icon name="close" size={18} /></button>
      )}
      {job.state === 'running' && (
        <span className="syncbar-progress" aria-hidden="true"><span style={{ width: `${Math.round(fraction(job) * 100)}%` }} /></span>
      )}
    </div>
  )
}

const MARK: Record<SyncStageStatus, string> = {
  pending: '', running: '', done: 'check', warning: 'alert', error: 'close', skipped: 'minus',
}

function SyncSheet({ job, onClose }: { job: SyncJob; onClose: () => void }) {
  const { startSync, plan, dismissSync } = useStore()
  const elapsed = useElapsed(job)
  const retry = job.state !== 'running' && job.trigger === 'manual'
  return (
    <Sheet
      title={title(job)}
      onClose={onClose}
      footer={job.state === 'running' ? undefined : (
        <div className="row-end">
          <button className="btn ghost" onClick={() => { dismissSync(); onClose() }}><Trans>Close</Trans></button>
          {retry && job.state !== 'succeeded' && (
            <button className="btn primary" onClick={() => { onClose(); void startSync(job.kind === 'push' ? 'push' : 'sync', plan?.id, job.session_id ?? undefined) }}><Trans>Try again</Trans></button>
          )}
        </div>
      )}
    >
      <p className="sync-meta num">
        {job.state === 'running' ? t`Running · ${elapsed}` : job.state === 'failed' ? t`Stopped after ${elapsed}` : t`Finished after ${elapsed}`}
        {job.trigger === 'scheduled' && ' · ' + t`automatic`}
      </p>
      <ol className="sync-steps">
        {job.stages.map((s) => (
          <li key={s.key} className={`sync-step ${s.status}`}>
            <span className="sync-mark">
              {s.status === 'running' ? <span className="spinner" /> : MARK[s.status] ? <Icon name={MARK[s.status]} size={14} /> : null}
            </span>
            <span className="grow">
              <span className="sync-label">
                {s.label}
                {s.status === 'running' && s.total > 0 && <span className="num dim"> {s.done}/{s.total}</span>}
              </span>
              {s.detail && <span className="sync-detail">{s.detail}</span>}
              {s.status === 'running' && s.total > 0 && (
                <span className="syncbar-progress inline"><span style={{ width: `${Math.round((s.done / s.total) * 100)}%` }} /></span>
              )}
            </span>
          </li>
        ))}
      </ol>
      {job.error && !job.stages.some((s) => s.status === 'error' && s.detail === job.error) && <div className="sync-error"><Icon name="alert" size={16} /><span>{job.error}</span></div>}
      {job.warnings.length > 0 && (
        <div className="sync-warnings">
          <h3><Trans>Issues</Trans></h3>
          <ul>{job.warnings.map((w) => <li key={w}>{w}</li>)}</ul>
        </div>
      )}
      {job.state !== 'running' && job.summary && <p className="sync-summary">{job.summary}</p>}
      {job.state !== 'running' && (job.activities?.length ?? 0) > 0 && (
        <div className="recent-activities">
          <h3><Trans>What came in</Trans></h3>
          <ul className="plain-list">
            {job.activities?.map((a, i) => (
              <li key={i}>
                <span className="grow">{activityTitle(a)}</span>
                <span className="dim num">{[fmtDay(a.day), a.minutes ? t`${a.minutes} min` : '', sourceLabel(a)].filter(Boolean).join(' · ')}</span>
              </li>
            ))}
          </ul>
        </div>
      )}
    </Sheet>
  )
}
