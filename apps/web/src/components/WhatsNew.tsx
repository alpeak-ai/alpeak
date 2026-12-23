import { useCallback, useEffect, useState } from 'react'
import { t } from '@lingui/core/macro'
import { Trans } from '@lingui/react/macro'
import { getNews, markNewsSeen } from '../api'
import { tabFromPath, useStore } from '../store'
import type { NewsItem, WhatsNewItem } from '../types'
import { FeedbackSheet } from './Feedback'
import { Sheet } from './ui/Sheet'

/** A new feature, announced by an admin to the members already here (server:
 *  app/news.py). Shown once, on Today, the next time they open the app: closed or tried,
 *  it never comes back. A tapped notification about it (path /news/<id>) does what the
 *  button does. */

/** Does what "try it" says: open its tab, or send their ask to the coach straight away
 *  (the chat opens on it, so they learn they can ask the coach for this). */
export function useTryNews(): (item: NewsItem) => void {
  const { setTab, setCoachDraft } = useStore()
  return useCallback((item: NewsItem) => {
    if (item.starter) setCoachDraft(item.starter)
    setTab(tabFromPath(item.route))
  }, [setTab, setCoachDraft])
}

/** A tapped notification: the announcement if it's still waiting, else just Today. */
export async function openNewsFromPush(id: string, tryIt: (item: NewsItem) => void, fallback: () => void): Promise<void> {
  const item = await getNews().catch(() => null)
  if (item?.id !== id) { fallback(); return }
  void markNewsSeen().catch(() => {})
  tryIt(item)
}

let checked = false

export function WhatsNew() {
  const { tourOpen, offline } = useStore()
  const tryIt = useTryNews()
  const [item, setItem] = useState<NewsItem | null>(null)
  useEffect(() => {
    if (checked || tourOpen || offline) return
    checked = true
    let live = true
    getNews().then((n) => live && setItem(n)).catch(() => {})
    return () => { live = false }
  }, [tourOpen, offline])
  if (!item) return null
  const close = () => {
    setItem(null)
    void markNewsSeen().catch(() => {})
  }
  return (
    <Sheet title={t`New in Alpeak`} onClose={close}
      footer={<button className="btn primary block" data-testid="news-try" onClick={() => { close(); tryIt(item) }}>{item.action}</button>}>
      <div className="news-sheet" data-testid="whats-new">
        <h3>{item.title}</h3>
        <p>{item.body}</p>
      </div>
    </Sheet>
  )
}

/** Settings > What's new: the new features they have, to try and to say what they think
 *  of each (`canTell`: someone reads it). Testers see the ones they test first. */
export function WhatsNewSheet({ items, canTell, onClose }: { items: WhatsNewItem[]; canTell: boolean; onClose: () => void }) {
  const tryIt = useTryNews()
  const [about, setAbout] = useState<WhatsNewItem | null>(null)
  if (about) return <FeedbackSheet where="settings" about={{ id: about.feature, title: about.title }} onClose={() => setAbout(null)} />
  return (
    <Sheet title={t`What's new`} onClose={onClose}>
      <div className="whats-new-list" data-testid="whats-new-list">
        {items.map((i) => (
          <section key={i.id} className="news-sheet">
            <h3>{i.title} {i.testing && <span className="tag"><Trans>Early access</Trans></span>}</h3>
            <p>{i.body}</p>
            <div className="whats-new-actions">
              {/* "Got it" cards open Today: nothing to try from here. */}
              {(i.starter || i.route !== '/today') && <button className="btn secondary" onClick={() => { onClose(); tryIt(i) }}>{i.action}</button>}
              {canTell && <button className="link-btn" onClick={() => setAbout(i)}><Trans>Tell us what you think</Trans></button>}
            </div>
          </section>
        ))}
      </div>
    </Sheet>
  )
}
