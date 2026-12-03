// Knowledge view: routes, a safe markdown reader, front matter, a line diff (docs/knowledge-view.md).
// Pure functions only (no React, no catalog import), so `node --test frontend/tests/` can pin them without a browser.
// The words come from the catalog (`knowledge.*`); the view passes these keys to t().

export type KnowledgeKind = 'memory' | 'lesson' | 'handover' | 'project' | 'note'
/** Same list and order as `KINDS` in backend/firm/knowledge.py (a test compares them). */
export const KINDS: KnowledgeKind[] = ['memory', 'lesson', 'handover', 'project', 'note']
export const KIND_FOLDER: Record<KnowledgeKind, string> = { memory: 'memory', lesson: 'lessons', handover: 'handover', project: 'projects', note: 'notes' }
export const isKind = (s: string | null | undefined): s is KnowledgeKind => !!s && (KINDS as string[]).includes(s)
/** Catalog key of a kind; an unknown kind shows "notes", never a raw id. */
const KIND_KEYS = 'knowledge.kind'
export const kindKey = (k: string): string => `${KIND_KEYS}.${isKind(k) ? k : 'note'}`

export const MAX_BYTES = 1000000

// ---------------------------------------------------------------- routes (#/knowledge/...)

export type KnowledgePage =
  | { page: 'list' }
  | { page: 'doc'; path: string }
  | { page: 'edit'; path: string }
  | { page: 'history'; path: string }
  | { page: 'new'; kind: KnowledgeKind }
  | { page: 'index'; kind: KnowledgeKind | null }

export const knowledgeHash = (): string => '#/knowledge'
const enc = (path: string) => path.split('/').map(encodeURIComponent).join('/')
export const docHash = (path: string): string => `#/knowledge/doc/${enc(path)}`
export const editHash = (path: string): string => `#/knowledge/edit/${enc(path)}`
export const historyHash = (path: string): string => `#/knowledge/history/${enc(path)}`
export const newHash = (kind: KnowledgeKind = 'note'): string => `#/knowledge/new/${kind}`
export const indexHash = (kind: KnowledgeKind | null = null): string => (kind ? `#/knowledge/index/${kind}` : '#/knowledge/index')

/** A document path as the store accepts it: `<folder>/<...>.md`, no `..`, no hidden part, no backslash. */
export function validDocPath(p: string): boolean {
  if (!p || p.length > 400 || p.startsWith('/') || /[\\:*?"<>|\u0000-\u001f]/.test(p)) return false
  const parts = p.split('/')
  if (parts.length < 2 || parts.length > 8) return false
  if (parts.some((x) => x === '' || x === '.' || x === '..' || x.startsWith('.'))) return false
  if (!(Object.values(KIND_FOLDER) as string[]).includes(parts[0])) return false
  const last = parts[parts.length - 1]
  return last.toLowerCase().endsWith('.md') && last.length >= 4 && last !== 'INDEX.md'
}

/** The page named by the sub path of `#/knowledge/...`; anything unknown falls back to the list (never a crash). */
export function knowledgePage(sub: string[]): KnowledgePage {
  const [head, ...rest] = sub
  if (head === 'doc' || head === 'edit' || head === 'history') {
    const path = rest.join('/')
    return validDocPath(path) ? { page: head, path } : { page: 'list' }
  }
  if (head === 'new' && rest.length <= 1) return { page: 'new', kind: isKind(rest[0]) ? rest[0] : 'note' }
  if (head === 'index' && rest.length <= 1) return { page: 'index', kind: isKind(rest[0]) ? rest[0] : null }
  return { page: 'list' }
}

/** Phone: list or sheet, one at a time. The list shows alone only on the plain list page. */
export const hasSelection = (p: KnowledgePage): boolean => p.page !== 'list'

// ---------------------------------------------------------------- rights

/** Guests have no access to knowledge, members read, admins write (the API enforces it; this only shapes the page). */
export type Role = 'guest' | 'member' | 'admin' | string
export const canRead = (role: Role): boolean => role === 'member' || role === 'admin'
export const canWrite = (role: Role): boolean => role === 'admin'

// ---------------------------------------------------------------- search snippets

/** The backend marks hits with `**`; split into parts so the view can draw them as <mark> without any markup string. */
export function snippetParts(s: string): { text: string; hit: boolean }[] {
  const out: { text: string; hit: boolean }[] = []
  s.split('**').forEach((chunk, i) => { if (chunk) out.push({ text: chunk, hit: i % 2 === 1 }) })
  return out
}

export const fmtBytes = (n: number): string => (n < 1024 ? `${n} B` : n < 1048576 ? `${(n / 1024).toFixed(1)} KB` : `${(n / 1048576).toFixed(1)} MB`)

// ---------------------------------------------------------------- links

export type LinkTarget =
  | { kind: 'doc'; path: string; hash: string }
  | { kind: 'index'; hash: string }
  | { kind: 'external'; url: string }
  | { kind: 'none' }

/** Scheme check on a copy without whitespace and control characters (browsers ignore them inside a scheme). */
function schemeOf(href: string): string | null {
  const flat = href.replace(/[\u0000-\u0020\u007f-\u009f\u200b-\u200f\u2028\u2029\ufeff]/g, '')
  const m = flat.match(/^([A-Za-z][A-Za-z0-9+.-]*):/)
  return m ? m[1].toLowerCase() : null
}

/** `a/b/../c.md` against a base document path; null when it leaves the store. */
export function resolveRel(base: string, href: string): string | null {
  const dir = base.includes('/') ? base.slice(0, base.lastIndexOf('/')).split('/') : []
  const out = [...dir]
  for (const part of href.split('/')) {
    if (part === '' || part === '.') continue
    if (part === '..') { if (!out.length) return null; out.pop() } else out.push(part)
  }
  return out.join('/')
}

/**
 * Where a markdown link may go. Allowed: http, https and mailto; a relative link to a markdown file of the store (also
 * the generated indexes). Everything else (`javascript:`, `data:`, `vbscript:`, `file:`, `//host`, a link out of the
 * store, an empty link) is neutralised to `none` and shown as plain text.
 */
export function linkTarget(href: string, base = ''): LinkTarget {
  const raw = String(href || '').trim()
  if (!raw) return { kind: 'none' }
  const scheme = schemeOf(raw)
  if (scheme) {
    if (scheme === 'http' || scheme === 'https') {
      try { const u = new URL(raw); return u.protocol === 'http:' || u.protocol === 'https:' ? { kind: 'external', url: u.href } : { kind: 'none' } } catch { return { kind: 'none' } }
    }
    if (scheme === 'mailto') return /^mailto:[^\s<>"']+$/i.test(raw) ? { kind: 'external', url: raw } : { kind: 'none' }
    return { kind: 'none' }
  }
  if (raw.startsWith('//') || raw.startsWith('\\') || raw.startsWith('#') || /[\\\u0000-\u001f]/.test(raw)) return { kind: 'none' }
  let rel = raw.split('#')[0].split('?')[0]
  try { rel = decodeURIComponent(rel) } catch { return { kind: 'none' } }
  const path = resolveRel(base, rel)
  if (!path || !path.toLowerCase().endsWith('.md')) return { kind: 'none' }
  if (path === 'INDEX.md') return { kind: 'index', hash: indexHash(null) }
  const parts = path.split('/')
  if (parts.length === 2 && parts[1] === 'INDEX.md') {
    const kind = KINDS.find((k) => KIND_FOLDER[k] === parts[0])
    return kind ? { kind: 'index', hash: indexHash(kind) } : { kind: 'none' }
  }
  return validDocPath(path) ? { kind: 'doc', path, hash: docHash(path) } : { kind: 'none' }
}

export type DocLink = { style?: string; target: string; path: string | null; title?: string; found?: boolean }

/** `[[name]]` to a target by the resolved links the server sends with the document. */
export function wikiTarget(target: string, links: DocLink[]): LinkTarget {
  const hit = links.find((l) => l.target === target && l.path)
  return hit && hit.path && validDocPath(hit.path) ? { kind: 'doc', path: hit.path, hash: docHash(hit.path) } : { kind: 'none' }
}

// ---------------------------------------------------------------- markdown (a small, safe subset; never HTML)

export type Inline =
  | { t: 'text'; text: string }
  | { t: 'code'; text: string }
  | { t: 'strong'; children: Inline[] }
  | { t: 'em'; children: Inline[] }
  | { t: 'link'; href: string; children: Inline[] }
  | { t: 'wiki'; target: string; label: string }
  | { t: 'br' }

export type Block =
  | { t: 'heading'; level: number; children: Inline[] }
  | { t: 'para'; children: Inline[] }
  | { t: 'list'; ordered: boolean; items: Inline[][] }
  | { t: 'quote'; lines: Inline[][] }
  | { t: 'code'; lang: string; text: string }
  | { t: 'table'; head: Inline[][]; rows: Inline[][][] }
  | { t: 'hr' }

const MAX_INLINE_DEPTH = 4
/** One line is read up to this length as markdown, the rest is plain text: bounds the work on a hostile document. */
const MAX_INLINE = 4000
/** How far a link label or a code span may reach. */
const LOOKAHEAD = 2000

/** Inline markdown: `code`, **strong**, *em*, [label](href), [[wiki|label]]. Images become their alt text. Raw HTML stays text. */
export function parseInline(src: string, depth = 0): Inline[] {
  if (src.length > MAX_INLINE) return [...parseInline(src.slice(0, MAX_INLINE), depth), { t: 'text', text: src.slice(MAX_INLINE) }]
  const out: Inline[] = []
  let buf = ''
  const flush = () => { if (buf) { out.push({ t: 'text', text: buf }); buf = '' } }
  let i = 0
  while (i < src.length) {
    const c = src[i]
    if (c === '\\' && i + 1 < src.length && /[\\`*_{}[\]()#+\-.!|<>~]/.test(src[i + 1])) { buf += src[i + 1]; i += 2; continue }
    if (c === '`') {
      let n = 1
      while (src[i + n] === '`') n++
      const fence = '`'.repeat(n)
      const end = src.indexOf(fence, i + n)
      if (end > i + n - 1 && end !== -1) { flush(); out.push({ t: 'code', text: src.slice(i + n, end).replace(/^ (.*) $/, '$1') }); i = end + n; continue }
    }
    if (c === '[' && src[i + 1] === '[') {
      const end = src.indexOf(']]', i + 2)
      const inner = end > 0 ? src.slice(i + 2, end) : ''
      if (end > 0 && inner && !/[\n[\]]/.test(inner)) {
        const [targetPart, label] = inner.split('|')
        const target = targetPart.split('#')[0].trim()
        if (target) { flush(); out.push({ t: 'wiki', target, label: (label ?? targetPart).trim() || target }); i = end + 2; continue }
      }
    }
    if ((c === '[' || (c === '!' && src[i + 1] === '[')) && depth < MAX_INLINE_DEPTH) {
      const image = c === '!'
      const start = i + (image ? 1 : 0)
      let d = 0, j = start
      for (; j < Math.min(src.length, start + LOOKAHEAD); j++) {
        if (src[j] === '\\') { j++; continue }
        if (src[j] === '[') d++
        else if (src[j] === ']' && --d === 0) break
      }
      if (src[j] === ']' && src[j + 1] === '(') {
        const m = src.slice(j + 2).match(/^\s*(?:<([^>\n]*)>|([^)\s]*))(?:\s+"[^"\n]*")?\s*\)/)
        if (m) {
          flush()
          const label = src.slice(start + 1, j)
          const href = m[1] ?? m[2] ?? ''
          if (image) out.push({ t: 'text', text: label || href })
          else out.push({ t: 'link', href, children: parseInline(label, depth + 1) })
          i = j + 2 + m[0].length
          continue
        }
      }
    }
    if ((c === '*' || c === '_') && src[i + 1] === c && depth < MAX_INLINE_DEPTH) {
      const end = src.indexOf(c + c, i + 2)
      if (end > i + 2 && !/^\s/.test(src[i + 2]) && (c === '*' || !/\w/.test(src[i - 1] ?? ' '))) {
        flush(); out.push({ t: 'strong', children: parseInline(src.slice(i + 2, end), depth + 1) }); i = end + 2; continue
      }
    }
    if ((c === '*' || c === '_') && depth < MAX_INLINE_DEPTH && !/\s/.test(src[i + 1] ?? ' ') && (c === '*' || !/\w/.test(src[i - 1] ?? ' '))) {
      const end = src.indexOf(c, i + 1)
      if (end > i + 1 && !/\s/.test(src[end - 1]) && src[end + 1] !== c) {
        flush(); out.push({ t: 'em', children: parseInline(src.slice(i + 1, end), depth + 1) }); i = end + 1; continue
      }
    }
    if (c === ' ' && src[i + 1] === ' ' && i + 2 === src.length) { i += 2; continue }
    buf += c
    i++
  }
  flush()
  return out
}

const splitRow = (line: string): string[] => {
  const s = line.trim().replace(/^\|/, '').replace(/\|$/, '')
  const cells: string[] = []
  let cur = ''
  for (let i = 0; i < s.length; i++) {
    if (s[i] === '\\' && s[i + 1] === '|') { cur += '|'; i++ } else if (s[i] === '|') { cells.push(cur.trim()); cur = '' } else cur += s[i]
  }
  cells.push(cur.trim())
  return cells
}
const isTableSep = (line: string) => /^\s*\|?\s*:?-{1,}:?\s*(\|\s*:?-{1,}:?\s*)*\|?\s*$/.test(line) && line.includes('-') && line.includes('|')

/** Block markdown: headings, paragraphs, lists, quotes, fenced code, tables, rules. */
export function parseMarkdown(text: string): Block[] {
  const lines = text.replace(/\r\n?/g, '\n').split('\n')
  const out: Block[] = []
  let i = 0
  while (i < lines.length) {
    const line = lines[i]
    if (!line.trim()) { i++; continue }
    const fence = line.match(/^\s*(```+|~~~+)\s*([\w+-]*)/)
    if (fence) {
      const mark = fence[1]
      const body: string[] = []
      i++
      const closer = new RegExp(`^\\s*${mark[0]}{${mark.length},}\\s*$`)
      while (i < lines.length && !closer.test(lines[i])) body.push(lines[i++])
      i++
      out.push({ t: 'code', lang: fence[2] || '', text: body.join('\n') })
      continue
    }
    const h = line.match(/^(#{1,6})\s+(.*?)\s*#*\s*$/)
    if (h) { out.push({ t: 'heading', level: h[1].length, children: parseInline(h[2]) }); i++; continue }
    if (/^\s*([-*_])(\s*\1){2,}\s*$/.test(line)) { out.push({ t: 'hr' }); i++; continue }
    if (/^\s*<!--/.test(line)) { while (i < lines.length && !lines[i].includes('-->')) i++; i++; continue }   // comments (the generated marker) are not shown
    if (line.includes('|') && i + 1 < lines.length && isTableSep(lines[i + 1])) {
      const head = splitRow(line).map((c) => parseInline(c))
      const rows: Inline[][][] = []
      i += 2
      while (i < lines.length && lines[i].trim() && lines[i].includes('|')) rows.push(splitRow(lines[i++]).map((c) => parseInline(c)))
      out.push({ t: 'table', head, rows })
      continue
    }
    if (/^\s*>/.test(line)) {
      const q: Inline[][] = []
      while (i < lines.length && /^\s*>/.test(lines[i])) q.push(parseInline(lines[i++].replace(/^\s*>\s?/, '')))
      out.push({ t: 'quote', lines: q })
      continue
    }
    const li = line.match(/^\s*([-*+]|\d+[.)])\s+(.*)$/)
    if (li) {
      const ordered = /\d/.test(li[1])
      const items: Inline[][] = []
      while (i < lines.length) {
        const m = lines[i].match(/^\s*([-*+]|\d+[.)])\s+(.*)$/)
        if (m && /\d/.test(m[1]) === ordered) { items.push(parseInline(m[2])); i++ } else if (m) break
        else if (/^\s{2,}\S/.test(lines[i]) && items.length) { items[items.length - 1].push({ t: 'text', text: ' ' }, ...parseInline(lines[i].trim())); i++ } else break
      }
      out.push({ t: 'list', ordered, items })
      continue
    }
    const para: Inline[] = []
    while (i < lines.length && lines[i].trim() && !/^\s*(#{1,6}\s|```|~~~|>|([-*+]|\d+[.)])\s)/.test(lines[i]) && !/^\s*([-*_])(\s*\1){2,}\s*$/.test(lines[i])) {
      if (para.length) para.push({ t: 'text', text: ' ' })
      para.push(...parseInline(lines[i].replace(/\s+$/, '')))
      i++
    }
    if (para.length) out.push({ t: 'para', children: para })
    else i++
  }
  return out
}

// ---------------------------------------------------------------- front matter as a form

export type FrontForm = { name: string; description: string; type: string }
export type Doc = FrontForm & { hasFront: boolean; body: string; front: string[]; open: string; close: string }

const unq = (v: string): string => {
  const s = v.trim()
  if (s.length >= 2 && s[0] === s[s.length - 1] && (s[0] === '"' || s[0] === "'")) {
    const inner = s.slice(1, -1)
    return s[0] === '"' ? inner.replace(/\\"/g, '"').replace(/\\\\/g, '\\') : inner.replace(/''/g, "'")
  }
  return s
}
/** A value as the store's reader gets it back unchanged (double quotes only when the plain form would not survive). */
export function quoteValue(v: string): string {
  const one = v.replace(/\s*\n\s*/g, ' ').trim()
  if (one === '' || /^[\s"'#&*!|>%@`\-?:[\]{},]/.test(one) || /: |\s#|\s$/.test(one) || one !== v.trim()) {
    return '"' + one.replace(/\\/g, '\\\\').replace(/"/g, '\\"') + '"'
  }
  return one
}

function frontEnd(lines: string[]): number {
  if (lines[0] !== '---' && lines[0] !== '---\r') return -1
  for (let i = 1; i < Math.min(lines.length, 300); i++) if (lines[i].trim() === '---') return i
  return -1
}

/** The front matter fields and the body of a document text. Unknown front matter lines are kept for `composeDoc`. */
export function parseDoc(text: string): Doc {
  const lines = text.split('\n')
  const end = frontEnd(lines)
  if (end < 0) return { name: '', description: '', type: '', hasFront: false, body: text, front: [], open: '---', close: '---' }
  const front = lines.slice(1, end)
  const doc: Doc = { name: '', description: '', type: '', hasFront: true, front, body: lines.slice(end + 1).join('\n'), open: lines[0], close: lines[end] }
  let parent: string | null = null
  for (const raw of front) {
    const m = raw.replace(/\r$/, '').match(/^(\s*)([A-Za-z0-9_.-]+):\s*(.*)$/)
    if (!m) continue
    const [, indent, key, val] = m
    if (!indent) {
      parent = val.trim() === '' ? key : null
      if (key === 'name') doc.name = unq(val)
      else if (key === 'description') doc.description = unq(val)
      else if (key === 'type') doc.type = unq(val)
    } else if (parent === 'metadata' && key === 'type') doc.type = unq(val)
  }
  return doc
}

/**
 * The whole text again from the form fields and the body. Lines the form does not know stay as they are, a field that did
 * not change keeps its original line, so an untouched document is saved byte for byte.
 */
export function composeDoc(orig: Doc, form: FrontForm, body: string): string {
  const same = form.name === orig.name && form.description === orig.description && form.type === orig.type
  const wants = form.name.trim() || form.description.trim() || form.type.trim()
  if (!orig.hasFront && !wants) return body
  let front = [...orig.front]
  if (!orig.hasFront) {
    front = []
    if (form.name.trim()) front.push(`name: ${quoteValue(form.name)}`)
    if (form.description.trim()) front.push(`description: ${quoteValue(form.description)}`)
    if (form.type.trim()) front.push('metadata:', `  type: ${quoteValue(form.type)}`)
  } else if (!same) {
    const setTop = (key: 'name' | 'description', val: string, was: string) => {
      if (val === was) return
      const at = front.findIndex((l) => new RegExp(`^${key}:`).test(l))
      if (at >= 0) { if (val.trim()) front[at] = `${key}: ${quoteValue(val)}`; else front.splice(at, 1); return }
      if (!val.trim()) return
      const after = key === 'description' ? front.findIndex((l) => /^name:/.test(l)) + 1 : 0
      front.splice(after, 0, `${key}: ${quoteValue(val)}`)
    }
    setTop('name', form.name, orig.name)
    setTop('description', form.description, orig.description)
    if (form.type !== orig.type) {
      const nested = front.findIndex((l, i) => /^\s+type:/.test(l) && front.slice(0, i).reverse().find((x) => /^\S/.test(x))?.startsWith('metadata:'))
      const top = front.findIndex((l) => /^type:/.test(l))
      const val = quoteValue(form.type)
      if (nested >= 0) { if (form.type.trim()) front[nested] = `  type: ${val}`; else front.splice(nested, 1) } else if (top >= 0) { if (form.type.trim()) front[top] = `type: ${val}`; else front.splice(top, 1) } else if (form.type.trim()) {
        const meta = front.findIndex((l) => /^metadata:\s*$/.test(l))
        if (meta >= 0) front.splice(meta + 1, 0, `  type: ${val}`)
        else front.push('metadata:', `  type: ${val}`)
      }
    }
  }
  return [orig.open, ...front, orig.close].join('\n') + '\n' + body
}

// ---------------------------------------------------------------- line diff between two revisions

export type DiffLine = { op: 'eq' | 'add' | 'del'; text: string }
const DIFF_CELLS = 4000000

/** A line diff (longest common subsequence). Very large pairs fall back to the changed middle part as one block. */
export function lineDiff(a: string, b: string): DiffLine[] {
  const x = a.split('\n'), y = b.split('\n')
  let s = 0
  while (s < x.length && s < y.length && x[s] === y[s]) s++
  let e = 0
  while (e < x.length - s && e < y.length - s && x[x.length - 1 - e] === y[y.length - 1 - e]) e++
  const mx = x.slice(s, x.length - e), my = y.slice(s, y.length - e)
  const out: DiffLine[] = x.slice(0, s).map((text) => ({ op: 'eq' as const, text }))
  if (mx.length * my.length > DIFF_CELLS) {
    mx.forEach((text) => out.push({ op: 'del', text }))
    my.forEach((text) => out.push({ op: 'add', text }))
  } else {
    const n = mx.length, m = my.length
    const w = m + 1
    const L = new Uint32Array((n + 1) * w)
    for (let i = n - 1; i >= 0; i--) for (let j = m - 1; j >= 0; j--) L[i * w + j] = mx[i] === my[j] ? L[(i + 1) * w + j + 1] + 1 : Math.max(L[(i + 1) * w + j], L[i * w + j + 1])
    let i = 0, j = 0
    while (i < n && j < m) {
      if (mx[i] === my[j]) { out.push({ op: 'eq', text: mx[i] }); i++; j++ } else if (L[(i + 1) * w + j] >= L[i * w + j + 1]) out.push({ op: 'del', text: mx[i++] })
      else out.push({ op: 'add', text: my[j++] })
    }
    while (i < n) out.push({ op: 'del', text: mx[i++] })
    while (j < m) out.push({ op: 'add', text: my[j++] })
  }
  x.slice(x.length - e).forEach((text) => out.push({ op: 'eq', text }))
  return out
}

export const diffStats = (d: DiffLine[]): { added: number; removed: number } => ({
  added: d.filter((l) => l.op === 'add').length, removed: d.filter((l) => l.op === 'del').length,
})

/** Unchanged runs longer than `keep * 2 + 1` collapse to one marker row so a long document stays readable. */
export type DiffRow = DiffLine | { op: 'skip'; count: number }
export function collapseDiff(d: DiffLine[], keep = 3): DiffRow[] {
  const out: DiffRow[] = []
  let i = 0
  while (i < d.length) {
    if (d[i].op !== 'eq') { out.push(d[i++]); continue }
    let j = i
    while (j < d.length && d[j].op === 'eq') j++
    const run = d.slice(i, j)
    const first = i === 0, last = j === d.length
    const head = first ? 0 : keep, tail = last ? 0 : keep
    if (first && last) out.push(...run)
    else if (run.length > head + tail + 1) {
      out.push(...run.slice(0, head), { op: 'skip', count: run.length - head - tail }, ...run.slice(run.length - tail))
    } else out.push(...run)
    i = j
  }
  return out
}

/** What may be saved: some text, within the size the store takes (UTF-8 bytes). */
export function canSaveText(text: string): boolean {
  if (!text.trim()) return false
  return new TextEncoder().encode(text).length <= MAX_BYTES
}

/** A new document name to the file name the store derives (letters of every script stay): used for the preview path. */
export function fileNameOf(name: string): string {
  let s = name.normalize('NFC').trim()
  if (s.toLowerCase().endsWith('.md')) s = s.slice(0, -3)
  s = s.replace(/\s+/g, '-').replace(/[^\p{L}\p{N}_.-]/gu, '').replace(/^[.\-_]+|[.\-_]+$/g, '').slice(0, 120)
  return s ? s + '.md' : ''
}

/** Plain text of inline nodes (for comparing a heading with a title). */
export function inlineText(nodes: Inline[]): string {
  return nodes.map((n) => (n.t === 'text' || n.t === 'code' ? n.text : n.t === 'wiki' ? n.label : n.t === 'br' ? ' ' : inlineText(n.children))).join('')
}

/** The document page shows the title in its head; a first level-1 heading with the same words is not drawn a second time. */
export function dropTitleHeading(blocks: Block[], title: string): Block[] {
  const first = blocks[0]
  return first && first.t === 'heading' && first.level === 1 && inlineText(first.children).trim() === title.trim() ? blocks.slice(1) : blocks
}
