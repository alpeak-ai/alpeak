import { plural, t } from '@lingui/core/macro'
import { Trans } from '@lingui/react/macro'
import { useEffect, useState } from 'react'
import { getAccountSettings, getAdminNews, sendNews, withdrawNews } from '../api'
import { intlLocale } from '../i18n'
import { errMsg } from '../lib/sessionOps'
import { useStore } from '../store'
import type { AdminNews } from '../types'

/** Admin > New features (server: app/news.py): each new feature the app can announce to
 *  the members already here. Nothing goes out until an admin sends it: in the app (a card
 *  the next time they open it), or also as a phone notification, within each member's
 *  notification settings. Sent once; it can be taken back. */
export function AdminNewsScreen() {
  const { toast, offline } = useStore()
  const [list, setList] = useState<AdminNews[] | null>(null)
  const [failed, setFailed] = useState<string | null>(null)
  const [busy, setBusy] = useState<string | null>(null)
  const [phones, setPhones] = useState(false)
  useEffect(() => {
    let live = true
    getAdminNews().then((n) => live && setList(n)).catch((e) => live && setFailed(errMsg(e)))
    getAccountSettings().then((s) => live && setPhones(!!s.sends_push)).catch(() => {})
    return () => { live = false }
  }, [])
  if (failed) return <p className="hint"><Trans>Couldn't load the announcements: {failed}</Trans></p>
  if (!list) return <div className="card skeleton" style={{ height: 160 }} />
  if (list.length === 0) return <p className="hint"><Trans>Nothing to announce yet.</Trans></p>

  async function act(n: AdminNews, run: () => Promise<AdminNews>, done: (row: AdminNews) => string) {
    setBusy(n.id)
    try {
      const row = await run()
      setList((l) => l?.map((x) => (x.id === row.id ? row : x)) ?? null)
      toast(done(row))
    } catch (e) {
      toast(errMsg(e), 'error')
    } finally {
      setBusy(null)
    }
  }
  const sentTo = (row: AdminNews) => plural(row.reaches, { one: 'Sent to # member', other: 'Sent to # members' })

  return (
    <>
      {list.map((n) => {
        const day = n.sent_at ? new Date(n.sent_at).toLocaleDateString(intlLocale(), { day: 'numeric', month: 'short' }) : ''
        const seen = n.seen
        const reaches = n.reaches
        return (
          <section className="card admin-card" key={n.id} data-testid={`admin-news-${n.id}`}>
            <div className="admin-head">
              <h3>{n.title}</h3>
              {n.withdrawn && <span className="tag"><Trans>Taken back</Trans></span>}
            </div>
            <p className="admin-news-body">{n.body}</p>
            {n.note && <p className="hint">{n.note}</p>}
            {!n.sent_at ? (
              <>
                <p className="admin-member-meta muted">
                  {plural(reaches, { one: 'Reaches # member who joined before today', other: 'Reaches # members who joined before today' })}
                </p>
                <div className="row-end admin-news-actions">
                  <button className="btn secondary" disabled={!!busy || offline} data-testid="news-send-app"
                    onClick={() => void act(n, () => sendNews(n.id, false), sentTo)}>{t`In the app`}</button>
                  {phones && (
                    <button className="btn primary" disabled={!!busy || offline} data-testid="news-send-push"
                      onClick={() => void act(n, () => sendNews(n.id, true), sentTo)}>{t`App and notification`}</button>
                  )}
                </div>
              </>
            ) : (
              <>
                <p className="admin-member-meta muted">
                  {n.push ? <Trans>Sent {day}, in the app and as a notification</Trans> : <Trans>Sent {day}, in the app</Trans>}
                  {' · '}
                  <Trans>Seen by {seen} of {reaches}</Trans>
                </p>
                {!n.withdrawn && (
                  <div className="row-end admin-news-actions">
                    <button className="btn secondary" disabled={!!busy || offline} data-testid="news-withdraw"
                      onClick={() => void act(n, () => withdrawNews(n.id), () => t`No longer shown`)}>{t`Stop showing it`}</button>
                  </div>
                )}
              </>
            )}
          </section>
        )
      })}
      <p className="hint"><Trans>Each member sees it once, the next time they open the app. A notification follows their settings: at most 2 a week, never at night, and none if they opened the app since.</Trans></p>
    </>
  )
}
