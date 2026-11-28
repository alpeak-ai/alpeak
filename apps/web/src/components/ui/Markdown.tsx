import type { ReactNode } from 'react'

/** Tiny, safe markdown subset for coach replies: paragraphs, - / 1. lists, **bold**, *italic*, `code`.
 *  Renders React nodes only (no innerHTML). */
function inline(text: string, keyBase: string): ReactNode[] {
  const out: ReactNode[] = []
  const re = /(\*\*[^*]+\*\*|`[^`]+`|\*[^*\s][^*]*\*|_[^_\s][^_]*_)/g
  let last = 0
  let m: RegExpExecArray | null
  let i = 0
  while ((m = re.exec(text))) {
    if (m.index > last) out.push(text.slice(last, m.index))
    const t = m[0]
    const k = `${keyBase}-${i++}`
    if (t.startsWith('**')) out.push(<strong key={k}>{t.slice(2, -2)}</strong>)
    else if (t.startsWith('`')) out.push(<code key={k}>{t.slice(1, -1)}</code>)
    else out.push(<em key={k}>{t.slice(1, -1)}</em>)
    last = m.index + t.length
  }
  if (last < text.length) out.push(text.slice(last))
  return out
}

export function Markdown({ text }: { text: string }) {
  const blocks: ReactNode[] = []
  const lines = text.replace(/\r\n/g, '\n').split('\n')
  let i = 0
  let b = 0
  while (i < lines.length) {
    const line = lines[i]
    if (!line.trim()) { i++; continue }
    const ul = /^\s*[-*•]\s+/
    const ol = /^\s*\d+[.)]\s+/
    const h = /^#{1,4}\s+/
    if (ul.test(line) || ol.test(line)) {
      const ordered = ol.test(line)
      const re = ordered ? ol : ul
      const items: ReactNode[] = []
      while (i < lines.length && re.test(lines[i])) {
        items.push(<li key={i}>{inline(lines[i].replace(re, ''), `l${i}`)}</li>)
        i++
      }
      blocks.push(ordered ? <ol key={b++}>{items}</ol> : <ul key={b++}>{items}</ul>)
      continue
    }
    if (h.test(line)) {
      blocks.push(<p key={b++} className="md-h">{inline(line.replace(h, ''), `h${i}`)}</p>)
      i++
      continue
    }
    const para: string[] = []
    while (i < lines.length && lines[i].trim() && !ul.test(lines[i]) && !ol.test(lines[i]) && !h.test(lines[i])) {
      para.push(lines[i])
      i++
    }
    blocks.push(<p key={b++}>{inline(para.join(' '), `p${i}`)}</p>)
  }
  return <div className="md">{blocks}</div>
}
