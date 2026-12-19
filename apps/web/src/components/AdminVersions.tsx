import { useEffect, useState } from 'react'
import type { MessageDescriptor } from '@lingui/core'
import { msg, plural, t } from '@lingui/core/macro'
import { Trans } from '@lingui/react/macro'
import { useLingui } from '@lingui/react'
import { getAdminVersions } from '../api'
import type { AdminVersions, AppState } from '../api'
import { intlLocale } from '../i18n'
import { compareVersions } from '../lib/appUpdate'
import { Icon } from './ui/Icon'

/** Admin > Versions: what runs where (services/api/app/versions.py). The server's release
 *  and the newest one, the phone builds and the stores, and the apps people really run,
 *  each with what happens to it. */

const STATE: Record<AppState, [string, MessageDescriptor]> = {
  current: ['ok', msg`On the live version`],
  updating: ['', msg`Updates when opened`],
  store: ['warn', msg`Waiting for the store`],
  blocked: ['error', msg`Can't open until updated`],
  unknown: ['', msg`Not known`],
}

/** A release not live this long after it came out didn't deploy (they go live in minutes). */
const DEPLOY_MINUTES = 20

/** Store names stay as they are in every language; the website is translated. */
function appName(platform: string): string {
  return platform === 'ios' ? 'iPhone' : platform === 'android' ? 'Android' : platform === 'web' ? t`Website` : platform
}

/** One fetch per screen, shared by the overview row and the screen. */
export function useAdminVersions(): AdminVersions | null | 'failed' {
  const [v, setV] = useState<AdminVersions | null | 'failed'>(null)
  useEffect(() => {
    let live = true
    getAdminVersions().then((r) => live && setV(r)).catch(() => live && setV('failed'))
    return () => { live = false }
  }, [])
  return v
}

/** What the overview row says: the live version, or the one thing that needs a look. */
export function versionsSummary(v: AdminVersions): [string, string] {
  if (releaseWaiting(v)) return [releaseStuck(v) ? 'error' : '', t`${v.latest_release ?? ""} not live yet`]
  if (v.apps.some((a) => a.state === 'blocked' || a.state === 'store')) return ['warn', t`Apps wait for the store`]
  return ['ok', v.server]
}

function releaseWaiting(v: AdminVersions): boolean {
  return !!v.latest_release && compareVersions(v.latest_release, v.server) > 0
}

function minutesSince(iso: string | null): number | null {
  return iso ? Math.max(0, Math.round((Date.now() - new Date(iso).getTime()) / 60_000)) : null
}

function releaseStuck(v: AdminVersions): boolean {
  const m = minutesSince(v.latest_release_at)
  return m != null && m >= DEPLOY_MINUTES
}

function releasedAgo(iso: string | null): string {
  const m = minutesSince(iso)
  if (m == null) return ''
  if (m < 60) return plural(m, { one: 'Released # minute ago', other: 'Released # minutes ago' })
  const h = Math.round(m / 60)
  if (h < 48) return plural(h, { one: 'Released # hour ago', other: 'Released # hours ago' })
  return plural(Math.round(h / 24), { one: 'Released # day ago', other: 'Released # days ago' })
}

/** One line: is anyone stuck? */
function appsSummary(v: AdminVersions): string {
  const count = (state: AppState) => v.apps.filter((a) => a.state === state).reduce((n, a) => n + a.people, 0)
  const blocked = count('blocked')
  const store = count('store')
  if (blocked) return plural(blocked, { one: "# person can't open the app until they update it from the store.", other: "# people can't open the app until they update it from the store." })
  if (store) return plural(store, { one: '# person waits for the store update to get the live version.', other: '# people wait for the store update to get the live version.' })
  return t`Nobody is stuck on an old version.`
}

function seenAgo(iso: string): string {
  const days = Math.floor((Date.now() - new Date(iso).getTime()) / 86_400_000)
  if (days <= 0) return t`last seen today`
  if (days === 1) return t`last seen yesterday`
  const day = new Date(iso).toLocaleDateString(intlLocale(), { day: 'numeric', month: 'short' })
  return t`last seen ${day}`
}

export function AdminVersionsCard({ versions }: { versions: AdminVersions | null | 'failed' }) {
  const { _ } = useLingui()
  if (versions === 'failed') return <p className="hint"><Trans>Couldn't load the versions.</Trans></p>
  if (!versions) return <div className="card skeleton" style={{ height: 160 }} />
  const v = versions
  const waiting = releaseWaiting(v)
  const stuck = waiting && releaseStuck(v)
  const phoneNewer = v.phone_build && v.app_store && compareVersions(v.phone_build, v.app_store) > 0
  return (
    <>
      <section className="card admin-card" data-testid="admin-versions-server">
        <div className="admin-head"><h3><Trans>Server and website</Trans></h3></div>
        <dl className="admin-kv">
          <div><dt><Trans>Live now</Trans></dt><dd className="num">{v.server}</dd></div>
          {v.latest_release && (
            <div>
              <dt><Trans>Newest release</Trans></dt>
              <dd className="num">
                {waiting
                  ? <span className={`badge ${stuck ? 'error' : ''}`}>{t`${v.latest_release}, not live yet`}</span>
                  : <span className="badge ok">{t`${v.latest_release}, live`}</span>}
              </dd>
            </div>
          )}
        </dl>
        {waiting && (
          <p className="hint">
            {releasedAgo(v.latest_release_at)}{'. '}
            {stuck
              ? <Trans>It should have gone live by now: the deploy failed. Coolify's deploy log says why.</Trans>
              : <Trans>It goes live by itself within a few minutes.</Trans>}
          </p>
        )}
        {!v.looked_up && <p className="hint"><Trans>This server doesn't look up releases or the stores.</Trans></p>}
      </section>

      {(v.looked_up || v.apps.some((a) => a.platform !== 'web')) && (
        <section className="card admin-card" data-testid="admin-versions-phones">
          <div className="admin-head"><h3><Trans>Phone apps</Trans></h3></div>
          <dl className="admin-kv">
            {v.looked_up && (
              <div>
                <dt><Trans>On the App Store</Trans></dt>
                <dd className="num">{v.app_store ?? t`Not on sale yet`}</dd>
              </div>
            )}
            {v.looked_up && (
              <div><dt><Trans>On Google Play</Trans></dt><dd className="muted admin-plain"><Trans>Can't check from here</Trans></dd></div>
            )}
            {v.phone_build && (
              <div><dt><Trans>Ready in TestFlight and Play testing</Trans></dt><dd className="num">{v.phone_build}</dd></div>
            )}
            {v.live_update && (
              <div><dt><Trans>Live update, no store needed</Trans></dt><dd className="num">{v.live_update}</dd></div>
            )}
            {v.oldest_app && (
              <div><dt><Trans>Oldest app that still opens</Trans></dt><dd className="num">{v.oldest_app}</dd></div>
            )}
          </dl>
          <p className="hint">
            {phoneNewer
              ? <Trans>To get {v.phone_build} into the stores, send it to Apple for review and publish it on Google Play.</Trans>
              : <Trans>Each phone build goes to TestFlight and Play testing by itself. Releases that only change screens reach phones without the store.</Trans>}
          </p>
          <a className="setting" href="https://appstoreconnect.apple.com" target="_blank" rel="noreferrer">
            <span className="grow"><Trans>Open App Store Connect</Trans></span><Icon name="chevron" size={16} />
          </a>
          <a className="setting" href="https://play.google.com/console" target="_blank" rel="noreferrer">
            <span className="grow"><Trans>Open Play Console</Trans></span><Icon name="chevron" size={16} />
          </a>
        </section>
      )}

      <section className="card admin-card" data-testid="admin-versions-apps">
        <div className="admin-head"><h3><Trans>What people use</Trans></h3></div>
        <p className="hint">{t`Apps used in the last ${v.active_days} days, compared with ${v.server}, live now.`}</p>
        {v.apps.length > 0 && <p className="admin-versions-summary" data-testid="admin-versions-summary"><strong>{appsSummary(v)}</strong></p>}
        {v.apps.length === 0 ? (
          <p className="hint"><Trans>No app has said its version yet.</Trans></p>
        ) : (
          <div className="admin-list">
            {v.apps.map((a) => {
              const [tone, label] = STATE[a.state]
              const name = appName(a.platform)
              const people = plural(a.people, { one: '# person', other: '# people' })
              return (
                <div className="admin-row" key={`${a.platform}|${a.app_version ?? ''}|${a.bundle_version}`}>
                  <div className="grow">
                    <div className="num">{`${name} ${a.bundle_version}`}</div>
                    <small className="muted">
                      {a.app_version ? `${t`store app ${a.app_version}`} · ` : ''}
                      {people} · {seenAgo(a.last_seen)}
                    </small>
                  </div>
                  <span className={`badge ${tone}`}>{_(label)}</span>
                </div>
              )
            })}
          </div>
        )}
        {v.apps.some((a) => a.state === 'store') && (
          <p className="hint">{v.phone_build
            ? t`Waiting for the store: these apps keep working as they are. They get the live version once ${v.phone_build} is in the stores.`
            : t`Waiting for the store: these apps keep working as they are. They get the live version once the next phone build is in the stores.`}</p>
        )}
        {v.apps.some((a) => a.state === 'blocked') && (
          <p className="hint"><Trans>Can't open until updated: these apps only show a button to update from the store.</Trans></p>
        )}
      </section>
    </>
  )
}
