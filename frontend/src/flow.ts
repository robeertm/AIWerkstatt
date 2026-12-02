// Flow and capacity views: routes and small rules (docs/firm-flow.md).
// Pure functions only (no catalog import), so `node --test frontend/tests/` can check them without a browser.
// The words come from the catalogs (`reqflow.*`, `capacity.*`); the views pass these keys to t().
import type { FirmFlowItem, FlowStationId, FlowWho } from './types'

export type FlowTab = 'flow' | 'capacity'
export const FLOW_TABS: FlowTab[] = ['flow', 'capacity']
export const flowHash = (tab: FlowTab): string => `#/company/${tab}`

/** The tab named by a sub path of `#/company/...` (`flow`, `capacity`); anything else is not ours (null). */
export function flowTabFromSub(sub: string[]): FlowTab | null {
  return sub.length === 1 && (FLOW_TABS as string[]).includes(sub[0]) ? (sub[0] as FlowTab) : null
}

export const STATIONS: FlowStationId[] = ['request', 'plan', 'build', 'review', 'release', 'live', 'accepted']
const REASONS = ['waiting_for_human', 'nobody_picked_up', 'stalled', 'review_escalated', 'task_failed', 'plan_unapproved',
  'plan_paused', 'acceptance_overdue'] as const
const WHOS: FlowWho[] = ['human', 'chief', 'slot', 'watch']

// catalog groups: reqflow.reason.<id>, reqflow.who.<id>, reqflow.station.<id>
const REASON_KEYS = 'reqflow.reason', WHO_KEYS = 'reqflow.who', STATION_KEYS = 'reqflow.station'

/** Catalog key of the reason a request is stuck; an unknown reason (newer server) never shows a raw id. */
export const reasonKey = (reason: string): string =>
  `${REASON_KEYS}.${(REASONS as readonly string[]).includes(reason) ? reason : 'other'}`
/** Catalog key of "who is on it"; null when nobody is. */
export const whoKey = (who: string | null): string | null => (who && (WHOS as string[]).includes(who) ? `${WHO_KEYS}.${who}` : null)
/** Catalog key of a station; an unknown station falls back to the first one. */
export const stationKey = (id: string): string => `${STATION_KEYS}.${(STATIONS as string[]).includes(id) ? id : 'request'}`

/** Filter of the list: everything, only what is stuck, or what a given party is on. */
export type FlowFilter = 'all' | 'blocked' | FlowWho
export const FILTERS: FlowFilter[] = ['all', 'blocked', 'human', 'chief', 'slot', 'watch']
export function applyFilter(items: FirmFlowItem[], f: FlowFilter): FirmFlowItem[] {
  if (f === 'all') return items
  if (f === 'blocked') return items.filter((i) => !!i.blocked)
  return items.filter((i) => i.who === f && i.state !== 'accepted')
}

/** Colour of a station dot: done calm, current accent, blocked red, todo muted (CSS variables of the app theme). */
export const STATION_COLOR: Record<string, string> = {
  done: 'var(--good)', current: 'var(--accent)', blocked: 'var(--bad)', todo: 'var(--muted)',
}

/** The one running sentence of a request: id of `reqflow.where.*` plus its parameters (`station` is a station id). */
export function whereLine(i: Pick<FirmFlowItem, 'state' | 'current' | 'waiting' | 'blocked'>):
    { id: 'accepted' | 'blocked' | 'queue' | 'at'; station: string } {
  if (i.state === 'accepted') return { id: 'accepted', station: 'accepted' }
  if (i.blocked) return { id: 'blocked', station: i.current }
  if (i.waiting === 'queue') return { id: 'queue', station: i.current }
  return { id: 'at', station: i.current }
}

/** Hours to seconds for the shared span formatter. */
export const hoursToSeconds = (h: number): number => Math.max(0, Math.round(h)) * 3600

/** "Why is nothing starting": the id of the sentence (`capacity.hold.*`) for a pool whose slots are switched down. */
export function holdId(active: number | null, max: number | null, waiting: number): 'none' | 'all' | 'some' {
  if (active == null || max == null || waiting <= 0 || active >= max) return 'none'
  return active === 0 ? 'all' : 'some'
}
