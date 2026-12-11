import { plural, t } from '@lingui/core/macro'
import { Trans } from '@lingui/react/macro'
import { useEffect, useState } from 'react'
import {
  getAccountSettings, getAdminNews, getFeatures, sendNews, setFeatureForEveryone, setMemberFeature, withdrawNews,
} from '../api'
import { intlLocale } from '../i18n'
import { errMsg } from '../lib/sessionOps'
import { useStore } from '../store'
import type { AdminFeature, AdminMember, AdminNews, FeatureMode } from '../types'

/** Admin > Features: one place to try a feature, release it and tell members about it.
 *
 *  Each feature (services/api/app/features.py) is at one of three steps, from what
 *  everyone gets: Off, Testing (admins, plus the testers added here) or Released. A
 *  feature's announcement (services/api/app/news.py) is sent when it is released, or later
 *  from its card. A tester is a member's own setting: on while testing, or off for one
 *  member once released. Announcements with no switch (already live for everyone) show as
 *  released cards with only their announcement. */

export function modeLabel(mode: FeatureMode): string {
  return mode === 'on' ? t`Released` : mode === 'admins' ? t`Testing` : t({ message: 'Off', context: 'feature switch' })
}

type Item = { feature: AdminFeature | null; news: AdminNews | null }

export function AdminFeaturesScreen({ members, onMember }: { members: AdminMember[]; onMember: (id: string) => void }) {
  const [features, setFeatures] = useState<AdminFeature[] | null>(null)
  const [news, setNews] = useState<AdminNews[]>([])
  const [failed, setFailed] = useState<string | null>(null)
  const [phones, setPhones] = useState(false)
  useEffect(() => {
    let live = true
    getFeatures().then((f) => live && setFeatures(f)).catch((e) => live && setFailed(errMsg(e)))
    getAdminNews().then((n) => live && setNews(n)).catch(() => {})
    getAccountSettings().then((s) => live && setPhones(!!s.sends_push)).catch(() => {})
    return () => { live = false }
  }, [])
  if (failed) return <p className="hint"><Trans>Couldn't load the features: {failed}</Trans></p>
  if (!features) return <div className="card skeleton" style={{ height: 160 }} />

  const items: Item[] = [
    ...features.map((f) => ({ feature: f, news: news.find((n) => n.feature === f.id) ?? null })),
    ...news.filter((n) => !n.feature || !features.some((f) => f.id === n.feature)).map((n) => ({ feature: null, news: n })),
  ]
  // Testing first (what needs a decision), then released, then off.
  const rank = (i: Item) => (i.feature ? { admins: 0, on: 1, off: 2 }[i.feature.everyone_gets] : 1)
  items.sort((a, b) => rank(a) - rank(b))

  return (
    <>
      {items.map((i) => (
        <FeatureCard key={i.feature?.id ?? `news-${i.news?.id}`} item={i} members={members} phones={phones} onMember={onMember}
          onFeature={(row) => setFeatures((l) => l?.map((x) => (x.id === row.id ? row : x)) ?? null)}
          onNews={(row) => setNews((l) => l.map((x) => (x.id === row.id ? row : x)))} />
      ))}
      <p className="hint"><Trans>The card shows once, the next time a member opens the app. A notification follows their settings: at most 2 a week, never at night, and none if they opened the app since.</Trans></p>
    </>
  )
}

function FeatureCard({ item, members, phones, onMember, onFeature, onNews }: {
  item: Item; members: AdminMember[]; phones: boolean; onMember: (id: string) => void
  onFeature: (row: AdminFeature) => void; onNews: (row: AdminNews) => void
}) {
  const { toast, offline } = useStore()
  const [busy, setBusy] = useState(false)
  const [releasing, setReleasing] = useState(false)
  const { feature: f, news: n } = item
  const step: FeatureMode = f ? f.everyone_gets : 'on'
  const name = f?.name ?? n?.title ?? ''

  async function run(work: () => Promise<string>) {
    setBusy(true)
    try {
      toast(await work())
    } catch (e) {
      toast(errMsg(e), 'error')
    } finally {
      setBusy(false)
    }
  }
  const setStep = (mode: FeatureMode, done: string) => run(async () => {
    if (f) onFeature(await setFeatureForEveryone(f.id, mode))
    return done
  })
  const announce = async (push: boolean) => {
    if (!n) return ''
    const row = await sendNews(n.id, push)
    onNews(row)
    return plural(row.reaches, { one: 'Announced to # member', other: 'Announced to # members' })
  }
  const release = (how: 'quiet' | 'app' | 'push') => run(async () => {
    if (f) onFeature(await setFeatureForEveryone(f.id, 'on'))
    setReleasing(false)
    return how === 'quiet' ? t`${name} is released` : await announce(how === 'push')
  })

  // Members with their own setting that differs from the step: testers while testing or
  // off, people left out once released.
  const names = new Map(members.map((m) => [m.user_id, m.display_name || m.email || t`Member`]))
  const testerOn = step !== 'on'
  const exceptions = (f?.members ?? []).filter((m) => m.on === testerOn && names.has(m.user_id))
  const others = members.filter((m) => !(f?.members ?? []).some((x) => x.user_id === m.user_id && x.on === testerOn))
  const setMember = (userId: string, on: boolean | null) => run(async () => {
    if (!f) return ''
    await setMemberFeature(userId, f.id, on)
    const row = (await getFeatures()).find((x) => x.id === f.id)
    if (row) onFeature(row)
    const who = names.get(userId) ?? t`Member`
    return on === null ? t`${who}: back to everyone's setting` : on ? t`${name} is on for ${who}` : t`${name} is off for ${who}`
  })

  const day = n?.sent_at ? new Date(n.sent_at).toLocaleDateString(intlLocale(), { day: 'numeric', month: 'short' }) : ''
  const seen = n?.seen ?? 0
  const reaches = n?.reaches ?? 0
  const off = t({ message: 'Off', context: 'feature switch' })

  return (
    <section className="card admin-card" data-testid={f ? `admin-feature-${f.id}` : `admin-news-${n?.id}`}>
      <div className="admin-head">
        <h3>{name}</h3>
        <span className={`tag feature-step-${step}`}>{modeLabel(step)}</span>
      </div>
      <p className="hint admin-feature-what">{f?.description ?? n?.body}</p>
      {!n && <p className="admin-member-meta muted"><Trans>No “New in Alpeak” card for this one: it works behind the scenes or needs the phone app.</Trans></p>}

      {f && (step === 'admins' || exceptions.length > 0 || others.length > 0) && (
        <div className="feature-people">
          <span className="muted">{testerOn ? t`Testers:` : t`Left out:`}</span>
          {step === 'admins' && <span className="tag-chip static"><Trans>Admins</Trans></span>}
          {exceptions.map((m) => {
            const who = names.get(m.user_id) ?? ''
            return (
            <span className="tag-chip" key={m.user_id}>
              <button className="link-btn" onClick={() => onMember(m.user_id)}>{who}</button>
              <button aria-label={t`Remove ${who}`} disabled={busy || offline}
                onClick={() => void setMember(m.user_id, null)}>×</button>
            </span>
            )
          })}
          {others.length > 0 && (
            <select className="feature-add" value="" disabled={busy || offline} aria-label={testerOn ? t`Add a tester` : t`Leave someone out`}
              onChange={(e) => e.target.value && void setMember(e.target.value, testerOn)}>
              <option value="">{testerOn ? t`+ Add a tester` : t`+ Leave someone out`}</option>
              {others.map((m) => <option key={m.user_id} value={m.user_id}>{names.get(m.user_id)}</option>)}
            </select>
          )}
        </div>
      )}

      {releasing && n && !n.sent_at ? (
        <div className="feature-release" data-testid="feature-release">
          <p className="admin-member-meta"><Trans>Tell members with a “New in Alpeak” card?</Trans></p>
          <div className="feature-news-preview">
            <strong>{n.title}</strong>
            <span>{n.body}</span>
          </div>
          {n.note && <p className="hint">{n.note}</p>}
          <div className="row-end admin-news-actions">
            <button className="btn secondary" disabled={busy || offline} onClick={() => void release('quiet')}>{t`Release quietly`}</button>
            <button className={`btn ${phones ? 'secondary' : 'primary'}`} disabled={busy || offline} onClick={() => void release('app')}>{t`Release with a card`}</button>
            {phones && <button className="btn primary" disabled={busy || offline} onClick={() => void release('push')}>{t`Release with a card and a notification`}</button>}
          </div>
          <button className="link-btn" onClick={() => setReleasing(false)}><Trans>Cancel</Trans></button>
        </div>
      ) : step === 'on' ? (
        <>
          {n && n.sent_at && (
            <p className="admin-member-meta muted">
              {n.withdrawn ? <Trans>Announced {day} · Seen by {seen} of {reaches} · No longer shown</Trans>
                : <Trans>Announced {day} · Seen by {seen} of {reaches}</Trans>}
            </p>
          )}
          <div className="row-end admin-news-actions">
            {f && <button className="btn secondary" disabled={busy || offline} onClick={() => void setStep('admins', t`${name} is back to testing`)}>{t`Back to testing`}</button>}
            {n && n.sent_at && !n.withdrawn && (
              <button className="btn secondary" disabled={busy || offline} data-testid="news-withdraw"
                onClick={() => void run(async () => { onNews(await withdrawNews(n.id)); return t`No longer shown` })}>{t`Stop showing it`}</button>
            )}
            {n && !n.sent_at && (
              <>
                <button className="btn secondary" disabled={busy || offline} data-testid="news-send-app"
                  onClick={() => void run(() => announce(false))}>{t`Show a card`}</button>
                {phones && (
                  <button className="btn primary" disabled={busy || offline} data-testid="news-send-push"
                    onClick={() => void run(() => announce(true))}>{t`Card and notification`}</button>
                )}
              </>
            )}
          </div>
        </>
      ) : (
        <div className="row-end admin-news-actions">
          {step === 'admins'
            ? <button className="btn secondary" disabled={busy || offline} onClick={() => void setStep('off', t`${name}: ${off}`)}>{t`Turn off`}</button>
            : <button className="btn secondary" disabled={busy || offline} onClick={() => void setStep('admins', t`${name}: testing`)}>{t`Start testing`}</button>}
          <button className="btn primary" disabled={busy || offline} data-testid="feature-release-btn"
            onClick={() => (n && !n.sent_at ? setReleasing(true) : void release('quiet'))}>{t`Release to everyone`}</button>
        </div>
      )}
    </section>
  )
}
