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
  return of ? `${did} / ${of} (${Math.round((100 * did) / of)}%)` : '–'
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
  const rows: [string, string][] = [
    [t`Joined (7 / 30 days)`, `${use.joined_7d} / ${use.joined_30d}`],
    [t`Have a plan`, share(use.with_plan, use.members)],
    [t`Used the app (7 / 30 days)`, `${use.active_7d} / ${use.active_30d}`],
    [t`Workouts done (7 / 30 days)`, `${use.workouts_7d} / ${use.workouts_30d}`],
    [t`A workout in their first week`, share(use.first_week_workout.did, use.first_week_workout.of)],
    [t`Still training after 4 weeks`, share(use.training_after_4_weeks.did, use.training_after_4_weeks.of)],
  ]
  return (
    <section className="card admin-card" data-testid="admin-use">
      <div className="admin-head"><h3><Trans>How it's used</Trans></h3></div>
      <dl className="admin-kv">
        {rows.map(([k, v]) => <div key={k}><dt>{k}</dt><dd className="num">{v}</dd></div>)}
      </dl>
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
      {(use.came_from?.length ?? 0) > 0 && (
        <>
          <h4><Trans>Where members come from</Trans></h4>
          <table className="admin-use-table" data-testid="admin-came-from">
            <thead><tr><th /><th className="num"><Trans>Joined</Trans></th><th className="num"><Trans>Have a plan</Trans></th><th className="num"><Trans>Paying</Trans></th></tr></thead>
            <tbody>
              {use.came_from!.map((r) => (
                <tr key={`${r.ref ?? ''}|${r.platform}`}>
                  <td>{r.ref ?? t`No link code`} · {PLATFORM_NAMES[r.platform] ? _(PLATFORM_NAMES[r.platform]) : r.platform}</td>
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
