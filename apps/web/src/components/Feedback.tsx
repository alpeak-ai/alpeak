import { useEffect, useState } from 'react'
import { plural, t } from '@lingui/core/macro'
import { Trans } from '@lingui/react/macro'
import { dismissFeedback, feedbackPrompt, sendFeedback } from '../api'
import type { FeedbackAbout, FeedbackWhere } from '../api'
import { useStore } from '../store'
import { maybeAskStoreReview, storeReviewReady } from '../storeReview'
import { Sheet } from './ui/Sheet'

/** "How do you like Alpeak so far?": stars, then one optional line. Asked rarely, right
 *  after a workout is saved (the server decides when, app/coach/feedback.py), and any
 *  time from Settings. */

type Listener = (about: FeedbackAbout | null) => void
const listeners = new Set<Listener>()

/** A workout was just saved. `efforts`: how hard each exercise felt, as effort (10 −
 *  reps left in the tank), where the person said. A workout that mostly felt too hard is
 *  a bad moment to ask how they like the app. */
export function afterWorkoutSaved(efforts: (number | null | undefined)[]): void {
  const rated = efforts.filter((e): e is number => e != null)
  if (rated.length && rated.filter((e) => e >= 10).length * 2 >= rated.length) return
  void feedbackPrompt().then(({ ask, feature }) => {
    if (!ask) { maybeAskStoreReview(); return }
    // Once the "Workout logged" toast is gone (store.tsx: 2.6 s), so nothing overlaps.
    window.setTimeout(() => listeners.forEach((l) => l(feature ?? null)), 2800)
  })
}

/** Where the after-workout ask shows up (mounted once, in the app shell). */
export function FeedbackHost() {
  const [open, setOpen] = useState<{ about: FeedbackAbout | null } | null>(null)
  useEffect(() => {
    const l: Listener = (about) => { storeReviewReady(); setOpen({ about }) }
    listeners.add(l)
    return () => { listeners.delete(l) }
  }, [])
  if (!open) return null
  return <FeedbackSheet where="after_workout" about={open.about} onClose={() => setOpen(null)} />
}

/** `about`: one new feature instead of Alpeak as a whole. */
export function FeedbackSheet({ where, about, onClose }: { where: FeedbackWhere; about?: FeedbackAbout | null; onClose: () => void }) {
  const { toast } = useStore()
  const [rating, setRating] = useState<number | null>(null)
  const [text, setText] = useState('')
  const [busy, setBusy] = useState(false)

  async function send(r: number | null, words: string) {
    setBusy(true)
    try {
      await sendFeedback({ rating: r, text: words, where, ...(about ? { feature: about.id } : {}) })
      toast(t`Thanks!`)
      onClose()
    } catch (e) {
      toast(e instanceof Error ? e.message : String(e), 'error')
    } finally {
      setBusy(false)
    }
  }

  /** Closing keeps what was given: stars alone are an answer. */
  function close() {
    if (rating != null || text.trim()) { void send(rating, text); return }
    if (where === 'after_workout') dismissFeedback()
    onClose()
  }

  const question = rating == null
    ? (where === 'settings' ? t`Anything to tell us?` : null)
    : rating <= 3 ? t`What would make it better?` : t`What do you like most?`
  const title = about ? t`How do you like it?` : t`How do you like Alpeak so far?`
  const canSend = rating != null || text.trim() !== ''
  return (
    <Sheet
      title={title}
      onClose={close}
      footer={(question != null) && (
        <button className="btn primary block" disabled={!canSend || busy} onClick={() => void send(rating, text)}>
          {busy ? t`Sending…` : t`Send`}
        </button>
      )}
    >
      <div className="feedback">
        {about && <p className="feedback-about">{about.title}</p>}
        <div className="stars feedback-stars" role="radiogroup" aria-label={title}>
          {[1, 2, 3, 4, 5].map((n) => (
            <button
              key={n}
              role="radio"
              aria-checked={rating === n}
              aria-label={plural(n, { one: '# star', other: '# stars' })}
              className={`star${rating != null && n <= rating ? ' on' : ''}`}
              onClick={() => setRating(n)}
            >
              ★
            </button>
          ))}
        </div>
        {question != null && (
          <label className="field">
            <span>{question}</span>
            <textarea rows={3} maxLength={2000} value={text} onChange={(e) => setText(e.target.value)} />
          </label>
        )}
        {about && where === 'after_workout' && rating == null && (
          <button className="link-btn" onClick={close}><Trans>I haven't used it yet</Trans></button>
        )}
      </div>
    </Sheet>
  )
}
