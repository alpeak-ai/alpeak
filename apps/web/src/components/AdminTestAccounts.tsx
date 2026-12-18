import { t } from '@lingui/core/macro'
import { Trans } from '@lingui/react/macro'
import { useEffect, useState } from 'react'
import { deleteTestAccount, getTestAccounts, makeTestAccount } from '../api'
import { errMsg } from '../lib/sessionOps'
import { useStore } from '../store'
import type { TestAccount } from '../types'

/** Throwaway test accounts: an address and a code to sign in with, no mailbox needed
 *  (for app store reviewers, testers). They get in at once, on the free trial like anyone new. */
export function AdminTestAccountsCard() {
  const { toast, offline } = useStore()
  const [accounts, setAccounts] = useState<TestAccount[] | null>(null)
  const [failed, setFailed] = useState(false)
  const [label, setLabel] = useState('')
  const [busy, setBusy] = useState(false)

  useEffect(() => {
    let live = true
    getTestAccounts()
      .then((a) => { if (live) setAccounts(a) })
      .catch(() => live && setFailed(true))
    return () => { live = false }
  }, [])

  if (failed) return <p className="hint"><Trans>Test accounts can't be loaded on this server.</Trans></p>
  if (!accounts) return <div className="card skeleton" style={{ height: 120 }} />

  async function make() {
    setBusy(true)
    try {
      const a = await makeTestAccount(label.trim())
      setAccounts([a, ...(accounts ?? [])])
      setLabel('')
      toast(t`Test account made`)
    } catch (e) {
      toast(errMsg(e), 'error')
    } finally {
      setBusy(false)
    }
  }

  async function remove(a: TestAccount) {
    setBusy(true)
    try {
      await deleteTestAccount(a.email)
      setAccounts((accounts ?? []).filter((x) => x.email !== a.email))
      toast(t`Test account deleted`)
    } catch (e) {
      toast(errMsg(e), 'error')
    } finally {
      setBusy(false)
    }
  }

  async function copy(text: string) {
    try { await navigator.clipboard.writeText(text); toast(t`Copied`) } catch { toast(text) }
  }

  return (
    <>
      <section className="card admin-card" data-testid="admin-test-accounts">
        <label className="field">
          <span><Trans>Name (optional)</Trans></span>
          <input maxLength={40} value={label} placeholder={t`For example: Google review`}
            onChange={(e) => setLabel(e.target.value)} />
        </label>
        <p className="hint">
          <Trans>You get an email address and a code to give a store reviewer or a tester: the email as the username, the code as the password. No mailbox needed. The code works until you delete the account. It starts on the free trial, like anyone new.</Trans>
        </p>
        <button className="btn primary block" disabled={busy || offline} onClick={() => void make()}>
          <Trans>Make a test account</Trans>
        </button>
      </section>
      {accounts.map((a) => (
        <section className="card admin-card" key={a.email} data-testid="admin-test-account">
          {a.label && <div className="admin-head"><h3>{a.label}</h3></div>}
          <button className="setting" onClick={() => void copy(a.email)}>
            <span className="grow"><span className="muted"><Trans>Email</Trans></span><br />{a.email}</span>
            <span className="muted"><Trans>Copy</Trans></span>
          </button>
          {a.code && (
            <button className="setting" onClick={() => void copy(a.code)}>
              <span className="grow"><span className="muted"><Trans>Password (the sign-in code)</Trans></span><br /><span className="num">{a.code}</span></span>
              <span className="muted"><Trans>Copy</Trans></span>
            </button>
          )}
          <p className="hint">{a.signed_in ? t`Someone has used this account.` : t`Nobody has used this account yet.`}</p>
          <button className="btn block" disabled={busy || offline} onClick={() => void remove(a)}>
            {a.signed_in ? t`Delete test account and its data` : t`Delete test account`}
          </button>
        </section>
      ))}
    </>
  )
}
