import { useEffect, useLayoutEffect, useRef } from 'react'
import type { MessageDescriptor } from '@lingui/core'
import { msg, plural, t } from '@lingui/core/macro'
import { useLingui } from '@lingui/react'
import { syncAccountLocale } from './i18n/account'
import { StoreProvider, tabFromPath, useStore } from './store'
import { startPush } from './push'
import { reducedMotion } from './lib/motion'
import { slideIn, useSwipe } from './lib/swipe'
import type { Way } from './lib/swipe'
import { openNewsFromPush, useTryNews } from './components/WhatsNew'
import type { Tab } from './store'
import { Today } from './components/Today'
import { Plan } from './components/Plan'
import { Coach } from './components/Coach'
import { Profile, Settings } from './components/You'
import { Icon } from './components/ui/Icon'
import { Toasts } from './components/ui/Toasts'
import { SyncBar } from './components/SyncBar'
import { Welcome } from './components/Welcome'
import { Tour } from './components/Tour'
import { readPendingSetup } from './pendingSetup'
import { countUse, redeemGift } from './api'
import { LiveHost } from './components/LiveHost'
import { FeedbackHost } from './components/Feedback'
import { takeGiftCode } from './components/GiftPage'

const TABS: { id: Tab; label: MessageDescriptor; icon: string }[] = [
  { id: 'today', label: msg`Today`, icon: 'today' },
  { id: 'plan', label: msg`Plan`, icon: 'plan' },
  { id: 'coach', label: msg`Coach`, icon: 'coach' },
  { id: 'profile', label: msg`Profile`, icon: 'you' },
  { id: 'settings', label: msg`Settings`, icon: 'settings' },
]

export function App() {
  // The account's language (chosen on another device) wins over this device's.
  useEffect(() => { void syncAccountLocale() }, [])
  return (
    <StoreProvider>
      <Shell />
    </StoreProvider>
  )
}

function Shell() {
  const { tab, setTab, section, profile, pendingLogs, syncJob, plan, planLoaded, onboarding, offline, tourOpen, toast, coachOverWorkout } = useStore()
  const { _ } = useLingui()
  // Each tab keeps its place: back on it, the page is where it was left. Tapping the tab
  // that is open goes to its top.
  const places = useRef<Partial<Record<Tab, number>>>({})
  const swiped = useRef<Way | null>(null)
  useLayoutEffect(() => {
    window.scrollTo({ top: section ? 0 : places.current[tab] ?? 0 })
    if (swiped.current) slideIn(swiped.current)
    swiped.current = null
  }, [tab]) // eslint-disable-line react-hooks/exhaustive-deps
  const openTab = (to: Tab) => {
    // A profile or settings section closes when its tab is left: the tab opens at its top.
    places.current[tab] = section ? 0 : window.scrollY
    if (to === tab) window.scrollTo({ top: 0, behavior: section || reducedMotion() ? 'auto' : 'smooth' })
    setTab(to)
  }
  // Setup (questions, then the plan before it's built) takes the whole screen: the other
  // tabs have nothing in them yet.
  const settingUp = !plan && tab === 'coach' && !!onboarding && !!(onboarding.question || onboarding.recap)
  // A swipe goes to the tab beside this one. Not from a profile or settings section: that is
  // a page deeper, left with its Back.
  const beside = (way: Way) => TABS[TABS.findIndex((t) => t.id === tab) + way]?.id
  useSwipe(!section && !settingUp, (way) => !!beside(way), (way) => {
    swiped.current = way
    openTab(beside(way))
  })
  // Which tabs get opened, as daily totals that say nobody's name (app/coach/app_use.py).
  useEffect(() => { if (plan) countUse(`tab_${tab}`) }, [tab, !!plan]) // eslint-disable-line react-hooks/exhaustive-deps
  // Notifications from the coach (push.ts): a tap opens the tab it points to; one about a
  // new feature (/news/<id>) does what its "try it" does (WhatsNew.tsx).
  const tryNews = useTryNews()
  useEffect(() => {
    if (!plan) return
    startPush((path) => {
      const news = /^\/news\/([\w-]+)$/.exec(path)
      if (news) void openNewsFromPush(news[1], tryNews, () => setTab('today'))
      else setTab(tabFromPath(path))
    })
  }, [!!plan]) // eslint-disable-line react-hooks/exhaustive-deps
  // A gift opened before signing in (GiftPage): redeemed now that the account exists.
  useEffect(() => {
    const code = takeGiftCode()
    if (!code) return
    redeemGift(code)
      .then((r) => toast(plural(r.months, { one: 'Gift added: # month of Alpeak', other: 'Gift added: # months of Alpeak' })))
      .catch((e: unknown) => toast(e instanceof Error ? e.message : t`Couldn't open the gift. Try the code in Settings.`, 'error'))
  }, []) // eslint-disable-line react-hooks/exhaustive-deps
  // Setup answered before signing in (GuestSetup): no welcome (answering it is what the
  // welcome leads to), the coach sends it (Coach.tsx).
  const pending = useRef(readPendingSetup() !== null)
  useEffect(() => { if (pending.current) setTab('coach') }, []) // eslint-disable-line react-hooks/exhaustive-deps
  // Until the plan and (without one) where onboarding stands are both known, show
  // nothing: neither Today's empty state nor the welcome flashes first.
  if (!plan && !offline && (!planLoaded || onboarding === null)) {
    return <div className="signin-screen" aria-busy="true" aria-label="Loading" />
  }
  // First open: the welcome comes before the tabs until the athlete connects or skips.
  if (planLoaded && !plan && onboarding?.welcome && readPendingSetup() === null) {
    return (
      <div className="app welcome-app">
        <Welcome />
        <SyncBar />
        <Toasts />
      </div>
    )
  }
  const badge: Partial<Record<Tab, boolean>> = {
    profile: (profile?.to_confirm ?? []).length > 0,
    today: pendingLogs > 0,
  }
  return (
    <div className={`app${syncJob ? ' has-sync' : ''}${tourOpen ? ' touring' : ''}${settingUp ? ' setting-up' : ''}`}>
      <main className={tab === 'coach' ? 'main coach-main' : 'main'}>
        {tab === 'today' && <Today />}
        {tab === 'plan' && <Plan />}
        <LiveHost />
        {/* Coach stays mounted so the thread and scroll position survive tab switches. */}
        {/* Over the live workout too (its chat button), which stays open underneath. */}
        <div className={`coach-host${coachOverWorkout ? ' over' : ''}`} hidden={tab !== 'coach' && !coachOverWorkout}>
          <Coach active={tab === 'coach' || coachOverWorkout} />
        </div>
        {tab === 'profile' && <Profile />}
        {tab === 'settings' && <Settings />}
      </main>
      {/* Where a swipe leads, in the space the page leaves (lib/swipe.ts shows it). */}
      {TABS.filter((t) => t.id === beside(-1) || t.id === beside(1)).map((t) => (
        <span key={t.id} className="beside" data-way={t.id === beside(1) ? 1 : -1} aria-hidden="true">
          <Icon name={t.icon} size={22} />
          {_(t.label)}
        </span>
      ))}
      <nav className="tabbar" aria-label="Main" hidden={settingUp}>
        {TABS.map((t) => (
          <button
            key={t.id}
            className={`${tab === t.id ? 'active' : ''}${tourOpen && tab === t.id ? ' tour-spot' : ''}`}
            tabIndex={tourOpen ? -1 : undefined}
            aria-current={tab === t.id ? 'page' : undefined}
            onClick={() => openTab(t.id)}
          >
            <span className="tab-icon">
              <Icon name={t.icon} size={22} />
              {badge[t.id] && <span className="tab-badge" />}
            </span>
            <span className="tab-label">{_(t.label)}</span>
          </button>
        ))}
      </nav>
      {tourOpen && plan && <Tour />}
      <FeedbackHost />
      <SyncBar />
      <Toasts />
    </div>
  )
}
