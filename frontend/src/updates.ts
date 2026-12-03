// Updates view: routes and small rules (docs/firm-updates.md).
// Pure functions only (no catalog import), so `node --test frontend/tests/` can check them without a browser.
// The words come from the catalog (`updates.*`); the view passes these keys to t().
import type { WatchItem, WatchRunSummary, WatchSample } from './types'

export const updatesHash = (id?: string): string => (id ? `#/updates/${encodeURIComponent(id)}` : '#/updates')
/** The item named by the sub path of `#/updates/<id>` (null for the list). */
export const itemFromSub = (sub: string[]): string | null => (sub.length === 1 && sub[0] ? sub[0] : null)

/** The display states the engine knows; a state a newer server adds reads as "unchecked", never as a raw id. */
const STATES = ['current', 'maturing', 'ready', 'blocked', 'applying', 'verifying', 'rolling_back', 'pinned', 'local',
  'unchecked', 'pending', 'error', 'missing', 'own', 'held', 'skipped']
const STATE_KEYS = 'updates.state', PHASE_KEYS = 'updates.phase', HEALTH_KEYS = 'updates.health', STEP_KEYS = 'updates.step'
export const stateKey = (s: string): string => `${STATE_KEYS}.${STATES.includes(s) ? s : 'unchecked'}`
const PHASES = ['applying', 'verifying', 'rolling_back', 'done', 'rolled_back', 'rollback_failed', 'failed']
export const phaseKey = (p: string): string => `${PHASE_KEYS}.${PHASES.includes(p) ? p : 'failed'}`

export type Tone = 'good' | 'accent' | 'warn' | 'bad' | 'muted'
export function stateTone(s: string): Tone {
  switch (s) {
    case 'current': return 'good'
    case 'ready': return 'warn'
    case 'maturing': case 'applying': case 'verifying': return 'accent'
    case 'blocked': case 'error': case 'rolling_back': return 'bad'
    default: return 'muted'
  }
}
export function phaseTone(p: string): Tone {
  if (p === 'done') return 'good'
  if (['rolled_back', 'rollback_failed', 'failed'].includes(p)) return 'bad'
  return 'accent'
}
export const isRunning = (s: string): boolean => ['applying', 'verifying', 'rolling_back'].includes(s)

/** What needs a look comes first: a ready update, then one maturing, trouble, running, the rest; then by name. */
const ORDER: Record<string, number> = { ready: 0, blocked: 1, error: 1, rolling_back: 1, applying: 2, verifying: 2, maturing: 3, held: 4, skipped: 4 }
export function sortItems(items: WatchItem[]): WatchItem[] {
  return [...items].sort((a, b) => (ORDER[a.state] ?? 9) - (ORDER[b.state] ?? 9) || a.name.localeCompare(b.name))
}
export const watched = (items: WatchItem[]): WatchItem[] => items.filter((i) => i.kind !== 'own')

export const FILTERS = ['all', 'update', 'trouble', 'observe', 'apply'] as const
export type Filter = typeof FILTERS[number]
export function applyFilter(items: WatchItem[], f: Filter): WatchItem[] {
  switch (f) {
    case 'update': return items.filter((i) => ['ready', 'maturing', 'held', 'skipped'].includes(i.state))
    case 'trouble': return items.filter((i) => ['blocked', 'error', 'rolling_back', 'missing'].includes(i.state) || i.last_run?.phase === 'rolled_back' || i.last_run?.phase === 'failed')
    case 'observe': return items.filter((i) => i.mode === 'observe')
    case 'apply': return items.filter((i) => i.mode === 'apply')
    default: return items
  }
}
export const countOf = (items: WatchItem[], f: Filter): number => applyFilter(items, f).length

/** `registry/org/app:1.2` -> `1.2`; no tag means `latest`; a digest pin has no tag. */
export function tagOf(ref: string | null): string {
  if (!ref) return ''
  if (ref.includes('@')) return ''
  const last = ref.split('/').pop() || ''
  const i = last.lastIndexOf(':')
  return i >= 0 ? last.slice(i + 1) : 'latest'
}
/** `registry/org/app:1.2` -> `app`: the short image name for a card. */
export function imageName(ref: string | null): string {
  if (!ref) return ''
  const base = ref.split('@')[0]
  const last = base.split('/').pop() || ''
  const i = last.lastIndexOf(':')
  return i >= 0 ? last.slice(0, i) : last
}
export const shortDigest = (d: string | null): string => (d ? d.replace(/^sha256:/, '').slice(0, 12) : '')

/** "Mature from": already mature, still waiting (with the time), or nothing waiting. */
export function maturity(i: Pick<WatchItem, 'candidate_digest' | 'mature_at'>, nowMs: number): { kind: 'none' | 'ready' | 'wait'; atMs: number | null } {
  if (!i.candidate_digest || !i.mature_at) return { kind: 'none', atMs: null }
  const at = i.mature_at * 1000
  return { kind: nowMs >= at ? 'ready' : 'wait', atMs: at }
}

export const HOLD_CHOICES = [1, 3, 7, 30, 0] as const   // days; 0 = until released

export const canApplyNow = (i: WatchItem): boolean => i.kind !== 'own' && !i.apply_now.blocker && !i.apply_now.pending
export const canHold = (i: WatchItem): boolean => i.kind !== 'own'
export const canSkip = (i: WatchItem): boolean => i.kind !== 'own' && !i.skipped && !i.skipped_tag && (i.state === 'ready' || i.state === 'maturing' || i.state === 'held' || !!i.newer_tag)
export const canSwitchMode = (i: WatchItem): boolean => i.kind !== 'own' && (i.mode === 'apply' || !i.apply_blocker)

const errRate = (s: WatchSample): number => ((s.errors ?? 0) / Math.max(1, s.minutes ?? 1))

export type Compare = { id: 'health' | 'probe' | 'restarts' | 'errors'; before: string | number | null; after: string | number | null; worse: boolean }
/** The before/after rows of a run: what a person compares. `worse` mirrors what makes the engine roll back. */
export function compareRows(before: WatchSample | null, after: WatchSample | null): Compare[] {
  if (!before) return []
  const rows: Compare[] = []
  const hb = before.health ?? before.status ?? null, ha = after ? (after.health ?? after.status ?? null) : null
  rows.push({ id: 'health', before: hb, after: ha, worse: !!after && hb === 'healthy' && ha !== null && ha !== 'healthy' })
  if (before.probe_ok !== null && before.probe_ok !== undefined) {
    const pa = after ? (after.probe_ok ?? null) : null
    rows.push({ id: 'probe', before: before.probe_ok ? 'ok' : 'fail', after: pa === null ? null : pa ? 'ok' : 'fail', worse: !!after && before.probe_ok === true && pa === false })
  }
  rows.push({ id: 'restarts', before: before.restarts ?? 0, after: after ? (after.restarts ?? 0) : null, worse: !!after && (after.restarts ?? 0) > 0 })
  const rb = Math.round(errRate(before) * 100) / 100, ra = after ? Math.round(errRate(after) * 100) / 100 : null
  rows.push({ id: 'errors', before: rb, after: ra, worse: !!after && (after.errors ?? 0) >= 5 && errRate(after) > 2 * errRate(before) && errRate(after) - errRate(before) >= 0.5 })
  return rows
}
export const hasWorse = (rows: Compare[]): boolean => rows.some((r) => r.worse)

/** The run to show for an item: the newest one of the list that belongs to it. */
export function runsOf<R extends { item_id: string }>(runs: R[], id: string): R[] {
  return runs.filter((r) => r.item_id === id)
}
export const lastOutcome = (r: WatchRunSummary | null): string | null => (r ? r.phase : null)

const HEALTH = ['healthy', 'unhealthy', 'starting', 'running', 'exited']
export const healthKey = (h: string | number | null): string => `${HEALTH_KEYS}.${typeof h === 'string' && HEALTH.includes(h) ? h : 'other'}`
const STEPS = ['applying', 'applied', 'rolling_back', 'rolled_back', 'rollback_failed', 'failed', 'candidate', 'newer_tag']
export const stepKey = (k: string): string => `${STEP_KEYS}.${STEPS.includes(k) ? k : 'failed'}`

/** The window event that opens the one-click updater dialog of the banner (sent by the own-stack card). */
export const OPEN_UPDATER_EVENT = 'aiwerkstatt:open-updater'
