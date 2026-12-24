import { useEffect, useMemo, useState, type ReactNode } from 'react'
import { plural, t } from '@lingui/core/macro'
import { Trans } from '@lingui/react/macro'
import { answerRoutine, routineLookBack, setUpRoutine, stopRoutine } from '../api'
import type { Movement } from '../figure/skeleton'
import { FigureThumb } from '../figure/Figure'
import { isoDay } from '../lib/plan'
import { unlockSound } from '../lib/cue'
import { dropRun, minutesOn, savedRun, steps, type RoutineRun } from '../lib/routine'
import { errMsg } from '../lib/sessionOps'
import { useStore } from '../store'
import type { Routine as State, RoutineDone, RoutineEase, RoutineFeel, RoutineItem, RoutineLimit, RoutinePickOption } from '../types'
import { HowToSheet } from './HowToSheet'
import { RoutinePlayer } from './RoutinePlayer'
import { dose, shownAs } from './routineItem'
import { Icon } from './ui/Icon'
import { Sheet } from './ui/Sheet'
import './routine.css'

/** The figures, loaded on demand like the how-to's, so the main bundle stays small. */
export function useFigures(): Record<string, Movement> | null {
  const [figures, setFigures] = useState<Record<string, Movement> | null>(null)
  useEffect(() => {
    let live = true
    import('../figure/variants').then((m) => live && setFigures(m.FIGURES)).catch(() => {})
    return () => { live = false }
  }, [])
  return figures
}

export function Thumb({ id, figures, item }: { id: string; figures: Record<string, Movement> | null; item?: RoutineItem }) {
  const full = figures?.[id]
  const gentle = item?.gentle
  const figure = useMemo(() => full && item ? shownAs(item, full) : full, [full, gentle]) // eslint-disable-line react-hooks/exhaustive-deps
  return <span className="wo-thumb">{figure ? <FigureThumb id={id} movement={figure} /> : figures && <Icon name="dumbbell" size={20} />}</span>
}

const easeWords = (): Record<RoutineEase, string> => ({
  hard: t({ context: 'how a daily thing goes', message: 'Hard' }),
  bit: t({ context: 'how a daily thing goes', message: 'A bit hard' }),
  fine: t({ context: 'how a daily thing goes', message: 'Fine' }),
})

function EaseRow({ title, was, value, onChange }: { title: string; /** What they said last time. */ was?: RoutineEase; value?: RoutineEase; onChange: (e: RoutineEase) => void }) {
  const words = easeWords()
  const before = was && words[was]
  return (
    <div className="routine-ease">
      <p>{title}{before && <small className="muted">{t`At the start: ${before}`}</small>}</p>
      <div className="seg" role="radiogroup" aria-label={title}>
        {(['hard', 'bit', 'fine'] as const).map((e) => (
          <button key={e} type="button" role="radio" aria-checked={value === e} className={value === e ? 'on' : ''} onClick={() => onChange(e)}>{words[e]}</button>
        ))}
      </div>
    </div>
  )
}

const LIMITS = (): [RoutineLimit, string][] => [
  ['no_floor', t`I can't get down on the floor`],
  ['seated', t`I exercise sitting down`],
  ['bones', t`I have osteoporosis or weak bones`],
  ['bendy', t`My joints bend further than most people's`],
  ['balance', t`I lose my balance easily`],
]

const MOST = 3

/** What it's for, how each thing goes today, what to plan around. Everything they told the
 *  app before is filled in. */
export function RoutineSetup({ state, figures, onSaved, onClose }: { state: State; figures: Record<string, Movement> | null; onSaved: (s: State) => void; onClose: () => void }) {
  const { toast, offline } = useStore()
  const [step, setStep] = useState(0)
  const [picked, setPicked] = useState<string[]>(state.known.picks)
  const [ease, setEase] = useState<Record<string, RoutineEase>>(() => Object.fromEntries(
    state.mine.map((m) => [m.id, m.answers[m.answers.length - 1]?.ease ?? m.start])))
  const [sore, setSore] = useState<string[]>(state.known.sore)
  const [limits, setLimits] = useState<RoutineLimit[]>(state.known.limits)
  const [more, setMore] = useState(() => state.picks.some((p) => !p.common && state.known.picks.includes(p.id)))
  const [busy, setBusy] = useState(false)

  const suits = (p: RoutinePickOption) => !(p.standing && limits.includes('seated')) && (!p.only || limits.includes(p.only))
  const offered = state.picks.filter(suits)
  // What's meant for them comes first; the rest waits under "Show more".
  const first = offered.filter((p) => p.common || p.only)
  const shown = more ? [...first, ...offered.filter((p) => !first.includes(p))] : first
  const mine = offered.filter((p) => picked.includes(p.id))
  const out = state.picks.filter((p) => picked.includes(p.id) && !suits(p))
  // How it goes is asked once, when it's picked; the four-week question follows it up.
  const asked = mine.filter((p) => !state.mine.some((m) => m.id === p.id))
  const toggle = <T,>(xs: T[], x: T) => xs.includes(x) ? xs.filter((y) => y !== x) : [...xs, x]

  async function save() {
    setBusy(true)
    try {
      onSaved(await setUpRoutine({
        day: isoDay(), sore, limits, minutes: state.known.minutes,
        picks: Object.fromEntries(mine.map((p) => [p.id, ease[p.id]])),
      }))
    } catch (e) {
      toast(errMsg(e), 'error')
    } finally {
      setBusy(false)
    }
  }

  const titles = [t`What would you like to do more easily?`, t`How is it today?`, t`Anything to plan around?`]
  const ready = [mine.length > 0, asked.every((p) => ease[p.id]), mine.length > 0 && !busy && !offline][step]
  const next = step === 2 && mine.length === 0
    ? <button className="btn primary block" onClick={() => setStep(0)}><Trans>Pick something else</Trans></button>
    : <button className="btn primary block" disabled={!ready} data-testid="routine-next" onClick={() => step < 2 ? setStep(step === 0 && !asked.length ? 2 : step + 1) : void save()}>
        {step < 2 ? <Trans>Next</Trans> : busy ? <Trans>Saving…</Trans> : <Trans>Show my routine</Trans>}
      </button>
  return (
    <Sheet key={step} title={titles[step]} onClose={onClose} onBack={step ? () => setStep(step === 2 && !asked.length ? 0 : step - 1) : undefined} footer={next}>
      {step === 0 && (
        <div data-testid="routine-picks">
          <p className="muted"><Trans>Pick up to three.</Trans></p>
          <div className="routine-picks">
            {shown.map((p) => {
              const on = picked.includes(p.id)
              return (
                <button key={p.id} type="button" className={`routine-pick${on ? ' on' : ''}`} aria-pressed={on} disabled={!on && mine.length >= MOST}
                  onClick={() => setPicked(toggle(picked.filter((x) => offered.some((o) => o.id === x)), p.id))}>
                  <Thumb id={p.figure} figures={figures} />
                  <span>{p.title}</span>
                  {on && <span className="routine-tick"><Icon name="check" size={16} /></span>}
                </button>
              )
            })}
          </div>
          {!more && shown.length < offered.length && <button className="btn ghost block" onClick={() => setMore(true)}><Trans>Show more</Trans></button>}
        </div>
      )}
      {step === 1 && asked.map((p) => <EaseRow key={p.id} title={p.title} value={ease[p.id]} onChange={(e) => setEase({ ...ease, [p.id]: e })} />)}
      {step === 2 && (
        <div data-testid="routine-around">
          <h3 className="routine-sub"><Trans>Often sore</Trans></h3>
          <Areas state={state} on={sore} onTap={(a) => setSore(toggle(sore, a))} />
          <h3 className="routine-sub"><Trans>Anything else</Trans></h3>
          <div className="routine-limits">
            {LIMITS().map(([id, label]) => (
              <button key={id} type="button" role="checkbox" aria-checked={limits.includes(id)} className={`routine-limit${limits.includes(id) ? ' on' : ''}`} onClick={() => setLimits(toggle(limits, id))}>
                <span className="grow">{label}</span>
                <span className="routine-box">{limits.includes(id) && <Icon name="check" size={16} />}</span>
              </button>
            ))}
          </div>
          {out.map((p) => { const { title } = p; return <p key={p.id} className="muted small-note" role="status">{t`Left out, because it's done standing: ${title}.`}</p> })}
        </div>
      )}
    </Sheet>
  )
}

function Areas({ state, on, onTap }: { state: State; on: string[]; onTap: (id: string) => void }) {
  const known = state.known.sore
  return (
    <div className="chip-wrap">
      {[...state.areas].sort((a, b) => Number(known.includes(b.id)) - Number(known.includes(a.id))).map((a) => (
        <button key={a.id} type="button" aria-pressed={on.includes(a.id)} className={`chip wide${on.includes(a.id) ? ' on' : ''}`} onClick={() => onTap(a.id)}>{a.name}</button>
      ))}
    </div>
  )
}

/** Good, stiff or sore, and where: today's routine follows it. */
function Feel({ state, onAnswer, busy }: { state: State; onAnswer: (feel: RoutineFeel, area: string | null) => void; busy: boolean }) {
  const today = state.today
  const [change, setChange] = useState(false)
  const [where, setWhere] = useState(false)
  if (!today) return null
  const area = state.areas.find((a) => a.id === today.area)?.name
  const words: Record<RoutineFeel, string> = {
    good: t({ context: 'how the body feels', message: 'Good' }),
    stiff: t({ context: 'how the body feels', message: 'Stiff' }),
    sore: state.known.sore.length
      ? t({ context: 'how the body feels', message: 'Sorer than usual' })
      : t({ context: 'how the body feels', message: 'Sore' }),
  }
  // Done for today: the only thing left to say is that something got sore, for the workout.
  if (today.finished && today.feel !== 'sore' && !change) {
    return <button className="link-btn routine-later" onClick={() => { setChange(true); setWhere(true) }}><Trans>Sore somewhere before your workout?</Trans></button>
  }
  if (today.feel && !change) {
    return (
      <p className="routine-felt muted">
        <span>{today.feel === 'good' ? t`Feeling good today` : today.feel === 'stiff' ? t`Feeling stiff today` : area ? t`Sore today: ${area}` : t`Sore today`}</span>
        <button className="link" onClick={() => { setChange(true); setWhere(false) }}><Trans>Change</Trans></button>
      </p>
    )
  }
  const answer = (feel: RoutineFeel, where: string | null) => { setChange(false); setWhere(false); onAnswer(feel, where) }
  return (
    <div className="routine-feel" data-testid="routine-feel">
      <p><Trans>How does your body feel today?</Trans></p>
      <div className="seg" role="group">
        {(['good', 'stiff', 'sore'] as const).map((f) => (
          <button key={f} type="button" disabled={busy} aria-pressed={f === 'sore' ? where : false} className={f === 'sore' && where ? 'on' : ''}
            onClick={() => f === 'sore' ? setWhere(true) : answer(f, null)}>{words[f]}</button>
        ))}
      </div>
      {where && <><p className="muted"><Trans>Where?</Trans></p><Areas state={state} on={[]} onTap={(a) => answer('sore', a)} /></>}
    </div>
  )
}

/** Everything in today's routine, each opening its how-to. */
function RoutineSheet({ items, title, figures, onClose, footer }: { items: RoutineItem[]; title: string; figures: Record<string, Movement> | null; onClose: () => void; footer?: ReactNode }) {
  const [howTo, setHowTo] = useState<RoutineItem | null>(null)
  if (howTo) return <HowToSheet exerciseId={howTo.exercise_id} name={howTo.name} as={(m) => shownAs(howTo, m)} onClose={onClose} onBack={() => setHowTo(null)}>{howTo.note && <p className="how-to-note">{howTo.note}</p>}</HowToSheet>
  return (
    <Sheet title={title} onClose={onClose} footer={footer}>
      <div className="routine-rows" data-testid="routine-rows">
        {items.map((i) => (
          <button key={i.exercise_id} className="routine-row" onClick={() => setHowTo(i)}>
            <Thumb id={i.exercise_id} figures={figures} item={i} />
            <span className="grow"><b>{i.name}</b><small className="muted">{[dose(i), i.note].filter(Boolean).join(' · ')}</small></span>
            <Icon name="chevron" size={18} />
          </button>
        ))}
      </div>
    </Sheet>
  )
}

/** Every four weeks: how each thing goes now, next to how it was. */
function LookBack({ state, onSaved, onChange, onClose }: { state: State; onSaved: (s: State) => void; onChange: () => void; onClose: () => void }) {
  const { toast } = useStore()
  const [ease, setEase] = useState<Record<string, RoutineEase>>({})
  const [busy, setBusy] = useState(false)
  const [after, setAfter] = useState(false)
  const words = easeWords()
  async function save() {
    setBusy(true)
    try { onSaved(await routineLookBack({ day: isoDay(), answers: ease })); setAfter(true) }
    catch (e) { toast(errMsg(e), 'error') }
    finally { setBusy(false) }
  }
  if (!after) {
    return (
      <Sheet title={t`How is it now?`} onClose={onClose}
        footer={<button className="btn primary block" disabled={busy || state.mine.some((m) => !ease[m.id])} onClick={() => void save()}><Trans>Compare with the start</Trans></button>}>
        {state.mine.map((m) => <EaseRow key={m.id} title={m.title} was={m.start} value={ease[m.id]} onChange={(e) => setEase({ ...ease, [m.id]: e })} />)}
      </Sheet>
    )
  }
  return (
    <Sheet title={t`Then and now`} onClose={onClose} footer={
      <div className="routine-two">
        <button className="btn secondary" onClick={onChange}><Trans>Change what it's for</Trans></button>
        <button className="btn primary" onClick={onClose}><Trans>Keep going</Trans></button>
      </div>}>
      <div data-testid="routine-then-now">
        {state.mine.map((m) => (
          <section key={m.id} className="routine-then">
            <h3>{m.title}</h3>
            <dl>
              <dt><Trans>At the start</Trans></dt><dd><b>{words[m.start]}</b><small className="muted">{m.first}</small></dd>
              <dt><Trans>Now</Trans></dt><dd><b>{words[ease[m.id]]}</b><small className="muted">{m.now}</small></dd>
            </dl>
          </section>
        ))}
      </div>
    </Sheet>
  )
}

/** ⋯ on the card: how long, what it's for, off. */
function RoutineMenu({ state, onSaved, onSetUp, onClose }: { state: State; onSaved: (s: State) => void; onSetUp: () => void; onClose: () => void }) {
  const { toast, offline } = useStore()
  const [busy, setBusy] = useState(false)
  const run = (ask: Promise<State>, then?: () => void) => {
    setBusy(true)
    ask.then((s) => { onSaved(s); then?.() }).catch((e) => toast(errMsg(e), 'error')).finally(() => setBusy(false))
  }
  const same = {
    day: isoDay(), sore: state.known.sore, limits: state.known.limits, minutes: state.known.minutes,
    picks: Object.fromEntries(state.mine.map((m) => [m.id, m.start])),
  }
  const minutes = (n: number) => run(setUpRoutine({ ...same, minutes: n }))
  return (
    <Sheet title={t`Your routine`} onClose={onClose}>
      <div className="routine-ease">
        <p><Trans>How long</Trans></p>
        <div className="seg" role="radiogroup" aria-label={t`How long`}>
          {[5, 8, 10].map((n) => <button key={n} role="radio" aria-checked={state.known.minutes === n} disabled={busy || offline} className={state.known.minutes === n ? 'on' : ''} onClick={() => minutes(n)}>{t`${n} min`}</button>)}
        </div>
      </div>
      <button className="btn secondary block" disabled={offline} onClick={onSetUp}><Trans>Change what it's for</Trans></button>
      {state.known.hidden > 0 && <button className="btn secondary block" disabled={busy || offline} onClick={() => run(setUpRoutine({ ...same, unhide: true }), onClose)}><Trans>Bring back the exercises I hid</Trans></button>}
      <button className="btn ghost block" disabled={busy || offline} onClick={() => run(stopRoutine(isoDay()), onClose)}><Trans>Turn off the routine</Trans></button>
    </Sheet>
  )
}

const HIDE_KEY = 'alpeak.routineLater'

/** Today's routine: how they feel, what's in it, Start. Without one yet, the offer. */
export function RoutineCard({ state, save: keep, did, workoutOpen, onEased }: {
  state: State; save: (s: State) => void; did: (d: RoutineDone) => Promise<void>
  /** Today has a workout still to do. */
  workoutOpen: boolean
  /** Today's workout was made easier too; null: it's back as it was. */
  onEased: (e: { note: string; version: number } | null) => void
}) {
  const { offline, toast, replacePlan } = useStore()
  const figures = useFigures()
  const [open, setOpen] = useState<'setup' | 'menu' | 'list' | 'back' | null>(null)
  /** The routine is another one now: what was left part-way counts for what it was. */
  const save = (next: State) => {
    keep(next)
    const left = dropRun()
    if (left) void did(left)
  }
  const [playing, setPlaying] = useState<RoutineRun | null>(null)
  const [busy, setBusy] = useState(false)
  const [later, setLater] = useState(() => { try { return !!localStorage.getItem(HIDE_KEY) } catch { return false } })
  const setup = open === 'setup' && <RoutineSetup state={state} figures={figures} onClose={() => setOpen(null)} onSaved={(s) => { save(s); setOpen(null) }} />

  const today = state.today
  if (!state.on || !today) {
    // Not now: one line stays, so it can still be found.
    if (later) {
      return (
        <section className="card compact flat" data-testid="routine-offer">
          <div className="readiness-done">
            <span className="grow"><Trans>Move more easily</Trans></span>
            <button className="btn small" disabled={offline} onClick={() => setOpen('setup')}><Trans>Set it up</Trans></button>
          </div>
          {setup}
        </section>
      )
    }
    return (
      <section className="card" data-testid="routine-offer">
        <h2 className="upnext-title"><Trans>Move more easily</Trans></h2>
        <p className="muted"><Trans>A few minutes a day, on top of your workouts, for the things you'd like to do more easily, such as reaching a high shelf or getting up from the floor.</Trans></p>
        <div className="row-end">
          <button className="btn secondary" onClick={() => { try { localStorage.setItem(HIDE_KEY, '1') } catch { /* this visit only */ } setLater(true) }}><Trans>Not now</Trans></button>
          <button className="btn primary" disabled={offline} onClick={() => setOpen('setup')}><Trans>Set it up</Trans></button>
        </div>
        {setup}
      </section>
    )
  }

  async function answer(feel: RoutineFeel, area: string | null) {
    setBusy(true)
    try {
      const next = await answerRoutine({ day: isoDay(), feel, area })
      save(next)
      // Put back as it was: the workout's own note goes too.
      if (next.plan) { replacePlan(next.plan); if (!next.note) onEased(null) }
      if (next.note && next.undo_version != null) {
        onEased({ note: next.note, version: next.undo_version })
      } else if (next.note) toast(next.note)
    } catch (e) {
      toast(errMsg(e), 'error')
    } finally {
      setBusy(false)
    }
  }

  // Before a workout the three-minute one leads; the full one is a tap away, and the other way round.
  const [lead, other] = today.strength_day ? [today.short, today.full] : [today.full, today.short]
  // Browsers only play sound once a tap allowed it.
  const play = (r: RoutineRun) => { unlockSound(); setPlaying(r) }
  const start = (built: typeof lead) => play({ day: today.day, short: built === today.short, items: built.items, at: 0, spent: 0, done: [], changed: {}, hidden: [] })
  const run = savedRun()
  const go = () => run ? play(run) : start(lead)
  const goWord = run ? t({ context: 'workout card button', message: 'Resume' }) : t({ context: 'workout card button', message: 'Start' })
  const asked = (built: typeof lead) => minutesOn(built, built === today.short ? 3 : state.known.minutes)
  const minutes = asked(lead), otherMinutes = asked(other)
  const daysNow = state.week.length
  /** Which of their things today works on: not all of them fit in a day. */
  const practised = state.mine.filter((m) => lead.items.some((i) => i.role === 'practise' && i.pick === m.id)).map((m) => m.title).join(', ')
  const eased = !state.hold && today.eased && workoutOpen && <p className="routine-changed"><Trans>Today's workout goes easier on it too.</Trans></p>
  const reached = state.mine.find((m) => m.reached)
  const week = daysNow > 0 && <p className="muted small-note" data-testid="routine-week">{plural(daysNow, { one: '# routine this week', other: '# routines this week' })}</p>
  return (
    <section className={`card routine${today.finished ? ' done' : ''}`} data-testid="routine-card">
      <div className="upnext-row">
        <div className="grow">
          <h2 className="upnext-title"><Trans>Today's routine</Trans></h2>
          <p className="muted">{today.finished ? t`Done · ${today.minutes} min` : workoutOpen ? t`${minutes} min, as you have a workout today` : t`${minutes} min`}</p>
        </div>
        <button className="icon-btn" onClick={() => setOpen('menu')} aria-label={t`Routine options`}><Icon name="more" /></button>
      </div>
      {state.hold && <p className="muted">{state.hold}</p>}
      {!state.hold && !offline && (!today.finished || workoutOpen) && <Feel state={state} busy={busy} onAnswer={(f, a) => void answer(f, a)} />}
      {!today.finished && !state.hold && (
        <>
          {lead.changed && <p className="routine-changed" role="status">{lead.changed}</p>}
          {eased}
          {practised && <p className="routine-for">{t`Today: ${practised}`}</p>}
          <button className="routine-strip" onClick={() => setOpen('list')} aria-label={t`See what's in it`}>
            {lead.items.slice(0, 4).map((i) => <Thumb key={i.exercise_id} id={i.exercise_id} figures={figures} item={i} />)}
            {lead.items.length > 4 && <span className="routine-plus">+{lead.items.length - 4}</span>}
            <Icon name="chevron" size={18} />
          </button>
          <button className="btn primary block" disabled={busy} data-testid="routine-start" onClick={go}>{goWord}</button>
          {!run && <button className="btn ghost block routine-other" disabled={busy} onClick={() => start(other)}>{t`${otherMinutes} minutes instead`}</button>}
        </>
      )}
      {state.look_back && !offline && (
        <button className="btn secondary block" data-testid="routine-look-back" onClick={() => setOpen('back')}><Trans>Four weeks in: how is it now?</Trans></button>
      )}
      {today.finished && eased}
      {today.finished && reached && (
        <button className="btn secondary block" disabled={offline} onClick={() => setOpen('setup')}>{t`“${reached.title}” goes easily now. Pick something new?`}</button>
      )}
      {week}
      {open === 'menu' && <RoutineMenu state={state} onSaved={save} onSetUp={() => setOpen('setup')} onClose={() => setOpen(null)} />}
      {open === 'list' && <RoutineSheet title={t`Today's routine`} items={run?.items ?? lead.items} figures={figures} onClose={() => setOpen(null)}
        footer={<button className="btn primary block" onClick={() => { setOpen(null); go() }}>{goWord}</button>} />}
      {open === 'back' && <LookBack state={state} onSaved={keep} onChange={() => setOpen('setup')} onClose={() => setOpen(null)} />}
      {setup}
      {playing && steps(playing.items).length > 0 && (
        <RoutinePlayer run={playing} figures={figures} days={daysNow} already={today.done} onDid={did} onClose={() => setPlaying(null)} />
      )}
    </section>
  )
}
