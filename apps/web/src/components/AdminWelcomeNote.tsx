import { t } from '@lingui/core/macro'
import { Trans } from '@lingui/react/macro'
import { useEffect, useState } from 'react'
import { getWelcomeNote, saveWelcomeNote } from '../api'
import { errMsg } from '../lib/sessionOps'
import { useStore } from '../store'
import type { WelcomeNote } from '../types'

const EMPTY: WelcomeNote = { en: '', fr: '', de: '', it: '', by: '' }

/** A short personal note at the end of the joining emails (welcome, "you're in",
 *  invitation), in English, French, German and Italian, and the name it is signed with. Empty = none. */
export function AdminWelcomeNoteCard({ mail }: { mail: boolean }) {
  const { toast, offline } = useStore()
  const [saved, setSaved] = useState<WelcomeNote | null>(null)
  const [draft, setDraft] = useState<WelcomeNote>(EMPTY)
  const [saving, setSaving] = useState(false)
  const [failed, setFailed] = useState(false)

  useEffect(() => {
    let live = true
    getWelcomeNote()
      .then((n) => { if (live) { setSaved(n); setDraft(n) } })
      .catch(() => live && setFailed(true))
    return () => { live = false }
  }, [])

  if (failed) return null
  if (!saved) return <div className="card skeleton" style={{ height: 120 }} />
  const dirty = draft.en !== saved.en || draft.fr !== saved.fr || (draft.de ?? '') !== (saved.de ?? '') || (draft.it ?? '') !== (saved.it ?? '') || draft.by !== saved.by

  async function save() {
    setSaving(true)
    try {
      const n = await saveWelcomeNote(draft)
      setSaved(n)
      setDraft(n)
      toast(n.en || n.fr || n.de || n.it ? t`Note saved` : t`Note removed`)
    } catch (e) {
      toast(errMsg(e), 'error')
    } finally {
      setSaving(false)
    }
  }

  return (
    <section className="card admin-card" data-testid="admin-welcome-note">
      <div className="admin-head"><h3><Trans>Your note in the welcome emails</Trans></h3></div>
      <label className="field">
        <span><Trans>English</Trans></span>
        <textarea rows={4} maxLength={1000} value={draft.en}
          onChange={(e) => setDraft({ ...draft, en: e.target.value })} />
      </label>
      <label className="field">
        <span><Trans>French</Trans></span>
        <textarea rows={4} maxLength={1000} value={draft.fr} lang="fr"
          onChange={(e) => setDraft({ ...draft, fr: e.target.value })} />
      </label>
      <label className="field">
        <span><Trans>German</Trans></span>
        <textarea rows={4} maxLength={1000} value={draft.de ?? ''} lang="de"
          onChange={(e) => setDraft({ ...draft, de: e.target.value })} />
      </label>
      <label className="field">
        <span><Trans>Italian</Trans></span>
        <textarea rows={4} maxLength={1000} value={draft.it ?? ''} lang="it"
          onChange={(e) => setDraft({ ...draft, it: e.target.value })} />
      </label>
      <label className="field">
        <span><Trans>Signed</Trans></span>
        <input maxLength={80} value={draft.by} onChange={(e) => setDraft({ ...draft, by: e.target.value })} />
      </label>
      <p className="hint">
        {mail
          ? t`Ends every welcome and invitation email. Leave it empty for none.`
          : t`Email isn't set up on this server, so no welcome emails go out yet.`}
      </p>
      <button className="btn primary block" disabled={!dirty || saving || offline} onClick={() => void save()}>
        <Trans>Save note</Trans>
      </button>
    </section>
  )
}
