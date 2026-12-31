import { useEffect, useState } from 'react'
import type { MessageDescriptor } from '@lingui/core'
import { msg, t } from '@lingui/core/macro'
import { Trans } from '@lingui/react/macro'
import { useLingui } from '@lingui/react'
import { getAdminFeedback, getAdminUse } from '../api'
import type { AdminFeedback, AdminUse } from '../api'
import { intlLocale } from '../i18n'

/** Admin: how the app is used (totals only, app/coach/app_use.py) and what people said
 *  when asked how they like Alpeak (app/coach/feedback.py). */

const USE_NAMES: Record<string, MessageDescriptor> = {
  workout_logged: msg`Workouts logged`,
  live_workout_started: msg`Live workouts started`,
  coach_message: msg`Messages to the coach`,
  how_to_opened: msg`How-tos opened`,
  exercise_swapped: msg`Exercises swapped`,
  workout_moved: msg`Workouts moved`,
  workouts_moved_up: msg`Plan moved up`,
  workout_status_changed: msg`Workouts skipped or reopened`,
  change_undone: msg`Changes undone`,
  check_in: msg`Check-ins`,
  bests_saved: msg`Bests saved`,
  weights_saved: msg`Known weights saved`,
  event_added: msg`Trips and events added`,
  forecast_opened: msg`Forecasts opened`,
  progress_opened: msg`Progress opened`,
  profile_answered: msg`Profile questions answered`,
  log_deleted: msg`Logs deleted`,
  setup_restarted: msg`Started over`,
  data_downloaded: msg`Data downloads`,
  tab_today: msg`Today tab`,
  tab_plan: msg`Plan tab`,
  tab_coach: msg`Coach tab`,
  tab_profile: msg`Profile tab`,
  tab_settings: msg`Settings tab`,
}

function share(did: number, of: number): string {
  const pct = Math.round((100 * did) / of)
  return of ? t`${did} of ${of} (${pct}%)` : '–'
}

/** A row whose label says how many people it is about. */
function ofThose(label: string, { did, of }: { did: number; of: number }): [string, string] {
  return [label, `${did} (${Math.round((100 * did) / of)}%)`]
}

export function AdminUseCard() {
  const { _ } = useLingui()
  const [use, setUse] = useState<AdminUse | null>(null)
  const [failed, setFailed] = useState(false)
  useEffect(() => {
    let live = true
    getAdminUse().then((u) => live && setUse(u)).catch(() => live && setFailed(true))
    return () => { live = false }
  }, [])
  if (failed) return null
  if (!use) return <div className="card skeleton" style={{ height: 120 }} />
  // New features' own counts ("feature:<id>") show with the feature (Admin > Features).
  const totals = use.totals.filter((r) => !r.name.startsWith('feature:'))
  const visits = (use.came_from ?? []).filter((r) => r.opened || r.answered || r.saw_week)
  const members = (use.came_from ?? []).filter((r) => r.joined > 0)
  const rows: [string, string][] = [
    [t`Joined (7 / 30 days)`, `${use.joined_7d} / ${use.joined_30d}`],
    [t`Have a plan`, share(use.with_plan, use.members)],
    [t`Used the app (7 / 30 days)`, `${use.active_7d} / ${use.active_30d}`],
    ...(use.second_programme?.of ? [ofThose(t`Of the ${use.second_programme.of} who finished a programme, started the next`, use.second_programme)] : []),
    ...(use.back_after_break?.of ? [ofThose(t`Of the ${use.back_after_break.of} who stopped for over 2 weeks, came back`, use.back_after_break)] : []),
  ]
  return (
    <section className="card admin-card" data-testid="admin-use">
      <div className="admin-head"><h3><Trans>How it's used</Trans></h3></div>
      <dl className="admin-kv">
        {rows.map(([k, v]) => <div key={k}><dt>{k}</dt><dd className="num nowrap">{v}</dd></div>)}
      </dl>
      {(use.by_joining_week?.length ?? 0) > 0 && (
        <>
          <h4><Trans>Who keeps training</Trans></h4>
          <p className="hint"><Trans>By the week they joined: how many did a workout in their 1st, 2nd, 4th, 8th and 12th week (the 1st is their first 7 days), and in the last 7 days. A dash means not all of them have got that far yet.</Trans></p>
          <table className="admin-use-table who-stays" data-testid="admin-who-stays">
            <thead>
              <tr>
                <th className="who-stays-week" rowSpan={2}><Trans>Week they joined</Trans></th>
                <th className="num" rowSpan={2}><Trans>People</Trans></th>
                <th className="who-stays-weeks" colSpan={5}><Trans>Their week</Trans></th>
                <th className="num" rowSpan={2}><Trans>Last 7 days</Trans></th>
              </tr>
              <tr>{[1, 2, 4, 8, 12].map((n) => <th key={n} className="num">{n}</th>)}</tr>
            </thead>
            <tbody>
              {use.by_joining_week!.map((w) => (
                <tr key={w.week}>
                  <td>{new Date(w.week + 'T12:00:00').toLocaleDateString(intlLocale(), { day: 'numeric', month: 'short' })}</td>
                  <td className="num">{w.joined}</td>
                  {w.trained.map((n, i) => <td key={i} className="num">{n ?? '–'}</td>)}
                  <td className="num">{w.lately}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </>
      )}
      {totals.length > 0 && (
        <table className="admin-use-table">
          <thead><tr><th /><th className="num"><Trans>7 days</Trans></th><th className="num"><Trans>30 days</Trans></th></tr></thead>
          <tbody>
            {totals.map((r) => (
              <tr key={r.name}>
                <td>{USE_NAMES[r.name] ? _(USE_NAMES[r.name]) : r.name}</td>
                <td className="num">{r.last_7_days}</td>
                <td className="num">{r.last_30_days}</td>
              </tr>
            ))}
          </tbody>
        </table>
      )}
      {visits.length > 0 && (
        <>
          <h4><Trans>How far visitors from each ad get (all time)</Trans></h4>
          <table className="admin-use-table" data-testid="admin-link-steps">
            <thead><tr><th /><th className="num"><Trans>Opened the app</Trans></th><th className="num"><Trans>Finished the questions</Trans></th><th className="num"><Trans>Saw their week</Trans></th><th className="num"><Trans context="how many people">Joined</Trans></th></tr></thead>
            <tbody>
              {visits.map((r) => (
                <tr key={r.ref}>
                  <td className="nowrap">{r.ref}</td>
                  <td className="num">{r.opened}</td>
                  <td className="num">{r.answered}</td>
                  <td className="num">{r.saw_week}</td>
                  <td className="num">{r.joined}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </>
      )}
      {members.length > 0 && (
        <>
          <h4><Trans>Where members come from (all time)</Trans></h4>
          <table className="admin-use-table" data-testid="admin-came-from">
            <thead><tr><th /><th className="num"><Trans context="how many people">Joined</Trans></th><th className="num"><Trans>Have a plan</Trans></th><th className="num"><Trans>Paying</Trans></th></tr></thead>
            <tbody>
              {members.map((r) => (
                <tr key={`${r.ref ?? ''}|${r.platform}`}>
                  {/* A link opens the website: only a phone app is worth saying. */}
                  <td className={r.ref ? 'nowrap' : undefined}>{r.ref && r.platform === 'web' ? r.ref : `${r.ref ?? t`No link code`} · ${PLATFORM_NAMES[r.platform] ? _(PLATFORM_NAMES[r.platform]) : r.platform}`}</td>
                  <td className="num">{r.joined}</td>
                  <td className="num">{r.with_plan}</td>
                  <td className="num">{r.paying}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </>
      )}
      <p className="hint"><Trans>Admins and test members aren't counted.</Trans></p>
    </section>
  )
}

const PLATFORM_NAMES: Record<string, MessageDescriptor> = {
  web: msg`website`,
  ios: msg`iPhone app`,
  android: msg`Android app`,
}

const SHOWN = 10

export function AdminFeedbackCard() {
  const [items, setItems] = useState<AdminFeedback[] | null>(null)
  const [all, setAll] = useState(false)
  const [failed, setFailed] = useState(false)
  useEffect(() => {
    let live = true
    getAdminFeedback().then((f) => live && setItems(f)).catch(() => live && setFailed(true))
    return () => { live = false }
  }, [])
  if (failed) return null
  if (!items) return <div className="card skeleton" style={{ height: 120 }} />
  const recent = items.filter((f) => f.rating != null && Date.now() - new Date(f.created_at).getTime() < 90 * 86_400_000)
  const avg = recent.length ? recent.reduce((a, f) => a + (f.rating ?? 0), 0) / recent.length : null
  const shown = all ? items : items.slice(0, SHOWN)
  return (
    <section className="card admin-card" data-testid="admin-feedback">
      <div className="admin-head">
        <h3><Trans>Feedback</Trans></h3>
        {avg != null && (
          <span className="muted num">
            {t`${avg.toLocaleString(intlLocale(), { maximumFractionDigits: 1 })} ★ over the last 90 days (${recent.length})`}
          </span>
        )}
      </div>
      {items.length === 0 ? (
        <p className="hint"><Trans>No feedback yet.</Trans></p>
      ) : (
        <div className="admin-list">
          {shown.map((f) => (
            <div className="admin-row admin-feedback-row" key={f.id}>
              <div className="grow">
                {f.rating != null && <div className="admin-feedback-stars" aria-label={t`${f.rating} out of 5`}>{'★'.repeat(f.rating)}<span className="dim">{'★'.repeat(5 - f.rating)}</span></div>}
                {f.feature_title && <div className="admin-feedback-about">{f.feature_title}</div>}
                {f.text && <p className="admin-feedback-text">{f.text}</p>}
                <small className="muted">
                  {f.display_name || f.email || t`Deleted account`}
                  {' · '}{new Date(f.created_at).toLocaleDateString(intlLocale(), { day: 'numeric', month: 'short', year: 'numeric' })}
                  {f.where === 'settings' ? ` · ${t`from Settings`}` : ''}
                  {f.locale ? ` · ${f.locale}` : ''}
                </small>
              </div>
            </div>
          ))}
        </div>
      )}
      {!all && items.length > SHOWN && (
        <button className="link-btn" onClick={() => setAll(true)}>{t`Show all ${items.length}`}</button>
      )}
    </section>
  )
}
