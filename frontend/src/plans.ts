// Plans view: routes and small rules (docs/firm-plans.md).
// Pure functions only (no catalog import), so `node --test frontend/tests/` can check them without a browser.
// The words come from the catalog (`plans.*`); the view passes these keys to t().
import type { PlanDiff, PlanScheduleEntry, PlanSummary } from './types'

/** The four states a person sees (the engine knows draft/approved/withdrawn plus a pause flag). */
export type PlanStateId = 'draft' | 'active' | 'paused' | 'withdrawn'
export const PLAN_STATES: PlanStateId[] = ['draft', 'active', 'paused', 'withdrawn']
export type PlanFilter = 'all' | PlanStateId
export const PLAN_FILTERS: PlanFilter[] = ['all', ...PLAN_STATES]

export function planStateOf(p: Pick<PlanSummary, 'state' | 'approved' | 'paused'>): PlanStateId {
  if (p.approved || p.state === 'approved') return p.paused ? 'paused' : 'active'
  return p.state === 'withdrawn' ? 'withdrawn' : 'draft'
}

export const plansHash = (name?: string): string => (name ? `#/plans/${encodeURIComponent(name)}` : '#/plans')
/** The plan named by the sub path of `#/plans/<name>` (null for the list). */
export const planFromSub = (sub: string[]): string | null => (sub.length === 1 && sub[0] ? sub[0] : null)

export function applyFilter(plans: PlanSummary[], f: PlanFilter): PlanSummary[] {
  return f === 'all' ? plans : plans.filter((p) => planStateOf(p) === f)
}
export const countOf = (plans: PlanSummary[], f: PlanFilter): number => applyFilter(plans, f).length

/** Running plans first, then by priority (1 first) and name; drafts and withdrawn plans follow. */
const ORDER: Record<PlanStateId, number> = { active: 0, paused: 1, draft: 2, withdrawn: 3 }
export function sortPlans(plans: PlanSummary[]): PlanSummary[] {
  return [...plans].sort((a, b) => ORDER[planStateOf(a)] - ORDER[planStateOf(b)]
    || (a.plan_priority || 5) - (b.plan_priority || 5) || a.name.localeCompare(b.name))
}

const DONE = ['done', 'waiting_release', 'published']
export const isDone = (state: string): boolean => DONE.includes(state)

/** Progress of a plan without its options: entries done, hours done, hours still ahead (the "reserve"). */
export function progress(p: Pick<PlanSummary, 'tasks'>): { done: number; total: number; hoursDone: number; hoursTotal: number; reserveH: number; pct: number } {
  const rows = p.tasks.filter((r) => !r.optional)
  const done = rows.filter((r) => isDone(r.state))
  const hoursTotal = round1(rows.reduce((s, r) => s + r.hours, 0))
  const hoursDone = round1(done.reduce((s, r) => s + r.hours, 0))
  return { done: done.length, total: rows.length, hoursDone, hoursTotal, reserveH: round1(hoursTotal - hoursDone),
    pct: rows.length ? Math.round((done.length / rows.length) * 100) : 0 }
}
export const round1 = (n: number): number => Math.round(n * 10) / 10

/** Catalog key of the state of one entry; a state a newer server adds never shows a raw id. */
const ENTRY_STATES = ['draft', 'planned', 'ready', 'waiting', 'held', 'running', 'question', 'waiting_release', 'published', 'done', 'stopped', 'stuck', 'failed']
const ENTRY_KEYS = 'plans.entry', FIELD_KEYS = 'plans.field', AUTHOR_KEYS = 'plans.author'
export const entryStateKey = (s: string): string => `${ENTRY_KEYS}.${ENTRY_STATES.includes(s) ? s : 'planned'}`
/** Tone of an entry state for the bar and the chip: done calm, running accent, trouble red, the rest muted. */
export function entryTone(s: string): 'good' | 'accent' | 'bad' | 'warn' | 'muted' {
  if (isDone(s)) return 'good'
  if (s === 'running') return 'accent'
  if (['stopped', 'stuck', 'failed'].includes(s)) return 'bad'
  if (['question', 'held', 'waiting'].includes(s)) return 'warn'
  return 'muted'
}

/** "Stufe" of an entry: the model family and the effort, e.g. "sonnet · high"; the full model id is never shown. */
export function tierOf(model: string | null, effort: string | null): string {
  const fam = /haiku|sonnet|opus|fable/i.exec(model || '')?.[0]?.toLowerCase()
  const parts = [fam || (model ? model.replace(/^claude-/, '').split('-')[0] : ''), effort || ''].filter(Boolean)
  return parts.join(' · ')
}

/** The entry id inside its plan (`A2`) for display; the key is `<project>/<id>`. */
export const entryId = (key: string): string => key.split('/').pop() || key
/** The project of a key (`alpha/A2` -> `alpha`). */
export const entryProject = (key: string): string => (key.includes('/') ? key.split('/')[0] : '')

/** Position of a bar on the time line in percent of the whole span; at least a sliver so short entries stay visible. */
export function barBox(e: Pick<PlanScheduleEntry, 'start_h' | 'end_h'>, endH: number): { left: number; width: number } | null {
  if (e.start_h == null || e.end_h == null || endH <= 0) return null
  const width = Math.min(100, Math.max(1.2, ((e.end_h - e.start_h) / endH) * 100))
  const left = Math.min(100 - width, Math.max(0, (e.start_h / endH) * 100))
  return { left: Math.round(left * 100) / 100, width: Math.round(width * 100) / 100 }
}
/** Axis ticks of the time line: 0, a quarter, half, three quarters and the end, in hours. */
export function axisTicks(endH: number): number[] {
  if (endH <= 0) return [0]
  return [0, 0.25, 0.5, 0.75, 1].map((f) => round1(endH * f))
}

/** Group schedule rows by project, in plan order. */
export function byProject<T extends { project: string }>(rows: T[]): { project: string; rows: T[] }[] {
  const out: { project: string; rows: T[] }[] = []
  for (const r of rows) {
    let g = out.find((x) => x.project === r.project)
    if (!g) { g = { project: r.project, rows: [] }; out.push(g) }
    g.rows.push(r)
  }
  return out
}

const FIELDS = ['title', 'date', 'track', 'model', 'effort', 'hours', 'priority', 'optional', 'release', 'release_fix', 'live', 'depends_on', 'prompt']
/** Catalog key of a changed field; an unknown field never shows a raw id. */
export const fieldKey = (f: string): string => `${FIELD_KEYS}.${FIELDS.includes(f) ? f : 'other'}`

/** A dependency for display: the id (`A1`), with the project in front only when it is another project than `own` (never `shop/A1` for the same one). */
export const depLabel = (key: string, own = ''): string => (entryProject(key) && entryProject(key) !== own ? `${entryProject(key)}/` : '') + entryId(key)

/**
 * A value of the diff as text; `yes`/`no` are the translated words, lists are joined, empty is a dash.
 * `own` is the project of the entry: strings of a dependency list are shown like in the entry table (`depLabel`).
 */
export function valueText(v: unknown, yes: string, no: string, own?: string): string {
  if (v === null || v === undefined || v === '') return '–'
  if (typeof v === 'boolean') return v ? yes : no
  if (Array.isArray(v)) return v.length ? v.map((x) => (own !== undefined && typeof x === 'string' ? depLabel(x, own) : valueText(x, yes, no))).join(', ') : '–'
  if (typeof v === 'object') return JSON.stringify(v)
  return String(v)
}

/** How many entries a diff touches (added + removed + changed) plus changes of the plan itself. */
export const diffSize = (d: PlanDiff | null): number => (d ? d.added.length + d.removed.length + d.changed.length + d.plan.length : 0)

/** Who wrote the draft: the catalog key `plans.author.<kind>`. */
export const authorKey = (kind: string | null | undefined): string =>
  `${AUTHOR_KEYS}.${kind === 'chief' || kind === 'folder' || kind === 'cli' || kind === 'human' ? kind : 'unknown'}`

/** The reserve warning of the list: true when the runway is below the horizon (the engine warns at the same line). */
export const runwayLow = (r: { runway_h: number; warn_h: number; tasks: number }): boolean => r.tasks > 0 && r.runway_h < r.warn_h

/** Priority choices 1 (first) to 9. */
export const PRIORITIES = [1, 2, 3, 4, 5, 6, 7, 8, 9]
export const SLOT_CHOICES = [1, 2, 3, 4, 6, 8]
