import { useEffect, useState } from 'react'
import { plural, t } from '@lingui/core/macro'
import { Trans } from '@lingui/react/macro'
import { getAdminVersions } from '../api'
import type { AdminVersions } from '../api'
import { compareVersions } from '../lib/appUpdate'

/** Admin > Versions: which release each platform is on (services/api/app/versions.py),
 *  one row per platform, and the one thing to do when a platform is behind. */

/** A release not live this long after it came out didn't deploy (they go live in minutes). */
const DEPLOY_MINUTES = 20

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

function minutesSince(iso: string | null): number | null {
  return iso ? Math.max(0, Math.round((Date.now() - new Date(iso).getTime()) / 60_000)) : null
}

type Platform = {
  key: string
  name: string
  /** Where the store app stands, under the name. */
  detail?: string
  tone: '' | 'ok' | 'warn' | 'error'
  state: string
  /** What to do about it, when anything. */
  todo?: { text: string; href?: string; link?: string }
}

const APP_STORE_CONNECT = 'https://appstoreconnect.apple.com'
const PLAY_CONSOLE = 'https://play.google.com/console'

/** The rows: the server and website, then each phone app the stores or people tell us of.
 *  Every row reads the same way: the platform and its versions on the left, its state on
 *  the right, and what to do under it when anything. */
export function platforms(v: AdminVersions): Platform[] {
  const rows: Platform[] = []
  const latest = v.latest_release ?? ''
  const waiting = !!latest && compareVersions(latest, v.server) > 0
  const minutes = minutesSince(v.latest_release_at)
  const web: Platform = { key: 'web', name: t`Server and website`, detail: t`Live: ${v.server}`, tone: 'ok', state: t`Up to date` }
  if (waiting && minutes != null && minutes >= DEPLOY_MINUTES) {
    web.tone = 'error'
    web.state = t`Deploy failed`
    web.detail = t`Live: ${v.server} · ${latest} didn't go live`
    web.todo = { text: t`Coolify's deploy log says why.` }
  } else if (waiting) {
    web.tone = ''
    web.state = t`Updating`
    web.detail = t`Live: ${v.server} · ${latest} in a few minutes`
  }
  rows.push(web)

  // A phone runs the newest screens on the store app it has (a live update), unless its store
  // app is older than the newest phone build: then it needs that build from the store.
  const screens = v.live_update ?? v.server
  const build = v.phone_build ?? ''
  for (const [platform, name] of [['ios', 'iPhone'], ['android', 'Android']] as const) {
    if (!v.looked_up && !v.apps.some((a) => a.platform === platform)) continue
    const storeTodo = platform === 'ios'
      ? { text: t`Send ${build} to Apple for review.`, href: APP_STORE_CONNECT, link: t`Open App Store Connect` }
      : { text: t`Publish ${build} on Google Play.`, href: PLAY_CONSOLE, link: t`Open Play Console` }
    const stuckApps = v.apps.filter((a) => a.platform === platform && (a.state === 'store' || a.state === 'blocked'))
    const stuck = stuckApps.reduce((n, a) => n + a.people, 0)
    const oldest = stuckApps.map((a) => a.app_version ?? '').sort(compareVersions)[0] ?? ''
    // Google Play tells its version only to a server with its key: without, only the newest build is known.
    const inStore = platform === 'ios' ? v.app_store : v.play
    const behind = v.looked_up && !!build && (inStore ? compareVersions(build, inStore) > 0 : platform === 'ios')
    const store = !v.looked_up ? null
      : platform === 'ios' ? (v.app_store ? t`App Store: ${v.app_store}` : t`Not on the App Store`)
      : v.play ? t`Google Play: ${v.play}`
      : build ? t`Newest build: ${build}` : null
    const second = behind ? t`Newest build: ${build}`
      : stuck ? plural(stuck, { one: `# person still on app ${oldest}`, other: `# people still on app ${oldest}` })
      : t`People get ${screens}`
    const row: Platform = { key: platform, name, detail: [store, second].filter(Boolean).join(' · '), tone: 'ok', state: t`Up to date` }
    if (behind || stuck) {
      row.tone = v.apps.some((a) => a.platform === platform && a.state === 'blocked') ? 'error' : 'warn'
      row.state = t`Store update needed`
      row.todo = storeTodo
    }
    rows.push(row)
  }
  return rows
}

/** The worst tone first: what the overview row and the headline lead with. */
const RANK = { error: 0, warn: 1, '': 2, ok: 3 } as const

/** What the overview row says: the one platform that needs a look, how many things to do,
 *  or the live version. */
export function versionsSummary(v: AdminVersions): [string, string] {
  const rows = [...platforms(v)].sort((a, b) => RANK[a.tone] - RANK[b.tone])
  const todos = rows.filter((r) => r.todo).length
  if (todos > 1) return [rows[0].tone, plural(todos, { one: '# thing to do', other: '# things to do' })]
  return rows[0].tone === 'ok' ? ['ok', v.server] : [rows[0].tone, `${rows[0].name}: ${rows[0].state}`]
}

export function AdminVersionsCard({ versions }: { versions: AdminVersions | null | 'failed' }) {
  if (versions === 'failed') return <p className="hint"><Trans>Couldn't load the versions.</Trans></p>
  if (!versions) return <div className="card skeleton" style={{ height: 160 }} />
  const rows = platforms(versions)
  const todos = rows.filter((r) => r.todo).length
  return (
    <section className="card admin-card" data-testid="admin-versions">
      <p className="admin-versions-head" data-testid="admin-versions-head"><strong>{todos
        ? plural(todos, { one: '# thing to do', other: '# things to do' })
        : t`Everything is up to date`}</strong></p>
      <div className="admin-list">
        {rows.map((r) => (
          <div className="admin-row admin-version" key={r.key} data-testid={`admin-version-${r.key}`}>
            <div className="grow">
              <div>{r.name}</div>
              {r.detail && <small className="muted num">{r.detail}</small>}
            </div>
            <span className={`badge num ${r.tone}`}>{r.state}</span>
            {r.todo && (
              <p className="admin-version-todo">
                {r.todo.text}
                {r.todo.href && <>{' '}<a className="link-btn" href={r.todo.href} target="_blank" rel="noreferrer">{r.todo.link}</a></>}
              </p>
            )}
          </div>
        ))}
      </div>
      {!versions.looked_up && <p className="hint"><Trans>This server doesn't look up releases or the stores.</Trans></p>}
    </section>
  )
}
