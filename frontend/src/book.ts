// Decision register and request book: keys, routes and small rules for the views (docs/firm-book.md).
// Pure functions only (no catalog import), so `node --test frontend/tests/` can check them without a browser.
// The words come from the catalogs (`book.*`), the views pass these keys to t().

export type BookTab = 'decisions' | 'requests'
export const BOOK_TABS: BookTab[] = ['decisions', 'requests']

// Colour of the state pill (CSS variables of the app theme, readable in light and dark).
export const STATE_COLOR: Record<string, string> = {
  approved: 'var(--accent)', running: 'var(--warn)', declined: 'var(--muted)', done: 'var(--good)', info: 'var(--muted)',
  open: 'var(--muted)', planned: 'var(--accent)', in_progress: 'var(--warn)', waiting_for_human: 'var(--bad)',
  published: 'var(--review)', accepted: 'var(--good)', dropped: 'var(--muted)',
}
const KNOWN: Record<'decision' | 'request', string[]> = {
  decision: ['approved', 'running', 'declined', 'done', 'info'],
  request: ['open', 'planned', 'in_progress', 'waiting_for_human', 'published', 'accepted', 'dropped'],
}

/** The state id to look up in the catalog (`book.state.<kind>.<id>`); an unknown state (newer server) never shows a raw id. */
export const knownState = (kind: 'decision' | 'request', state: string): string =>
  KNOWN[kind].includes(state) ? state : KNOWN[kind][0]

/** The tab named by a sub path of `#/company/...` (`decisions`, `requests`); the bare company page is not ours (null). */
export function tabFromSub(sub: string[]): BookTab | null {
  return sub.length === 1 && (BOOK_TABS as string[]).includes(sub[0]) ? (sub[0] as BookTab) : null
}
export const tabHash = (tab: BookTab): string => `#/company/${tab}`

/** What an action to a new request state still has to ask: a proof, a statement of what is awaited, or an optional reason. */
/** `id` names the prompt in the catalog (`book.ask.<id>`). */
export type Ask = { id: 'accepted' | 'waiting_for_human' | 'dropped'; field: 'proof' | 'waiting_for'; required: boolean } | null
export function askFor(next: string): Ask {
  if (next === 'accepted') return { id: 'accepted', field: 'proof', required: true }
  if (next === 'waiting_for_human') return { id: 'waiting_for_human', field: 'waiting_for', required: true }
  if (next === 'dropped') return { id: 'dropped', field: 'proof', required: false }
  return null
}

/** The summary id (catalog `book.sum.<id>`) and the raw parameters for the one-line summary of a pending proposal (`state` is still a state id). */
export function proposalSummary(p: { kind: string; payload: Record<string, unknown> }):
    { id: 'request' | 'decision' | 'status' | 'statusProof'; kind: 'decision' | 'request'; state: string; params: Record<string, string | number> } {
  const s = (v: unknown) => (typeof v === 'string' ? v : '')
  if (p.kind === 'request') return { id: 'request', kind: 'request', state: '', params: { text: s(p.payload.quote) } }
  if (p.kind === 'decision') return { id: 'decision', kind: 'decision', state: s(p.payload.state) || 'approved', params: { key: s(p.payload.key), text: s(p.payload.text) } }
  const id = typeof p.payload.id === 'number' ? p.payload.id : '?'
  const proof = s(p.payload.proof)
  return { id: proof ? 'statusProof' : 'status', kind: 'request', state: s(p.payload.state), params: proof ? { id, proof } : { id } }
}

/** Debounce for the search box. */
export function debounce<A extends unknown[]>(fn: (...a: A) => void, ms: number): ((...a: A) => void) & { cancel: () => void } {
  let t: ReturnType<typeof setTimeout> | undefined
  const f = (...a: A) => { if (t) clearTimeout(t); t = setTimeout(() => fn(...a), ms) }
  f.cancel = () => { if (t) clearTimeout(t) }
  return f
}
