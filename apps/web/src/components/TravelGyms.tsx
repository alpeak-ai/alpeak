/** Finding a gym on a trip (services/api/app/gyms.py), behind the "travel_gyms" switch: a few
 *  gyms in the town they're going to while they plan it, and the ones around them on Today
 *  once they're there. Choosing is theirs: a gym opens in Google Maps, nothing is picked or
 *  kept. */
import { useEffect, useState } from 'react'
import { Trans } from '@lingui/react/macro'
import { t } from '@lingui/core/macro'
import { gymsIn, type Gym } from '../api'
import { useFeature } from '../lib/features'
import { fmtDay, isoDay } from '../lib/plan'
import type { PlannedEvent } from '../types'
import { eventName } from './EventCards'
import { Icon } from './ui/Icon'

export const FEATURE = 'travel_gyms'

/** Google Maps, searching for gyms in `town`, or around the person without one. */
const mapsUrl = (town = '') => `https://www.google.com/maps/search/?api=1&query=${encodeURIComponent(`gym ${town}`.trim())}`

export function GymsThere({ town }: { town: string }) {
  const [found, setFound] = useState<{ town: string; gyms: Gym[] } | null>(null)
  useEffect(() => {
    if (town.length < 2) return
    let live = true
    void gymsIn(town).then((gyms) => { if (live) setFound({ town, gyms }) })
    return () => { live = false }
  }, [town])

  if (town.length < 2) return <p className="muted"><Trans>Add the town above to see gyms there.</Trans></p>
  if (found?.town !== town) return <p className="muted" role="status"><Trans>Looking for gyms in {town}…</Trans></p>
  if (!found.gyms.length) {
    return <a className="link" href={mapsUrl(town)} target="_blank" rel="noreferrer"><Trans>See gyms in {town} on Google Maps</Trans></a>
  }
  return (
    <section className="gyms" aria-label={t`Gym ideas in ${town}`} data-testid="gyms">
      <div className="gyms-head">
        <span><Trans>Gym ideas in {town}</Trans></span>
        {/* Google's name goes with its results, never translated (its terms). */}
        <span className="muted gyms-from" translate="no">Google Maps</span>
      </div>
      <div className="action-list">
        {found.gyms.map((g) => (
          <a key={g.url} className="action-row gym-row" href={g.url} target="_blank" rel="noreferrer">
            <span className="grow">
              <span className="need-title">{g.name}</span>
              <span className="need-sub">{g.address}</span>
            </span>
            <span className="link"><Trans>Map</Trans></span>
          </a>
        ))}
        <a className="action-row accent" href={mapsUrl(town)} target="_blank" rel="noreferrer"><Trans>See more on Google Maps</Trans></a>
      </div>
    </section>
  )
}

/** On Today, on a trip where they train at a gym. A tap on the trip opens the day (`onOpen`),
 *  where it can be taken back. */
export function GymsNearMe({ trip, onOpen }: { trip: PlannedEvent | undefined; onOpen: () => void }) {
  const on = useFeature(FEATURE)
  if (!on || !trip) return null
  const where = eventName(trip)
  const until = trip.end_date && trip.end_date > isoDay() ? fmtDay(trip.end_date) : ''
  return (
    <section className="card gyms-near" data-testid="gyms-near">
      <button className="gyms-trip" onClick={onOpen}>
        <span className="grow">
          <span className="need-title">{until ? t`${where} until ${until}` : where}</span>
          <span className="need-sub wrap"><Trans>Until then, your workouts use gym equipment</Trans></span>
        </span>
        <Icon name="chevron" />
      </button>
      <a className="btn secondary block" href={mapsUrl()} target="_blank" rel="noreferrer"><Trans>Gyms near me</Trans></a>
    </section>
  )
}
