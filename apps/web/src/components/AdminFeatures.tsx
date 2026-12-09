import { t } from '@lingui/core/macro'
import { Trans } from '@lingui/react/macro'
import { useEffect, useState } from 'react'
import { getFeatures, getMemberFeatures, setFeatureForEveryone, setMemberFeature } from '../api'
import { errMsg } from '../lib/sessionOps'
import { useStore } from '../store'
import type { AdminFeature, AdminMember, FeatureMode, MemberFeature } from '../types'

/** Feature switches (services/api/app/features.py): a server default per feature, what
 *  admins set for everyone, and a member's own setting, which wins. Changes apply at once. */

export function modeLabel(mode: FeatureMode): string {
  return mode === 'on' ? t`Everyone` : mode === 'admins' ? t`Admins only` : t({ message: 'Off', context: 'feature switch' })
}

/** Admin > Features: every switch, for everyone, and who has a setting of their own. */
export function AdminFeaturesScreen({ members, onMember }: { members: AdminMember[]; onMember: (id: string) => void }) {
  const { toast, offline } = useStore()
  const [list, setList] = useState<AdminFeature[] | null>(null)
  const [failed, setFailed] = useState<string | null>(null)
  const [busy, setBusy] = useState<string | null>(null)
  useEffect(() => {
    let live = true
    getFeatures().then((f) => live && setList(f)).catch((e) => live && setFailed(errMsg(e)))
    return () => { live = false }
  }, [])
  if (failed) return <p className="hint"><Trans>Couldn't load the features: {failed}</Trans></p>
  if (!list) return <div className="card skeleton" style={{ height: 160 }} />

  const names = new Map(members.map((m) => [m.user_id, m.display_name || m.email || t`Member`]))
  async function change(f: AdminFeature, mode: FeatureMode | null) {
    setBusy(f.id)
    try {
      const row = await setFeatureForEveryone(f.id, mode)
      setList((l) => l?.map((x) => (x.id === row.id ? row : x)) ?? null)
      const name = row.name
      const now = modeLabel(row.everyone_gets)
      toast(t`${name}: ${now}`)
    } catch (e) {
      toast(errMsg(e), 'error')
    } finally {
      setBusy(null)
    }
  }

  return (
    <>
      {list.map((f) => {
        const own = f.members.filter((m) => names.has(m.user_id))
        const def = modeLabel(f.server_default)
        return (
          <section className="card admin-card" key={f.id} data-testid={`admin-feature-${f.id}`}>
            <div className="admin-head"><h3>{f.name}</h3></div>
            <p className="hint admin-feature-what">{f.description}</p>
            <div className="seg small admin-feature-seg" role="radiogroup" aria-label={t`${f.name} for everyone`}>
              {([null, 'on', 'admins', 'off'] as const).map((mode) => {
                const on = f.everyone === mode
                return (
                  <button key={mode ?? 'default'} role="radio" aria-checked={on} className={on ? 'on' : ''}
                    disabled={busy === f.id || offline || on}
                    onClick={() => void change(f, mode)}
                  >{mode === null ? t`Default` : modeLabel(mode)}</button>
                )
              })}
            </div>
            <p className="admin-member-meta muted">
              <Trans>Server default: {def}</Trans>
              {own.length > 0 && (
                <>
                  {' · '}
                  {own.map((m, i) => (
                    <span key={m.user_id}>
                      {i > 0 ? ', ' : ''}
                      <button className="link-btn" onClick={() => onMember(m.user_id)}>{names.get(m.user_id)}</button>
                      {' '}({m.on ? t`on` : t`off`})
                    </span>
                  ))}
                </>
              )}
            </p>
          </section>
        )
      })}
      <p className="hint"><Trans>A member's own setting, on their page under Members, wins over these.</Trans></p>
    </>
  )
}

/** A member's page: each feature, as everyone gets it or on/off for them only. */
export function MemberFeatures({ member }: { member: AdminMember }) {
  const { toast, offline } = useStore()
  const [list, setList] = useState<MemberFeature[] | null>(null)
  const [failed, setFailed] = useState(false)
  const [busy, setBusy] = useState(false)
  useEffect(() => {
    let live = true
    getMemberFeatures(member.user_id).then((f) => live && setList(f)).catch(() => live && setFailed(true))
    return () => { live = false }
  }, [member.user_id])
  // An older server has no switches yet: nothing to show.
  if (failed || (list && list.length === 0)) return null
  if (!list) return <div className="card skeleton" style={{ height: 120 }} />

  async function change(f: MemberFeature, on: boolean | null) {
    setBusy(true)
    try {
      const rows = await setMemberFeature(member.user_id, f.id, on)
      setList(rows)
      const name = f.name
      const row = rows.find((r) => r.id === f.id)
      toast(row?.on ? t`${name} is on for this member` : t`${name} is off for this member`)
    } catch (e) {
      toast(errMsg(e), 'error')
    } finally {
      setBusy(false)
    }
  }

  return (
    <section className="settings-group" data-testid="member-features">
      <h2 className="settings-group-title"><Trans>Features</Trans></h2>
      <div className="card admin-card">
        <div className="admin-list">
          {list.map((f) => {
            const gets = f.everyone_gets ? t`on` : t`off`
            return (
              <div className="admin-row admin-feature-row" key={f.id}>
                <div className="grow admin-member-id">
                  <strong>{f.name}</strong>
                  <span className="muted">{f.own === null ? t`As everyone: ${gets}` : f.own ? t`On for them only` : t`Off for them only`}</span>
                </div>
                <div className="seg small" role="radiogroup" aria-label={f.name}>
                  {([null, true, false] as const).map((v) => {
                    const on = f.own === v
                    return (
                      <button key={String(v)} role="radio" aria-checked={on} className={on ? 'on' : ''}
                        disabled={busy || offline || on}
                        onClick={() => void change(f, v)}
                      >{v === null ? t`Default` : v ? t({ message: 'On', context: 'feature switch' }) : t({ message: 'Off', context: 'feature switch' })}</button>
                    )
                  })}
                </div>
              </div>
            )
          })}
        </div>
      </div>
    </section>
  )
}
