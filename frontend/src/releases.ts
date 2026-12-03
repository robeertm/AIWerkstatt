// Releases view helpers (docs/release-view.md): catalog keys for what the server names and small pure rules.
// No catalog import, so `node --test frontend/tests/` can check them without a browser.
import type { RelStationState, RelStep } from './types'

export const BLOCKERS = ['disabled', 'kind_none', 'paused', 'stalled', 'approval', 'no_runtime', 'waiting_assets', 'retrying',
  'red', 'failed', 'forge_error'] as const
export const STATES = ['current', 'unreleased', 'version_set', 'unlogged', 'unknown'] as const
export const STATIONS = ['frozen', 'gating', 'awaiting_approval', 'tagging', 'waiting_release', 'verifying', 'promoting'] as const
export const TRAIN_STATES = ['frozen', 'gating', 'awaiting_approval', 'tagging', 'waiting_release', 'verifying', 'promoting',
  'published', 'red', 'failed', 'cancelled'] as const
export const ON_IT = ['admin', 'ci', 'forge', 'train'] as const
export const STEP_STATES = ['waiting', 'running', 'green', 'red', 'after_publish'] as const

// catalog groups: rel.blocker.<id>, rel.state.<id>, rel.station.<id>, rel.stationstate.<id>, rel.step.<id> (the others are used by name)
const BLOCKER_KEYS = 'rel.blocker', STATE_KEYS = 'rel.state', STATION_KEYS = 'rel.station', STATIONSTATE_KEYS = 'rel.stationstate', STEP_KEYS = 'rel.step'

const pick = (list: readonly string[], v: string | null | undefined, fallback: string): string => (v && list.includes(v) ? v : fallback)

/** An unknown id (a newer server) never shows raw: it falls back to a neutral sentence. */
export const blockerKey = (code: string): string => `${BLOCKER_KEYS}.${pick(BLOCKERS, code, 'other')}`
export const stateKey = (s: string | undefined): string => `${STATE_KEYS}.${pick(STATES, s, 'unknown')}`
export const stationKey = (id: string): string => `${STATION_KEYS}.${pick(STATIONS, id, 'frozen')}`
export const trainStateKey = (s: string): string => `rel.train.${pick(TRAIN_STATES, s, 'frozen')}`
export const onItKey = (who: string | null): string | null => (who && (ON_IT as readonly string[]).includes(who) ? `rel.onit.${who}` : null)
export const stepKey = (s: RelStep['status']): string => `${STEP_KEYS}.${pick(STEP_STATES, s, 'waiting')}`
export const stationStateKey = (s: RelStationState): string => `${STATIONSTATE_KEYS}.${pick(['done', 'current', 'failed', 'stopped', 'pending'], s, 'pending')}`

/** The same dot styles as the flow track: failed and stopped read as "blocked", pending as "todo". */
export const dotState = (s: RelStationState): 'done' | 'current' | 'blocked' | 'todo' =>
  s === 'done' ? 'done' : s === 'current' ? 'current' : s === 'failed' || s === 'stopped' ? 'blocked' : 'todo'

export const STEP_COLOR: Record<RelStep['status'], string> = {
  waiting: 'var(--muted)', running: 'var(--warn)', green: 'var(--good)', red: 'var(--bad)', after_publish: 'var(--muted)',
}

/** The release is only approved when the typed words equal the phrase shown (repo, commit, tag), spaces trimmed. */
export const phraseMatches = (typed: string, phrase: string): boolean => !!phrase && typed.trim() === phrase.trim()

/** Which repos come first: stuck ones, then those with a running train, then those with unreleased work, then the rest. */
export function rank(r: { blocker: unknown; train: { open: boolean } | null; status: { state: string } | null }): number {
  if (r.blocker) return 0
  if (r.train?.open) return 1
  if (r.status?.state === 'unreleased' || r.status?.state === 'version_set') return 2
  return 3
}
