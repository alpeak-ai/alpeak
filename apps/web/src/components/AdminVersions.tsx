import { useEffect, useState } from 'react'
import { plural, t } from '@lingui/core/macro'
import { Trans } from '@lingui/react/macro'
import { getAdminVersions } from '../api'
import type { AdminStore, AdminVersions } from '../api'
import { compareVersions } from '../lib/appUpdate'

/** Admin > Versions: which release each platform is on (services/api/app/versions.py),
 *  where each store's review stands, and the one thing to do to move it forward. */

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

export type Platform = {
  key: string
  name: string
  /** The version people get, and the one on its way, under the name. */
  detail?: string
  tone: '' | 'ok' | 'warn' | 'error'
  state: string
  /** What comes later, with nothing to do now. */
  note?: string
  /** What to do about it, when anything. */
  todo?: { text: string; href?: string; link?: string }
}

/** What a store says of the version on its way, as the row's badge. */
const STORE_STATE = () => ({
  draft: t`Not sent yet`, waiting: t`Waiting for review`, review: t`In review`, queued: t`Next to be reviewed`,
  approved: t`Ready to publish`, publishing: t`Going live`, rejected: t`Refused`,
})

/** Why a store can't be read, in a few words, and the step that fixes it. Google's own message
 *  is a paragraph for developers, with the address of the page to open in the middle. */
function whyUnread(store: string, console_: string, why: string, link: { href: string; link: string }): Pick<Platform, 'note' | 'todo'> {
  const page = why.match(/https:\/\/console\.(?:developers|cloud)\.google\.com\/\S+/)?.[0]
  if (page && /disabled/i.test(why)) return { todo: { text: `${store} access is turned off for this server.`, href: page, link: 'Turn it on' } }
  if (/permission/i.test(why)) return { todo: { text: `This server's account has no access in ${console_}.`, ...link } }
  const first = why.replace(/https?:\/\/\S+/g, '').split(/(?<=[.!?])\s/)[0].trim()
  return { note: first && `${store}'s answer: ${first}` }
}

/** One store's row: what people can get there, where the next version stands, and the step
 *  that is ours. While the store has it, there is nothing to do. */
function storeRow(platform: 'ios' | 'android', s: AdminStore | null, build: string, unread = ''): Platform {
  const [key, name, store, console_, href, open] = platform === 'ios'
    ? [platform, 'App Store', 'Apple', 'App Store Connect', 'https://appstoreconnect.apple.com', t`Open App Store Connect`]
    : [platform, 'Google Play', 'Google', 'Play Console', 'https://play.google.com/console', t`Open Play Console`]
  const link = { href, link: open }
  if (!s) {
    return { key, name, tone: '', state: t`Can't be read`, detail: build && t`Newest build: ${build}`,
      ...whyUnread(store, console_, unread, link) }
  }
  const out = s.live ? t`People get ${s.live}` : t`Nobody can get it yet`
  if (!s.sees_review) {
    return { key, name, tone: '', state: s.live ? t`Live` : t`Not out yet`, detail: out,
      note: t`This server can't see ${store}'s review yet.` }
  }
  const next = s.next
  const newer = !!build && compareVersions(build, next?.version ?? s.live ?? '0') > 0
  // Apple builds the app itself, and a build that fails there says nothing here. (Google's
  // is ours, and waits while a review runs.)
  const version = next?.version ?? ''
  if (platform === 'ios' && build && s.tests.length && s.tests.every((x) => compareVersions(build, x.version) > 0)
    && next?.state !== 'rejected' && next?.state !== 'approved') {
    return { key, name, tone: 'warn', state: next ? STORE_STATE()[next.state] : s.live ? t`Live` : t`Not out yet`,
      detail: next ? `${out} · ${t`Next: ${version}`}` : out,
      // Admin texts are English only; the older ones here are still translated.
      todo: { text: `${build} hasn't reached Apple. If its build failed, the reason is under Xcode Cloud.`, ...link } }
  }
  if (!next && !newer) return { key, name, tone: 'ok', state: s.live ? t`Up to date` : t`Not out yet`, detail: out }
  // A build nobody sent, or a draft of an older one: the newest build is the one to send.
  if (!next || next.state === 'draft') {
    const version = newer ? build : next?.version ?? ''
    return { key, name, tone: 'warn', state: STORE_STATE().draft, detail: out, todo: { text: t`Send ${version} for review.`, ...link } }
  }
  const row: Platform = { key, name, tone: '', state: STORE_STATE()[next.state], detail: `${out} · ${t`Next: ${version}`}` }
  if (next.state === 'rejected') return { ...row, tone: 'error', todo: { text: t`${store} refused ${version}. The reason is in ${console_}.`, ...link } }
  if (next.state === 'approved') return { ...row, tone: 'warn', todo: { text: t`Publish ${version}.`, ...link } }
  return newer ? { ...row, note: t`${build} is built too. Send it once this one is out.` } : row
}

/** The rows: the server and website, then each store. */
export function platforms(v: AdminVersions): Platform[] {
  const rows: Platform[] = []
  const latest = v.latest_release ?? ''
  const waiting = !!latest && compareVersions(latest, v.server) > 0
  const minutes = minutesSince(v.latest_release_at)
  const web: Platform = { key: 'web', name: t`Website`, detail: t`Live: ${v.server}`, tone: 'ok', state: t`Up to date` }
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

  if (v.looked_up) {
    rows.push(storeRow('ios', v.ios, v.phone_build ?? '', v.unread?.ios), storeRow('android', v.android, v.phone_build ?? '', v.unread?.android))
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

/** `more`: rows of the hosted service's own. */
export function AdminVersionsCard({ versions, more = [] }: { versions: AdminVersions | null | 'failed'; more?: Platform[] }) {
  if (versions === 'failed') return <p className="hint"><Trans>Couldn't load the versions.</Trans></p>
  if (!versions) return <div className="card skeleton" style={{ height: 160 }} />
  // What is ours to do first.
  const rows = [...platforms(versions), ...more].sort((a, b) => Number(!!b.todo) - Number(!!a.todo))
  const todos = rows.filter((r) => r.todo).length
  return (
    <section className="card admin-card" data-testid="admin-versions">
      <p className="admin-versions-head" data-testid="admin-versions-head"><strong>{todos
        ? plural(todos, { one: '# thing to do', other: '# things to do' })
        : t`Nothing to send or publish`}</strong></p>
      <div className="admin-list">
        {rows.map((r) => (
          <div className="admin-row admin-version" key={r.key} data-testid={`admin-version-${r.key}`}>
            <div className="grow">
              <div>{r.name}</div>
              {r.detail && <small className="muted num">{r.detail}</small>}
            </div>
            <span className={`badge num ${r.tone}`}>{r.state}</span>
            {r.note && <p className="admin-version-todo muted">{r.note}</p>}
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
