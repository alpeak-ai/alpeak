import { useEffect, useState } from 'react'
import { plural, t } from '@lingui/core/macro'
import { dismissFeedback, feedbackPrompt, sendFeedback } from '../api'
import type { FeedbackWhere } from '../api'
import { useStore } from '../store'
import { maybeAskStoreReview, storeReviewReady } from '../storeReview'
import { Sheet } from './ui/Sheet'

/** "How do you like Alpeak so far?": stars, then one optional line. Asked rarely, right
 *  after a workout is saved (the server decides when, app/coach/feedback.py), and any
 *  time from Settings. */

type Listener = () => void
const listeners = new Set<Listener>()

/** A workout was just saved. `efforts`: how hard each exercise felt, as effort (10 −
 *  reps left in the tank), where the person said. A workout that mostly felt too hard is
 *  a bad moment to ask how they like the app. */
export function afterWorkoutSaved(efforts: (number | null | undefined)[]): void {
  const rated = efforts.filter((e): e is number => e != null)
  if (rated.length && rated.filter((e) => e >= 10).length * 2 >= rated.length) return
  void feedbackPrompt().then((ask) => {
    if (!ask) { maybeAskStoreReview(); return }
    // Once the "Workout logged" toast is gone (store.tsx: 2.6 s), so nothing overlaps.
    window.setTimeout(() => listeners.forEach((l) => l()), 2800)
  })
}

/** Where the after-workout ask shows up (mounted once, in the app shell). */
export function FeedbackHost() {
  const [open, setOpen] = useState(false)
  useEffect(() => {
    const l = () => { storeReviewReady(); setOpen(true) }
    listeners.add(l)
    return () => { listeners.delete(l) }
  }, [])
  if (!open) return null
  return <FeedbackSheet where="after_workout" onClose={() => setOpen(false)} />
}

export function FeedbackSheet({ where, onClose }: { where: FeedbackWhere; onClose: () => void }) {
  const { toast } = useStore()
  const [rating, setRating] = useState<number | null>(null)
  const [text, setText] = useState('')
  const [busy, setBusy] = useState(false)

  async function send(r: number | null, words: string) {
    setBusy(true)
    try {
      await sendFeedback({ rating: r, text: words, where })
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
  const canSend = rating != null || text.trim() !== ''
  return (
    <Sheet
      title={t`How do you like Alpeak so far?`}
      onClose={close}
      footer={(question != null) && (
        <button className="btn primary block" disabled={!canSend || busy} onClick={() => void send(rating, text)}>
          {busy ? t`Sending…` : t`Send`}
        </button>
      )}
    >
      <div className="feedback">
        <div className="stars feedback-stars" role="radiogroup" aria-label={t`How do you like Alpeak so far?`}>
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
      </div>
    </Sheet>
  )
}
