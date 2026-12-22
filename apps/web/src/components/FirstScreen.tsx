import type { ReactNode } from 'react'
import { Trans } from '@lingui/react/macro'
import { Figure } from '../figure/Figure'
import { MOVEMENTS } from '../figure/movements'
import { PeakPicture, useUnderClock } from './Peak'
import { BrandMark } from './ui/BrandMark'
import { Icon } from './ui/Icon'
import { LanguageSwitch } from './ui/LanguageSwitch'

/** The first screen of the app, before setup: what it is, and one way in (`children`). Signed
 *  in already (Welcome) or not yet (GuestSetup), it is the same one. */
export function FirstScreen({ look, children }: {
  /** The new look (switch new_look): on the mountain. */
  look: boolean
  children: ReactNode
}) {
  const title = <h1 className="welcome-title"><Trans>Training that fits <strong>you</strong></Trans></h1>
  const line = <Trans>I'm your coach. Tell me a little about you and I'll build training around your week, then adjust it as you go.</Trans>
  // No tabs yet, so no Settings: the language is switched here.
  const top = <><span className="brand"><BrandMark />Alpeak</span><LanguageSwitch className="welcome-lang" /></>
  if (look) return <OnTheMountain top={top}>{title}<p>{line}</p>{children}</OnTheMountain>
  return (
    <div className="welcome" data-testid="welcome">
      {top}
      {/* One centred card, like the sign-in screen before it, so the two read as one flow. */}
      <div className="welcome-card">
        {/* Our own drawn figure, moving: the app is about training, from the first screen. */}
        <div className="welcome-figure"><Figure movement={MOVEMENTS.goblet_squat} bare /></div>
        {title}
        <p className="welcome-coach">
          <span className="flow-coach-ic" aria-hidden="true"><Icon name="coach" size={15} /></span>
          <span>{line}</span>
        </p>
        <div className="welcome-actions">{children}</div>
      </div>
    </div>
  )
}

function OnTheMountain({ top, children }: { top: ReactNode; children: ReactNode }) {
  const box = useUnderClock<HTMLDivElement>()
  return (
    <div ref={box} className="welcome on-peak" data-testid="welcome">
      <PeakPicture />
      {top}
      <div className="welcome-actions">{children}</div>
    </div>
  )
}
