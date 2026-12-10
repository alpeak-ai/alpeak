import { useEffect, useState } from 'react'
import { t } from '@lingui/core/macro'
import { askPush, markPushAsked, pushAsked, pushOffered, pushPermission } from '../push'

/** One line on Today, once, after their first workout (phone app only, and only when this
 *  server sends notifications): may the coach tell them when it changes their week (and
 *  about a new feature an admin announces: the consent Apple asks for, guideline 4.5.4)? "Yes"
 *  brings the phone's own prompt, which iOS shows only once; "Not now" hides it for good
 *  (Settings › Notifications stays). */
export function PushAsk() {
  const [show, setShow] = useState(false)
  useEffect(() => {
    let live = true
    if (pushAsked()) return
    void (async () => {
      const ok = await pushOffered() && (await pushPermission()) === 'prompt'
      if (live) setShow(ok)
    })()
    return () => { live = false }
  }, [])
  if (!show) return null
  return (
    <section className="card compact" data-testid="push-ask">
      <p>{t`Get a note when your coach changes your week, or when there's something new?`}</p>
      <div className="row-end">
        <button className="btn secondary" onClick={() => { markPushAsked('later'); setShow(false) }}>{t`Not now`}</button>
        <button className="btn primary" onClick={async () => {
          markPushAsked('yes')
          setShow(false)
          await askPush()
        }}>{t`Yes`}</button>
      </div>
    </section>
  )
}
