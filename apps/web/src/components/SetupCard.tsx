import { useMemo, useState } from 'react'
import type { OnboardingQuestion } from '../types'

/** What the setup card sends: each step's picked values, the dumbbells' weight, height and
 *  weight (as the body step's answer), and anything else they typed (read by the coach). */
export interface SetupAnswers {
  answers: Record<string, string[]>
  dumbbell_max_kg?: number
  note: string
}

const MULTI_ANY = 'any'
const OPTIONAL = new Set(['activity', 'body'])
const KG = [0.5, 100]

/** Every setup question on one card (first outside tester, 2026-11-29: eleven questions
 *  one message at a time felt long, and typed answers went astray). Each question is a
 *  row of chips; the kit is several kinds at once; one box at the end takes anything
 *  else. Done sends it all; nothing is lost if a box is left empty. */
export function SetupCard({ questions, busy, onDone }: {
  questions: OnboardingQuestion[]; busy: boolean; onDone: (a: SetupAnswers) => void
}) {
  const [picked, setPicked] = useState<Record<string, string[]>>(() =>
    Object.fromEntries(questions.map((q) => [q.step, q.preselected ?? []])))
  const [cm, setCm] = useState('')
  const [kg, setKg] = useState('')
  const [dbKg, setDbKg] = useState('')
  const [note, setNote] = useState('')

  const get = (step: string) => picked[step] ?? []
  const days = Number(get('days_per_week')[0] ?? 0)
  const num = (v: string) => (v.trim() ? Number(v.replace(',', '.')) : null)
  const heightCm = num(cm)
  const weightKg = num(kg)
  const bodyBad = (heightCm !== null && !(heightCm >= 120 && heightCm <= 230)) ||
    (weightKg !== null && !(weightKg >= 30 && weightKg <= 300))
  const dumbbells = get('kit').includes('dumbbells')
  const dbBad = dbKg.trim() !== '' && !((num(dbKg) ?? 0) >= KG[0] && (num(dbKg) ?? 0) <= KG[1])
  const needsNote = get('injuries')[0] === 'explain' || get('goal')[0] === 'other'

  /** What still needs an answer, by step (the optional ones never do). */
  const missing = useMemo(() => questions.filter((q) => {
    if (OPTIONAL.has(q.step)) return false
    const v = picked[q.step] ?? []
    if (!v.length) return true
    if (q.step === 'training_days' && !v.includes(MULTI_ANY) && days && v.length !== days) return true
    return false
  }).map((q) => q.step), [questions, picked, days])
  const ready = !missing.length && !bodyBad && !dbBad && (!needsNote || note.trim().length > 0)

  function choose(q: OnboardingQuestion, value: string) {
    setPicked((p) => {
      const cur = p[q.step] ?? []
      if (q.step === 'days_per_week') {
        // A new count: days picked for the old one no longer add up, so pick them again.
        const n = cur[0] === value ? 0 : Number(value)
        const td = p.training_days ?? []
        const keep = td.includes(MULTI_ANY) || td.length === n
        return { ...p, days_per_week: n ? [value] : [], training_days: keep ? td : [] }
      }
      if (!q.multi) return { ...p, [q.step]: cur[0] === value ? [] : [value] }
      if (value === MULTI_ANY) return { ...p, [q.step]: cur.includes(MULTI_ANY) ? [] : [MULTI_ANY] }
      if (q.step === 'kit' && value === 'none') return { ...p, kit: cur.includes('none') ? [] : ['none'] }
      const base = cur.filter((v) => v !== MULTI_ANY && !(q.step === 'kit' && v === 'none'))
      return { ...p, [q.step]: base.includes(value) ? base.filter((v) => v !== value) : [...base, value] }
    })
  }

  function done() {
    if (!ready || busy) return
    const answers: Record<string, string[]> = {}
    for (const q of questions) {
      const v = picked[q.step] ?? []
      if (!v.length) continue
      if (q.step === 'body' && v[0] === 'add') {
        const parts = [heightCm !== null ? `${heightCm} cm` : '', weightKg !== null ? `${weightKg} kg` : '']
          .filter(Boolean)
        if (parts.length) answers.body = [parts.join(', ')]
        continue
      }
      answers[q.step] = v
    }
    onDone({
      answers,
      dumbbell_max_kg: dumbbells && num(dbKg) !== null ? num(dbKg)! : undefined,
      note: note.trim(),
    })
  }

  return (
    <form className="diff setup-card" data-testid="setup-card" aria-label="Set up your training"
      onSubmit={(e) => { e.preventDefault(); done() }}>
      {questions.map((q) => {
        const v = get(q.step)
        return (
          <fieldset key={q.step} className="setup-q" data-step={q.step}>
            <legend>{q.text}{OPTIONAL.has(q.step) ? <span className="hint"> Optional</span> : null}</legend>
            <div className={`setup-chips${q.step === 'training_days' ? ' days' : ''}`} role="group" aria-label={q.text}>
              {q.choices.map((c) => (
                <button key={c.value} type="button"
                  className={`chip${q.step === 'training_days' ? '' : ' wide'}${v.includes(c.value) ? ' on' : ''}`}
                  aria-pressed={v.includes(c.value)} onClick={() => choose(q, c.value)}>
                  {c.label}
                </button>
              ))}
            </div>
            {q.step === 'training_days' && days > 0 && !v.includes(MULTI_ANY) && v.length > 0 && v.length !== days && (
              <p className="hint">Pick {days} days, or Any days.</p>
            )}
            {q.step === 'body' && v[0] === 'add' && (
              <div className="setup-row">
                <label className="unit-input"><input inputMode="decimal" aria-label="Height in cm" value={cm}
                  onChange={(e) => setCm(e.target.value.replace(/[^\d.,]/g, ''))} /><span>cm</span></label>
                <label className="unit-input"><input inputMode="decimal" aria-label="Weight in kg" value={kg}
                  onChange={(e) => setKg(e.target.value.replace(/[^\d.,]/g, ''))} /><span>kg</span></label>
                {bodyBad && <p className="error-text" role="alert">That looks off.</p>}
              </div>
            )}
            {q.step === 'kit' && dumbbells && (
              <div className="setup-row">
                <span className="hint">Heaviest dumbbell, if you know it</span>
                <label className="unit-input"><input inputMode="decimal" aria-label="Heaviest dumbbell in kg" value={dbKg}
                  onChange={(e) => setDbKg(e.target.value.replace(/[^\d.,]/g, ''))} /><span>kg</span></label>
                {dbBad && <p className="error-text" role="alert">That weight looks off.</p>}
              </div>
            )}
          </fieldset>
        )
      })}
      <fieldset className="setup-q">
        <legend>Anything else I should know?{needsNote ? '' : <span className="hint"> Optional</span>}</legend>
        <textarea className="setup-note" rows={3} maxLength={1000} aria-label="Anything else I should know?"
          placeholder={needsNote ? 'Tell me in your own words' : 'An injury, other sports you do, a health condition, what matters most…'}
          value={note} onChange={(e) => setNote(e.target.value)} />
      </fieldset>
      <button type="submit" className="btn primary block" disabled={!ready || busy}>Done</button>
      {!ready && <p className="hint">{missing.length ? 'Answer each question to finish.' : needsNote ? 'Tell me a little in the box above.' : ''}</p>}
    </form>
  )
}

/** A recap that an edit replaced: still drawn as a card, read-only, from its stored text
 *  ("- Goal: Lose fat"), so the thread doesn't show it as a raw list. */
export function PastRecap({ text }: { text: string }) {
  const rows = text.split('\n').map((l) => l.match(/^- ([^:]+): (.*)$/)).filter((m): m is RegExpMatchArray => !!m)
  if (!rows.length) return null
  return (
    <div className="diff recap past" data-testid="past-recap" aria-label="Earlier summary">
      <ul className="recap-items">
        {rows.map((m) => (
          <li key={m[1]}><span className="recap-item"><span className="recap-label">{m[1]}</span><span className="recap-value">{m[2]}</span></span></li>
        ))}
      </ul>
    </div>
  )
}
