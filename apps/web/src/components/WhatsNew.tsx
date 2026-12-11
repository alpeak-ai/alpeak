import { useCallback, useEffect, useState } from 'react'
import { t } from '@lingui/core/macro'
import { getNews, markNewsSeen } from '../api'
import { tabFromPath, useStore } from '../store'
import type { NewsItem } from '../types'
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
