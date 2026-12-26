/** The brisk walks on the plan, between the workouts (switch walks, rule cardio.walks.v1):
 *  today's in its own card, any of them in its sheet (done with the minutes really walked,
 *  moved, skipped), and the week's minutes against what it aims for. */
import { useState } from 'react'
import { useStore } from '../store'
import type { Activity, Actual, Plan, Session, Week } from '../types'
import { focusLabel, fmtDay, isoDay, walkMinutes, weekMoved } from '../lib/plan'
import { errMsg, moveSession, patchSession, saveLog } from '../lib/sessionOps'
import { setSessionStatus } from '../api'
import { DeleteActivitySheet, viaLine } from './Activities'
import { Icon } from './ui/Icon'
import { Sheet } from './ui/Sheet'
import { t } from '@lingui/core/macro'
import { Trans } from '@lingui/react/macro'

function useWalk() {
  const { plan, offline, replacePlan, reloadPlan, refreshPending, toast } = useStore()
  const save = async (change: Partial<Session>, s: Session, send: () => Promise<unknown>, said: string, undo?: () => void) => {
    if (!plan) return
    replacePlan(patchSession(plan, s.id, change))
    try {
      const r = await send()
      toast(r === 'queued' ? t`Saved offline, will sync` : said, 'ok', undo && { label: t`Undo`, run: undo })
    } catch (e) {
      toast(errMsg(e), 'error')
    }
    void refreshPending()
    void reloadPlan()
  }
  const status = (s: Session, to: 'planned' | 'skipped', said: string) =>
    save({ status: to }, s, () => setSessionStatus(plan!.id, s.id, to), said, to === 'skipped' ? () => status(s, 'planned', t`Undone`) : undefined)
  return {
    offline,
    done: (s: Session, minutes: number) => {
      const p = s.prescriptions[0]
      const entry = { prescription_id: p.id, sets: 1, reps: null, weight_kg: null, rpe: null, duration_seconds: minutes * 60 }
      const was = s.status === 'done'
      return save({ status: 'done', prescriptions: [{ ...p, actuals: [...p.actuals, { ...entry, source: 'manual', performed_at: null } as Actual] }] }, s,
        () => saveLog(plan!.id, s, [entry], offline), was ? t`Saved` : t`Walk done: ${minutes} min`,
        was || offline ? undefined : () => void status(s, 'planned', t`Undone`))
    },
    reopen: (s: Session) => status(s, 'planned', t`Back on your plan`),
    skip: (s: Session) => status(s, 'skipped', t`Walk skipped`),
    move: (s: Session, date: string) =>
      save({ date }, s, () => moveSession(plan!.id, s, date), date === isoDay() ? t`Moved to today` : t`Moved to ${fmtDay(date)}`),
  }
}

/** Today's walk, under the workout: one tap says it's done. */
export function WalkCard({ session: s, from, onOpen }: { session: Session; from?: Activity; onOpen: (s: Session) => void }) {
  const walk = useWalk()
  const done = s.status === 'done'
  const minutes = walkMinutes(s)
  return (
    <section className={`card upnext stretch${done ? ' done' : ''}`} data-testid="walk-card">
      <div className="upnext-row">
        <button className="upnext-main" onClick={() => onOpen(s)} aria-label={t`Walk details`}>
          <p className="hero-label">{done ? t`Done today` : t`Today`}</p>
          <h3 className="upnext-title">{done ? focusLabel(s.focus) : t`Brisk walk`}</h3>
          <p className="muted">{done ? from ? viaLine(from) : t`${minutes} min` : t`${minutes} min, fast enough to breathe harder but still talk`}</p>
        </button>
        <Icon name="chevron" size={18} />
      </div>
      {!done && (
        <div className="row-end upnext-actions">
          <button className="btn primary" onClick={() => void walk.done(s, minutes)}>{t({ context: 'walk card button', message: 'I did it' })}</button>
        </div>
      )}
    </section>
  )
}

/** One walk: how long, done or not, another day, or not this time. `from`: the phone's or
 *  watch's recording that filled it in. */
export function WalkSheet({ session: s, from, onClose }: { session: Session; from?: Activity; onClose: () => void }) {
  const walk = useWalk()
  const today = isoDay()
  const done = s.status === 'done'
  const ahead = s.date > today && !done
  const [minutes, setMinutes] = useState(walkMinutes(s))
  const [moving, setMoving] = useState(false)
  const [deleting, setDeleting] = useState(false)
  const [date, setDate] = useState(s.date > today ? s.date : today)
  const go = (what: Promise<unknown>) => { onClose(); void what }
  const why = s.why?.[0]?.text
  if (deleting && from) return <DeleteActivitySheet a={from} counted={s} onClose={onClose} />
  if (moving) {
    return (
      <Sheet title={t`Move walk`} onClose={onClose} footer={
        <button className="btn primary block" disabled={!date || date === s.date} onClick={() => go(walk.move(s, date))}><Trans>Move</Trans></button>
      }>
        <label className="field">
          <span><Trans>New date</Trans></span>
          <input type="date" value={date} min={today} onChange={(e) => setDate(e.target.value)} />
        </label>
      </Sheet>
    )
  }
  return (
    <Sheet title={`${focusLabel(s.focus)} · ${fmtDay(s.date)}`} onClose={onClose} footer={
      s.status === 'skipped'
        ? <button className="btn primary block" disabled={walk.offline} onClick={() => go(walk.reopen(s))}><Trans>Bring the walk back</Trans></button>
        : ahead
          ? <button className="btn primary block" disabled={walk.offline} onClick={() => go(walk.move(s, today))}><Trans>Move to today</Trans></button>
          : <button className="btn primary block" disabled={done && minutes === walkMinutes(s)} onClick={() => go(walk.done(s, minutes))}>
              {done ? t`Save` : t({ context: 'walk card button', message: 'I did it' })}
            </button>
    }>
      {done && from && <p className="muted">{viaLine(from)}</p>}
      {!done && <p className="muted">{ahead && <><b className="num">{t`${minutes} min`}</b> · </>}<Trans>Fast enough to breathe harder, but you can still talk.</Trans></p>}
      {!ahead && s.status !== 'skipped' && (
        <div className="live-steppers one walk-minutes">
          <div className="live-stepper">
            <label htmlFor="walk-min"><Trans>How many minutes did you walk?</Trans></label>
            <div>
              <button onClick={() => setMinutes((m) => Math.max(5, m - 5))} aria-label={t`Less`}>−</button>
              <input id="walk-min" inputMode="numeric" value={minutes || ''} onChange={(e) => setMinutes(Math.min(600, Number(e.target.value.replace(/\D/g, ''))))} />
              <button onClick={() => setMinutes((m) => Math.min(600, m + 5))} aria-label={t`More`}>+</button>
            </div>
          </div>
        </div>
      )}
      {!done && why && <p className="muted walk-why">{why}</p>}
      {!walk.offline && s.status !== 'skipped' && (
        <div className="link-row">
          {done
            ? <>
                <button className="why-link" onClick={() => go(walk.reopen(s))}><Trans>I didn't do it</Trans></button>
                {from && <button className="why-link" onClick={() => setDeleting(true)}>{t`Delete the recorded workout`}</button>}
              </>
            : <>
                <button className="why-link" onClick={() => setMoving(true)}>{t`Move to another day`}</button>
                <button className="why-link" onClick={() => go(walk.skip(s))}><Trans>Skip this walk</Trans></button>
              </>}
        </div>
      )}
    </Sheet>
  )
}

/** The week's minutes on foot, and of anything else that got them moving, against its aim. */
export function WalkWeek({ plan, week, activities, monday }: { plan: Plan; week?: Week; activities: Activity[]; monday: string }) {
  const aim = week?.walk_minutes
  if (!aim) return null
  const { minutes: did, other } = weekMoved(plan, activities, monday)
  if (monday > isoDay()) return <p className="walk-week"><span className="grow"><Trans>Walks</Trans></span><span className="muted num">{t`${aim} min`}</span></p>
  return (
    <div className="walk-week" data-testid="walk-week">
      <span className="grow">{other ? t`Walks and other activity` : t`Walks`}</span>
      <span className="muted num">{t`${did} of ${aim} min`}</span>
      <span className="walk-bar" aria-hidden="true"><span style={{ width: `${Math.min(100, (did / aim) * 100)}%` }} /></span>
    </div>
  )
}
