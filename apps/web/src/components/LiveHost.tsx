import { useEffect, useRef } from 'react'
import { useStore } from '../store'
import { findSession, focusLabel, isOpen, isoDay, todaySession } from '../lib/plan'
import { hasWatchLink, useWatchIdle, watchFollows } from '../lib/watchLink'
import { LiveWorkout, savedWorkout } from './LiveWorkout'

/** The live workout, over any tab. Tucked away (its chevron) it stays running underneath when
 *  a watch follows it, so the watch and the phone never part; else it ends here, kept on this
 *  device for Resume. */
export function LiveHost() {
  const { plan, planLoaded, live, setLive } = useStore()
  const today = plan ? todaySession(plan, isoDay()) : null
  /** Today's workout left halfway: a watch may have gone on with it, so it picks up out of
   *  sight, as the app opens or once the watch speaks. */
  const pickUp = () => {
    const id = savedWorkout()?.sessionId
    const session = plan && id ? findSession(plan, id) : undefined
    if (!session || !isOpen(session) || session.date !== isoDay()) return false
    setLive({ session, shown: false })
    return true
  }
  useEffect(() => { if (plan && !live && hasWatchLink()) pickUp() }, [!!plan]) // eslint-disable-line react-hooks/exhaustive-deps
  // Nothing in progress: a watch is told so, and can start today's workout.
  const ended = useRef(false)
  if (live) ended.current = true
  useWatchIdle(!live && (!!plan || planLoaded), {
    pickUp,
    today: today && isOpen(today) ? { w: today.id, name: focusLabel(today.focus) } : null,
    start: () => { if (today) setLive({ session: today, shown: true }) },
    tell: ended.current,
  })
  if (!live) return null
  const { session, shown } = live
  // The plan's own copy: a change the coach makes mid-workout reaches the live screen.
  return <LiveWorkout key={session.id} session={(plan && findSession(plan, session.id)) || session} hidden={!shown}
    onShow={() => setLive({ session, shown: true })}
    onClose={() => setLive(watchFollows() && savedWorkout(session.id) ? { session, shown: false } : null)} />
}
