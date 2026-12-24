/** Finding a gym on a trip (services/api/app/gyms.py), behind the "travel_gyms" switch: a few
 *  gyms around where they'll stay while they plan it, the best for their workouts marked, and
 *  the ones around them on Today once they're there. Choosing is theirs: a gym opens in Google
 *  Maps, nothing is kept. */
import { useEffect, useState } from 'react'
import { Trans } from '@lingui/react/macro'
import { t } from '@lingui/core/macro'
import { gymsThere, placesLike, type Gym, type GymsFound, type PlaceIdea } from '../api'
import { tripAddress } from '../calendar'
import { formatNumber, intlLocale } from '../i18n'
import { useFeature } from '../lib/features'
import { fmtDay, isoDay } from '../lib/plan'
import type { PlannedEvent } from '../types'
import { eventName } from './EventCards'
import { Icon } from './ui/Icon'

export const FEATURE = 'travel_gyms'

/** Google Maps, searching for gyms in `town`, or around the person without one. */
const mapsUrl = (town = '') => `https://www.google.com/maps/search/?api=1&query=${encodeURIComponent(`gym ${town}`.trim())}`

/** Rounded: it's a straight line, the walk is longer. */
function away(metres: number): string {
  if (metres >= 950) { const km = formatNumber(metres / 1000, { maximumFractionDigits: 1 }); return t`about ${km} km away` }
  const m = Math.max(50, Math.round(metres / 50) * 50)
  return t`about ${m} m away`
}

/** What to know about a gym: how far, and whether it's open for the workouts there. */
function facts(g: Gym, at: string[]): string {
  const time = at.length ? new Date(`2026-01-01T${at[0]}`).toLocaleTimeString(intlLocale(), { hour: 'numeric', minute: '2-digit' }) : ''
  const opens = g.open === null ? '' : at.length === 1
    ? (g.open ? t`open for your ${time} workouts` : t`closed for your ${time} workouts`)
    : at.length ? (g.open ? t`open at your usual times` : t`closed at your usual times`)
    : (g.open ? t`open on your workout days` : t`closed on some workout days`)
  return [g.metres === null ? '' : away(g.metres), opens].filter(Boolean).join(' · ').replace(/^./, (c) => c.toUpperCase())
}

/** Gyms for a trip: around the address they stay at (their calendar's, or typed with
 *  suggestions), else in the town. The address is only used to look, never kept. */
export function GymsThere({ town, from, until }: { town: string; from: string; until: string }) {
  const [text, setText] = useState('')
  const [address, setAddress] = useState('')
  const [typed, setTyped] = useState(false)
  const [ideas, setIdeas] = useState<PlaceIdea[]>([])
  const [found, setFound] = useState<{ ask: string } & GymsFound | null>(null)
  const where = address || town
  const ask = JSON.stringify([town, address, from, until])

  useEffect(() => {
    if (typed) return
    let live = true
    void tripAddress(from, until || from).then((a) => { if (live) { setText(a); setAddress(a) } })
    return () => { live = false }
  }, [typed, from, until])

  useEffect(() => {
    if (!typed || text.trim().length < 3 || text === address) { setIdeas([]); return }
    let live = true
    const wait = setTimeout(() => { void placesLike(text.trim()).then((p) => { if (live) setIdeas(p) }) }, 300)
    return () => { live = false; clearTimeout(wait) }
  }, [typed, text, address])

  useEffect(() => {
    if (where.length < 2) return
    let live = true
    void gymsThere({ place: town, address, start: from, end: until || null }).then((f) => { if (live) setFound({ ask, ...f }) })
    return () => { live = false }
  }, [ask, where, town, address, from, until])

  const take = (a: string) => { setText(a); setAddress(a.trim()) }
  const best = found?.gyms.find((g) => g.best)
  return (
    <>
      <label className="field">
        <span><Trans>Where you're staying, to find gyms nearby</Trans></span>
        <input value={text} maxLength={120} autoComplete="off" placeholder={t`Hotel or address`}
          onChange={(e) => { setTyped(true); setText(e.target.value) }}
          onBlur={() => take(text)} onKeyDown={(e) => { if (e.key === 'Enter') e.currentTarget.blur() }} />
      </label>
      {ideas.length > 0 && (
        <div className="action-list place-ideas" role="group" aria-label={t`Matching addresses`}>
          {ideas.map((p) => (
            // Before the field loses focus, which would take what's typed so far.
            <button key={p.text} type="button" className="action-row" onPointerDown={(e) => e.preventDefault()} onClick={() => take(p.text)}>
              <span className="grow">
                <span className="need-title">{p.name}</span>
                <span className="need-sub">{p.detail}</span>
              </span>
            </button>
          ))}
          <span className="muted gyms-from" translate="no">Google Maps</span>
        </div>
      )}
      {where.length < 2 ? null : found?.ask !== ask ? (
        <p className="muted" role="status"><Trans>Looking for gyms…</Trans></p>
      ) : !found.gyms.length ? (
        <a className="link" href={mapsUrl(where)} target="_blank" rel="noreferrer"><Trans>See gyms there on Google Maps</Trans></a>
      ) : (
        <section className="gyms" aria-label={t`Gyms there`} data-testid="gyms">
          <div className="gyms-head">
            <span>{found.gyms[0].metres === null ? t`Gyms in ${where}` : t`Gyms near where you're staying`}</span>
            {/* Google's name goes with its results, never translated (its terms). */}
            <span className="muted gyms-from" translate="no">Google Maps</span>
          </div>
          <div className="action-list">
            {found.gyms.map((g) => (
              <a key={g.url} className="action-row gym-row" href={g.url} target="_blank" rel="noreferrer">
                <span className="grow">
                  <span className="need-title">{g.name}{g.best && <span className="pill"><Trans>Our pick</Trans></span>}</span>
                  <span className="need-sub">{g.address}</span>
                  <span className="need-sub wrap">{facts(g, found.at)}</span>
                </span>
                <span className="link"><Trans>Map</Trans></span>
              </a>
            ))}
            <a className="action-row accent" href={mapsUrl(where)} target="_blank" rel="noreferrer"><Trans>See more on Google Maps</Trans></a>
          </div>
          {best && <p className="muted gyms-why">{best.open ? t`Our pick is the closest one that's open for your workouts and well rated on Google.` : t`Our pick is the closest one that's well rated on Google.`} <Trans>Before you go, check that it has what you need, sells day passes and is open if there's a public holiday.</Trans></p>}
        </section>
      )}
    </>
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
