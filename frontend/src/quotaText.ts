/**
 * Plain-language text for the per-account quota controllers. Kept free of React so `node --test frontend/tests/`
 * can pin it. The wording lives in the catalogs (`quotaAcc.*`); this file only picks which sentence fits.
 */
import { fmtNum, fmtDateTime, t } from './i18n/core.ts'
import type { AccountQuota } from './types'

/** "42 %" / "+3.5 %"; a missing value is a dash. */
export function pctText(v: number | null | undefined, signed = false): string {
  if (v == null || !Number.isFinite(v)) return '–'
  const big = Math.abs(v) >= 10
  const n = fmtNum(v, { maximumFractionDigits: big ? 0 : 1, minimumFractionDigits: big ? 0 : 1 })
  return (signed && v > 0 ? '+' : '') + n + ' %'
}

const KNOWN_STATES = ['off', 'disabled', 'no_source', 'no_budget', 'local', 'unlimited', 'unreadable', 'on_plan', 'behind_plan',
  'ahead_of_plan', 'emergency_brake', 'window_guard', 'budget_spent'] as const
const KNOWN_KINDS = ['subscription', 'api_key', 'local'] as const

/** An unknown state (newer backend) is shown as "unknown", never as a raw id. */
export function stateId(state: string): string {
  return (KNOWN_STATES as readonly string[]).includes(state) ? state : 'unknown'
}
export function kindId(kind: string): string {
  return (KNOWN_KINDS as readonly string[]).includes(kind) ? kind : 'subscription'
}
const STATE_KEYS = 'quotaAcc.state', KIND_KEYS = 'quotaAcc.kind'   // catalog groups: quotaAcc.state.<id>, quotaAcc.kind.<id>
export const stateLabelKey = (state: string) => `${STATE_KEYS}.${stateId(state)}`
export const kindLabelKey = (kind: string) => `${KIND_KEYS}.${kindId(kind)}`

/** States that show figures and the curve; every other state shows one explanatory sentence. */
const WITH_STATS = new Set(['on_plan', 'behind_plan', 'ahead_of_plan', 'emergency_brake', 'window_guard', 'budget_spent'])
export const hasStats = (state: string) => WITH_STATS.has(state)

export type Sentence = { id: string; params: Record<string, string | number> }

/** The catalog id (`quotaAcc.sentence.<id>`) and parameters of the one sentence that describes an account. */
export function sentenceFor(a: AccountQuota): Sentence {
  const id = stateId(a.state)
  const w = a.week, s = a.slots
  const params: Record<string, string | number> = {
    actual: pctText(w.actual_pct), target: pctText(w.target_pct), gap: pctText(w.gap_pct == null ? null : Math.abs(w.gap_pct)),
    cap: s.cap ?? '–', slots: s.target ?? s.cap ?? '–', max: s.max ?? s.max_concurrent ?? '–', busy: s.busy,
    pct: pctText(a.short_window?.pct), tokens: a.tokens ? fmtNum(a.tokens.used) : '–',
  }
  return { id, params }
}

/** Extra sentence while the controller only watches ("observe"): nothing is switched. */
export const observesOnly = (a: AccountQuota) => a.mode === 'observe' && hasStats(stateId(a.state))

export type TokenLine = { id: 'ofBudget' | 'noBudget'; params: Record<string, string | number> }
/** Token usage of an API-key account: used of budget, or just used when no budget is set. */
export function tokenLine(a: AccountQuota): TokenLine | null {
  if (!a.tokens) return null
  const used = fmtNum(a.tokens.used)
  if (a.tokens.budget == null) return { id: 'noBudget', params: { used } }
  return { id: 'ofBudget', params: { used, budget: fmtNum(a.tokens.budget) } }
}

/** Is the account running ahead of its plan? (warn colour) */
export const isAhead = (a: AccountQuota) => (a.week.gap_pct ?? 0) > 0

/** "cap → target of max": the target part is left out when it equals the cap. */
export function slotsText(a: AccountQuota): { cap: string; target: string | null; max: string | null } {
  const s = a.slots
  return {
    cap: s.cap == null ? '–' : String(s.cap),
    target: s.target != null && s.target !== s.cap ? String(s.target) : null,
    max: s.max != null ? String(s.max) : null,
  }
}

/** Hand limit field: empty or invalid = null (no number), otherwise a whole number >= 0. */
export function parseHandCap(raw: string): number | null {
  const v = String(raw).trim()
  if (!/^\d{1,4}$/.test(v)) return null
  return Number(v)
}

/** Month window (GitHub Copilot): the card says "this month" where a week account says nothing about the window. */
export const isMonth = (a: AccountQuota) => a.window?.kind === 'month'

/** The credits line of a month account: used / limit / left in the plan's unit, with the reset date. Null when unknown. */
export function creditsLine(a: AccountQuota): Sentence | null {
  const c = a.credits
  if (!c) return null
  const unit = c.unit === 'requests' ? t('quotaAcc.unit.requests') : t('quotaAcc.unit.credits')
  const n = (v: number | null | undefined) => (v == null || !Number.isFinite(v) ? '–' : fmtNum(v, { maximumFractionDigits: 1 }))
  const date = c.resets_at ? fmtDateTime(c.resets_at * 1000, { dateStyle: 'medium' }) : ''
  if ((c.basis === 'plan' || c.basis === 'own_budget') && c.limit != null) {
    const left = c.remaining != null ? c.remaining : Math.max(0, c.limit - (c.used ?? 0))
    return { id: date ? 'left' : 'leftNoDate', params: { used: n(c.used), limit: n(c.limit), left: n(left), unit, date } }
  }
  if (c.used != null) return { id: 'used', params: { used: n(c.used), unit } }
  return null
}
