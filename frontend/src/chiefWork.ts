// The Chief as the one entry point (docs/chief-central.md): pure functions, no React, no catalog import, so
// `node --test frontend/tests/` can pin them. The view builds catalog keys from the ids returned here.

export type WorkState = 'queued' | 'working' | 'review' | 'waiting' | 'retrying' | 'question' | 'done' | 'failed' | 'stopped' | 'unknown'
export type TierClass = 'trivial' | 'light' | 'standard' | 'hard' | 'critical'
export type WorkRow = {
  thread: number; actions: string[]; tier: string; model: string; model_label?: string; effort: string; reason: string
  status: string; title: string; title_full?: string; project: string; project_name: string; slot: number | null
  accepted: { note: string; at: string } | null; message?: number
}
export type SlotRun = {
  slot: number; thread: number | null; project: string; project_name: string; title: string; title_full?: string; model: string
  model_label?: string; role: 'build' | 'review'; started_at: string | null
}
export type WorkView = {
  slots: { max: number; busy: number; waiting: number; runs: SlotRun[] }
  recent: WorkRow[]
  waiting: { questions: number; proposals: number; messages: number }
  mode: 'off' | 'observer' | 'leading'; budget: { daily: number; left: number }
}
export type ChiefSetup = {
  needed: boolean; recommended: 'leading'; daily_actions: number; actions_left: number; choices: number[]; never: string[]
  done: { mode: string; by: string; at: string } | null
}

const STATES: readonly WorkState[] = ['queued', 'working', 'review', 'waiting', 'retrying', 'question', 'done', 'failed', 'stopped']
const CLASSES: readonly TierClass[] = ['trivial', 'light', 'standard', 'hard', 'critical']

/** Live state of a task as a known id (`chief.work.state.<id>`); an accepted task shows as accepted elsewhere. */
export const workStateId = (s: string | null | undefined): WorkState => (s && (STATES as readonly string[]).includes(s) ? s as WorkState : 'unknown')
/** Tier class id or '' (no class: the project's own setting or an explicit model decided). */
export const tierId = (t: string | null | undefined): TierClass | '' => (t && (CLASSES as readonly string[]).includes(t) ? t as TierClass : '')
/** Tone of a state chip: running work, waiting, finished well, finished badly. */
export function workTone(s: WorkState, accepted: boolean): 'run' | 'wait' | 'good' | 'bad' | 'idle' {
  if (accepted || s === 'done') return 'good'
  if (s === 'working' || s === 'review') return 'run'
  if (s === 'queued' || s === 'waiting' || s === 'retrying' || s === 'question') return 'wait'
  if (s === 'failed' || s === 'stopped') return 'bad'
  return 'idle'
}

/** Whole minutes since an ISO time (never negative); null without a time. */
export function minutesSince(iso: string | null | undefined, now: number): number | null {
  if (!iso) return null
  const t = Date.parse(iso.endsWith('Z') || /[+-]\d\d:?\d\d$/.test(iso) ? iso : iso + 'Z')
  if (Number.isNaN(t)) return null
  return Math.max(0, Math.floor((now - t) / 60000))
}

/** What waits for a person in total (open questions + proposals + messages without a reply). */
export const forYou = (w: WorkView['waiting'] | null | undefined): number => (w ? w.questions + w.proposals : 0)

/** The model and effort line of a row without raw ids: label, then effort (e.g. "Sonnet · high"). */
export function tierLine(r: Pick<WorkRow, 'model' | 'model_label' | 'effort'>): string {
  const m = (r.model_label || r.model || '').trim()
  return [m, (r.effort || '').trim()].filter(Boolean).join(' · ')
}

/** All work of one message is finished and accepted: the chat shows "accepted" for the message. */
export const allAccepted = (rows: WorkRow[] | undefined): boolean => !!rows && rows.length > 0 && rows.every((r) => !!r.accepted)

/** The default budget choice of the setup card: the current budget when it is one of the choices, else 20 (or the first). */
export function defaultBudget(s: Pick<ChiefSetup, 'daily_actions' | 'choices'>): number {
  if (s.choices.includes(s.daily_actions)) return s.daily_actions
  return s.choices.includes(20) ? 20 : (s.choices[0] ?? 20)
}

/** "Later" on the setup card hides it in this browser for a week; a broken or future value never hides it. */
export const SETUP_LATER_KEY = 'aiw_chief_setup_later'
export const SETUP_LATER_MS = 7 * 24 * 3600 * 1000
export function setupLaterActive(stored: string | null | undefined, now: number): boolean {
  const at = Number(stored)
  if (!stored || !Number.isFinite(at) || at <= 0 || at > now + 60_000) return false
  return now - at < SETUP_LATER_MS
}
