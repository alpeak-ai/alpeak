import { useEffect, useMemo, useState } from 'react'
import { getHowTo } from '../api'
import type { Movement } from '../figure/skeleton'
import { useAsks } from '../lib/asks'
import { useFeature } from '../lib/features'
import { ctxFor, startOf } from '../lib/liveWorkout'
import { addDays, afterWorkout, allSessions, findSession, fmtDay, focusLabel, isOpen, isoDay, isRoutine, isRoutinePlan } from '../lib/plan'
import { useRoutine } from '../lib/routine'
import { hasWatchLink, readWatch, useWatchIdle, WATCH_FEATURE, watchFollows, watchPlan } from '../lib/watchLink'
import { weightStep } from '../lib/weights'
import { patchSession } from '../lib/sessionOps'
import type { ExerciseHowTo, Plan } from '../types'
import { useStore } from '../store'
import { forgetWorkout, LiveWorkout, savedWorkout } from './LiveWorkout'
import { RoutineStart } from './Routine'

/** The live workout, over any tab. Tucked away (its chevron) it stays running underneath, as a
 *  banner at the top (switch workout_banner) and for a watch that follows it; else it ends
 *  here, kept on this device for Resume. */
export function LiveHost() {
  const { plan, planLoaded, live, setLive, offline, backOnScreen, replacePlan } = useStore()
  const { routine, save, did } = useRoutine(isRoutinePlan(plan), plan?.version, offline, backOnScreen, replacePlan)
  /** A workout left halfway today: a watch may have gone on with it, so it picks up out of
   *  sight, as the app opens or once the watch speaks. */
  const pickUp = () => {
    const saved = savedWorkout()
    const session = plan && saved ? findSession(plan, saved.sessionId) : undefined
    if (!saved || !session || !isOpen(session) || (session.date !== isoDay() && isoDay(new Date(saved.startedAt)) !== isoDay())) return false
    setLive({ session, shown: false })
    return true
  }
  const idle = useFeature(WATCH_FEATURE) && !live && (!!plan || planLoaded)
  const { coming, onWatch } = useComing(plan, idle)
  useWatchIdle(idle, {
    ready: planLoaded, coming, onWatch, pickUp, forget: forgetWorkout,
    begin: (w, now) => {
      const session = plan ? findSession(plan, w) : undefined
      if (!plan || (!session && !planLoaded)) return null
      if (!session || !isOpen(session)) return false
      setLive({ session, shown: now })
      return true
    },
  })
  const banner = useFeature('workout_banner')
  // The app was closed on a workout: its banner is back as it opens. With a watch, useWatchIdle does it.
  const picksUp = banner && !live && !(idle && hasWatchLink())
  useEffect(() => { if (picksUp) pickUp() }, [picksUp, plan]) // eslint-disable-line react-hooks/exhaustive-deps
  // Logged or skipped from its card while tucked away: nothing is left to go back to.
  const planned = live && plan ? findSession(plan, live.session.id) : undefined
  const over = !!live && !live.shown && !!planned && !isOpen(planned)
  useEffect(() => { if (over) setLive(null) }, [over]) // eslint-disable-line react-hooks/exhaustive-deps
  if (!live) return null
  const { session, shown } = live
  if (isRoutine(session)) {
    return <RoutineStart state={routine} save={save} onClose={() => setLive(null)} did={(done) => {
      // Done shows right away, also before it could be sent.
      if (done.finished && plan) replacePlan(patchSession(plan, session.id, { status: 'done' }))
      return did(done)
    }} />
  }
  // The plan's own copy: a change the coach makes mid-workout reaches the live screen.
  return <LiveWorkout key={session.id} session={planned || session} hidden={!shown} banner={banner}
    onShow={() => setLive({ session, shown: true })}
    onClose={() => setLive((banner || watchFollows()) && savedWorkout(session.id) ? { session, shown: false } : null)} />
}

/** How many workouts a watch holds: the ones missed this past week and the coming ones. */
const COMING = 7

/** The coming workouts, ready for a watch (only for someone who uses one). */
function useComing(plan: Plan | null, idle: boolean) {
  const asks = useAsks()
  const readies = useFeature('pair_equipment')
  const [known, setKnown] = useState(() => readWatch() != null)
  const on = idle && (known || readWatch()) && hasWatchLink()
  const sessions = useMemo(() => on && plan ? allSessions(plan).filter((s) => isOpen(s) && !isRoutine(s) && s.date > addDays(isoDay(), -7)).slice(0, COMING) : [], [on, plan])
  const [figures, setFigures] = useState<Record<string, Movement> | null>(null)
  const [tips, setTips] = useState<Record<string, ExerciseHowTo | null>>({})
  const wanted = [...new Set(sessions.flatMap((s) => [...(s.warm_up?.steps ?? []), ...s.prescriptions].map((x) => x.exercise_id)))].filter((ex) => !(ex in tips)).join()
  useEffect(() => {
    if (!wanted) return
    let live = true
    void import('../figure/variants').then((m) => live && setFigures(m.FIGURES)).catch(() => {})
    void Promise.all(wanted.split(',').map((ex) => getHowTo(ex).then((h) => [ex, h] as const, () => [ex, null] as const)))
      .then((all) => { if (live) setTips((x) => ({ ...x, ...Object.fromEntries(all) })) })
    return () => { live = false }
  }, [wanted])
  // All of it or nothing: a watch lets go of what isn't in it.
  const coming = useMemo(() => !on || !plan ? { parts: {} } : wanted || (sessions.length > 0 && !figures) ? null : watchPlan(sessions.map((s) => {
    const { main } = afterWorkout(s)
    return { w: s.id, d: s.date, day: fmtDay(s.date), name: focusLabel(s.focus), start: startOf(plan, s, main, 0), ctx: ctxFor(plan, s, main, asks, readies) }
  }), weightStep, figures, tips), [on, wanted, sessions, plan, asks, readies, figures, tips])
  return { coming, onWatch: () => setKnown(true) }
}
