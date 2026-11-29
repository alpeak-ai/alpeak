import { useState } from 'react'
import { parseDecimal } from '../i18n'
import { Icon } from './ui/Icon'
import { t } from '@lingui/core/macro'
import { Trans } from '@lingui/react/macro'

/** The editor shape a trait value gets: friendly controls instead of raw JSON. */
type Shape = 'list' | 'number' | 'bool' | 'record' | 'text' | 'json'

function isPrimitive(x: unknown): x is string | number | boolean {
  return typeof x === 'string' || typeof x === 'number' || typeof x === 'boolean'
}

export function valueShape(v: unknown): Shape {
  if (Array.isArray(v)) return v.every((x) => typeof x === 'string' || typeof x === 'number') ? 'list' : 'json'
  if (typeof v === 'number') return 'number'
  if (typeof v === 'boolean') return 'bool'
  if (v && typeof v === 'object') return Object.values(v).every(isPrimitive) ? 'record' : 'json'
  return 'text'
}

function words(k: string): string {
  const t = k.replace(/[_:]/g, ' ').trim()
  return t.charAt(0).toUpperCase() + t.slice(1)
}

/** Is a draft worth saving? (empty text / unparsable JSON is not). */
export function draftValid(v: unknown): boolean {
  if (v === undefined) return false
  if (typeof v === 'string') return v.trim().length > 0
  if (typeof v === 'number') return Number.isFinite(v)
  return true
}

/**
 * Edit a trait value with controls matched to its type: chips for lists, a number field,
 * Yes/No for booleans, one labelled field per entry for flat objects (e.g. session length
 * per activity), a text field for strings. Only deeply nested values fall back to JSON.
 * Reports `undefined` while the draft is not valid.
 */
export function ValueEditor({ initial, onChange }: { initial: unknown; onChange: (v: unknown) => void }) {
  const shape = valueShape(initial)
  if (shape === 'list') return <ListEditor initial={(initial as Array<string | number>).map(String)} onChange={onChange} />
  if (shape === 'number') return <NumberEditor initial={initial as number} onChange={onChange} />
  if (shape === 'bool') return <BoolEditor initial={initial as boolean} onChange={onChange} />
  if (shape === 'record') return <RecordEditor initial={initial as Record<string, string | number | boolean>} onChange={onChange} />
  if (shape === 'text') return <TextEditor initial={String(initial ?? '')} onChange={onChange} />
  return <JsonEditor initial={initial} onChange={onChange} />
}

function ListEditor({ initial, onChange }: { initial: string[]; onChange: (v: unknown) => void }) {
  const [items, setItems] = useState(initial)
  const [draft, setDraft] = useState('')
  const update = (next: string[]) => {
    setItems(next)
    onChange(next)
  }
  const add = () => {
    const parts = draft.split(',').map((x) => x.trim()).filter(Boolean)
    const fresh = parts.filter((p) => !items.some((i) => i.toLowerCase() === p.toLowerCase()))
    if (fresh.length) update([...items, ...fresh])
    setDraft('')
  }
  return (
    <div className="field">
      <span><Trans>Values</Trans></span>
      <div className="tag-list">
        {items.map((it) => (
          <span className="tag-chip" key={it}>
            {it}
            <button type="button" aria-label={`Remove ${it}`} onClick={() => update(items.filter((x) => x !== it))}>
              <Icon name="close" size={14} />
            </button>
          </span>
        ))}
        {items.length === 0 && <span className="dim"><Trans>None</Trans></span>}
      </div>
      <div className="add-row">
        <input
          value={draft}
          placeholder={t`Add…`}
          onChange={(e) => setDraft(e.target.value)}
          onKeyDown={(e) => {
            if (e.key === 'Enter') {
              e.preventDefault()
              add()
            }
          }}
        />
        <button type="button" className="btn small" disabled={!draft.trim()} onClick={add}><Trans>Add</Trans></button>
      </div>
    </div>
  )
}

function NumberEditor({ initial, onChange }: { initial: number; onChange: (v: unknown) => void }) {
  const [val, setVal] = useState(String(initial))
  return (
    <label className="field">
      <span><Trans>Value</Trans></span>
      <input
        type="number"
        inputMode="decimal"
        value={val}
        onChange={(e) => {
          setVal(e.target.value)
          const n = Number(e.target.value)
          onChange(e.target.value.trim() && Number.isFinite(n) ? n : undefined)
        }}
      />
    </label>
  )
}

function BoolEditor({ initial, onChange }: { initial: boolean; onChange: (v: unknown) => void }) {
  const [val, setVal] = useState(initial)
  return (
    <div className="field">
      <span><Trans>Value</Trans></span>
      <div className="chips">
        {[true, false].map((b) => (
          <button type="button" key={String(b)} className={`chip wide ${val === b ? 'on' : ''}`} onClick={() => { setVal(b); onChange(b) }}>
            {b ? t`Yes` : t`No`}
          </button>
        ))}
      </div>
    </div>
  )
}

function RecordEditor({ initial, onChange }: { initial: Record<string, string | number | boolean>; onChange: (v: unknown) => void }) {
  const [vals, setVals] = useState<Record<string, string>>(
    Object.fromEntries(Object.entries(initial).map(([k, v]) => [k, String(v)])),
  )
  const set = (k: string, text: string) => {
    const next = { ...vals, [k]: text }
    setVals(next)
    const out: Record<string, unknown> = {}
    for (const [key, t] of Object.entries(next)) {
      const orig = initial[key]
      if (typeof orig === 'number') {
        const n = parseDecimal(t)
        if (!t.trim() || !Number.isFinite(n)) return onChange(undefined)
        out[key] = n
      } else if (typeof orig === 'boolean') {
        out[key] = t === 'true'
      } else {
        out[key] = t
      }
    }
    onChange(out)
  }
  return (
    <>
      {Object.keys(initial).map((k) => (
        <label className="field" key={k}>
          <span>{words(k)}</span>
          {typeof initial[k] === 'boolean' ? (
            <select value={vals[k]} onChange={(e) => set(k, e.target.value)}>
              <option value="true">{t`Yes`}</option>
              <option value="false">{t`No`}</option>
            </select>
          ) : (
            <input
              type={typeof initial[k] === 'number' ? 'number' : 'text'}
              inputMode={typeof initial[k] === 'number' ? 'decimal' : undefined}
              value={vals[k]}
              onChange={(e) => set(k, e.target.value)}
            />
          )}
        </label>
      ))}
    </>
  )
}

function TextEditor({ initial, onChange }: { initial: string; onChange: (v: unknown) => void }) {
  const [val, setVal] = useState(initial)
  const long = initial.length > 40
  return (
    <label className="field">
      <span><Trans>Value</Trans></span>
      {long ? (
        <textarea rows={3} value={val} onChange={(e) => { setVal(e.target.value); onChange(e.target.value) }} />
      ) : (
        <input value={val} onChange={(e) => { setVal(e.target.value); onChange(e.target.value) }} />
      )}
    </label>
  )
}

function JsonEditor({ initial, onChange }: { initial: unknown; onChange: (v: unknown) => void }) {
  const [val, setVal] = useState(JSON.stringify(initial, null, 2))
  return (
    <label className="field">
      <span><Trans>Value (advanced)</Trans></span>
      <textarea
        rows={6}
        value={val}
        onChange={(e) => {
          setVal(e.target.value)
          try {
            onChange(JSON.parse(e.target.value))
          } catch {
            onChange(undefined)
          }
        }}
      />
    </label>
  )
}
